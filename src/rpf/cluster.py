"""Step 4 (cont.) - Clustering BEFORE the LLM [FAST].

Embeddings -> (optional UMAP) -> HDBSCAN. Each cluster = one candidate problem.
Per cluster: frequency, pain stats, subreddit/time spread, representative
quotes (closest to centroid AND highest pain).

Deviation flagged per spec rule 2: HDBSCAN comes from scikit-learn
(sklearn.cluster.HDBSCAN) instead of the standalone `hdbscan` package — same
algorithm, far better wheel support on Windows/Python 3.13. UMAP stays
optional: if umap-learn is unavailable the pipeline clusters on raw normalized
embeddings and logs a warning (quality may differ).
"""

from __future__ import annotations

import numpy as np
import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.embed import Embedder, load_embeddings, save_embeddings
from rpf.manifest import RunManifest
from rpf.pseudo import scrub_text
from rpf.stages import require_input

log = structlog.get_logger()


def _get_embeddings(cfg: AppConfig, df: pl.DataFrame) -> np.ndarray:
    ids = df.get_column("id").to_list()
    cached = load_embeddings(cfg.embeddings_path, cfg.embedding_ids_path)
    if cached is not None and cached[0] == ids:
        log.info("cluster_using_cached_embeddings", rows=len(ids))
        return cached[1]
    log.info("cluster_reembedding", rows=len(ids))
    texts = (
        df.select(
            (pl.col("title").fill_null("") + pl.lit("\n") + pl.col("body").fill_null(""))
            .str.strip_chars()
            .alias("text")
        )
        .get_column("text")
        .to_list()
    )
    emb = Embedder(cfg.semantic.model_name, cfg.semantic.embed_batch_size).embed(texts)
    save_embeddings(ids, emb, cfg.embeddings_path, cfg.embedding_ids_path)
    return emb


def _reduce(emb: np.ndarray, cfg: AppConfig) -> np.ndarray:
    if not cfg.cluster.use_umap:
        return emb
    try:
        import umap
    except ImportError:
        log.warning(
            "umap_not_installed",
            note="Clustering on raw embeddings; install .[ml] extras for UMAP reduction.",
        )
        return emb
    n_neighbors = min(cfg.cluster.umap_n_neighbors, max(emb.shape[0] - 1, 2))
    reducer = umap.UMAP(
        n_components=min(cfg.cluster.umap_n_components, emb.shape[1]),
        n_neighbors=n_neighbors,
        min_dist=0.0,
        metric="cosine",
        random_state=cfg.seed,  # reproducibility requirement (spec 1.5)
    )
    return np.asarray(reducer.fit_transform(emb), dtype=np.float32)


def _cluster_labels(reduced: np.ndarray, cfg: AppConfig) -> np.ndarray:
    try:
        from sklearn.cluster import HDBSCAN
    except ImportError as e:
        raise ImportError(
            "scikit-learn is required for clustering. Install with: pip install -e .[ml]"
        ) from e
    model = HDBSCAN(
        min_cluster_size=cfg.cluster.min_cluster_size,
        min_samples=cfg.cluster.min_samples,
    )
    return model.fit_predict(reduced)


def run_cluster(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("cluster")
    require_input(cfg.scored_path, "score")
    df = pl.read_parquet(cfg.scored_path)
    rows_in = df.height
    if rows_in == 0:
        raise RuntimeError("No scored candidates to cluster. Did earlier filters drop everything?")

    emb = _get_embeddings(cfg, df)
    reduced = _reduce(emb, cfg)
    labels = _cluster_labels(reduced, cfg)
    df = df.with_columns(pl.Series("cluster_id", labels.astype(np.int64)))

    n_clusters = int(len({l for l in labels if l >= 0}))
    noise_share = float(np.mean(labels < 0)) if len(labels) else 0.0
    # AK: cluster count and noise share are logged.
    log.info("cluster_result", n_clusters=n_clusters, noise_share=round(noise_share, 3))
    if n_clusters == 0:
        raise RuntimeError(
            "HDBSCAN found 0 clusters (all noise). Lower cluster.min_cluster_size "
            "or check that enough candidates survived the filters."
        )

    clustered = df.filter(pl.col("cluster_id") >= 0)

    # --- cluster metadata ---
    meta = clustered.group_by("cluster_id").agg(
        pl.len().alias("size"),
        pl.col("pain_score").median().alias("pain_median"),
        pl.col("pain_score").quantile(0.9).alias("pain_p90"),
        pl.col("subreddit").n_unique().alias("n_subreddits"),
        pl.col("subreddit").unique().sort().alias("subreddits"),
        pl.col("created_utc").min().alias("first_seen_utc"),
        pl.col("created_utc").max().alias("last_seen_utc"),
        pl.col("author_hash").n_unique().alias("n_unique_authors"),
    ).sort("cluster_id")

    # --- monthly counts (trend input for rank step) ---
    months = (
        clustered.with_columns(
            pl.from_epoch(pl.col("created_utc"), time_unit="s").dt.strftime("%Y-%m").alias("month")
        )
        .group_by("cluster_id", "month")
        .agg(pl.len().alias("n"))
        .sort("cluster_id", "month")
    )

    # --- representative quotes: 0.5*centroid-closeness + 0.5*pain percentile ---
    quotes_rows = []
    ids = df.get_column("id").to_list()
    id_to_idx = {rid: i for i, rid in enumerate(ids)}
    for cid in meta.get_column("cluster_id").to_list():
        sub = clustered.filter(pl.col("cluster_id") == cid)
        idx = np.array([id_to_idx[r] for r in sub.get_column("id").to_list()])
        cluster_emb = emb[idx]
        centroid = cluster_emb.mean(axis=0)
        centroid /= max(np.linalg.norm(centroid), 1e-12)
        closeness = cluster_emb @ centroid
        pain = sub.get_column("pain_score").to_numpy()
        pain_rank = pain.argsort().argsort() / max(len(pain) - 1, 1)
        combined = 0.5 * closeness + 0.5 * pain_rank
        order = np.argsort(-combined)
        take = order[: cfg.cluster.representative_quotes]
        bodies = sub.get_column("body").to_list()
        titles = sub.get_column("title").to_list()
        subs = sub.get_column("subreddit").to_list()
        created = sub.get_column("created_utc").to_list()
        rids = sub.get_column("id").to_list()
        for rank_i, j in enumerate(take):
            text = (titles[j] + "\n" if titles[j] else "") + (bodies[j] or "")
            quotes_rows.append(
                {
                    "cluster_id": int(cid),
                    "rank": rank_i,
                    "id": rids[j],
                    "subreddit": subs[j],
                    "created_utc": int(created[j]),
                    "pain_score": float(pain[j]),
                    # Quotes can end up in reports: scrub identifiers now.
                    "quote": scrub_text(text.strip())[:1500],
                }
            )

    cfg.clusters_path.parent.mkdir(parents=True, exist_ok=True)
    meta.write_parquet(cfg.clusters_path)
    months.write_parquet(cfg.cluster_months_path)
    pl.DataFrame(quotes_rows).write_parquet(cfg.quotes_path)
    # Persist doc->cluster assignment for traceability/repro checks.
    df.sort("id").write_parquet(cfg.scored_path)

    manifest.step_finish(
        "cluster", rows_in=rows_in, rows_out=n_clusters,
        noise_share=round(noise_share, 4), n_clusters=n_clusters,
    )
    log.info("cluster_done", clusters=n_clusters, quotes=len(quotes_rows))
