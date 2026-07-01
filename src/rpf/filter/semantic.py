"""Filter cascade level 3 - semantic problem classification (embeddings, cheap).

Sharpens precision: separates actual problem expressions from general
negativity. Primary method = seed similarity (cheapest, spec 7.3 method 1).
Borderline cases can optionally go to the level-A LLM in batches.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import structlog
import yaml

from rpf.config import AppConfig
from rpf.embed import Embedder, load_embeddings, max_cosine_vs_seeds, save_embeddings
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()


def load_seeds(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    seeds = raw.get("seeds") or []
    if not seeds:
        raise ValueError(f"No seeds found in {path}")
    return [str(s) for s in seeds]


def _classify_borderline_llm(texts: list[str], cfg: AppConfig, manifest: RunManifest) -> list[bool]:
    """Level-A LLM batch classification of borderline cases (optional)."""
    from rpf.llm.client import LLMClient

    client = LLMClient(cfg.llm, cfg.llm.level_a, "A", manifest, cfg.manifest_path)
    system = (
        "You classify forum posts. For each numbered text, answer whether it "
        "expresses a concrete problem, frustration, or unmet need the author "
        "personally experiences (true) or not (false). Respond with strict JSON: "
        '{"labels": [true, false, ...]} matching the input order and count.'
    )
    results: list[bool] = []
    bs = cfg.semantic.llm_borderline.batch_size
    for i in range(0, len(texts), bs):
        batch = texts[i : i + bs]
        user = "\n\n".join(f"[{j}] {t[:600]}" for j, t in enumerate(batch))
        data = client.generate_json(system, user, purpose="semantic_borderline")
        labels = list(data.get("labels", []))
        if len(labels) != len(batch):
            log.warning("borderline_llm_label_count_mismatch", expected=len(batch), got=len(labels))
            labels = [False] * len(batch)
        results.extend(bool(x) for x in labels)
    return results


def run_semantic(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("filter_semantic")
    require_input(cfg.candidates_path, "filter-lexicon")
    df = pl.read_parquet(cfg.candidates_path)
    rows_in = df.height

    if not cfg.semantic.enabled:
        log.warning("semantic_filter_disabled", note="Passing all candidates through.")
        df.write_parquet(cfg.semantic_path)
        manifest.step_finish("filter_semantic", rows_in=rows_in, rows_out=rows_in, skipped=True)
        return

    texts = (
        df.select(
            (pl.col("title").fill_null("") + pl.lit("\n") + pl.col("body").fill_null(""))
            .str.strip_chars()
            .alias("text")
        )
        .get_column("text")
        .to_list()
    )

    embedder = Embedder(cfg.semantic.model_name, cfg.semantic.embed_batch_size)
    seeds = load_seeds(cfg.semantic.seeds_path)
    seed_emb = embedder.embed(seeds)

    # Candidate embeddings are cached: re-running with a new keep_threshold
    # (calibration is expected, spec section 16) skips the expensive embed.
    cand_ids = df.get_column("id").to_list()
    cached = load_embeddings(cfg.candidate_embeddings_path, cfg.candidate_embedding_ids_path)
    if cached is not None and cached[0] == cand_ids:
        log.info("semantic_using_cached_candidate_embeddings", rows=len(cand_ids))
        emb = cached[1]
    else:
        emb = embedder.embed(texts)
        save_embeddings(
            cand_ids, emb, cfg.candidate_embeddings_path, cfg.candidate_embedding_ids_path
        )
    sims = max_cosine_vs_seeds(emb, seed_emb)

    # Log the similarity distribution — this is the calibration evidence for
    # keep_threshold (an explicitly uncertain [PARAMETER]).
    import numpy as np

    quantiles = {
        f"p{int(q * 100)}": round(float(np.quantile(sims, q)), 4)
        for q in (0.5, 0.75, 0.9, 0.95, 0.99)
    }
    log.info("semantic_similarity_distribution", **quantiles, threshold=cfg.semantic.keep_threshold)

    df = df.with_columns(pl.Series("seed_similarity", sims, dtype=pl.Float32))
    keep_mask = sims >= cfg.semantic.keep_threshold

    n_borderline_kept = 0
    if cfg.semantic.llm_borderline.enabled:
        borderline_idx = [
            i
            for i, s in enumerate(sims)
            if cfg.semantic.borderline_low <= s < cfg.semantic.keep_threshold
        ]
        if borderline_idx:
            labels = _classify_borderline_llm([texts[i] for i in borderline_idx], cfg, manifest)
            for i, keep in zip(borderline_idx, labels):
                if keep:
                    keep_mask[i] = True
                    n_borderline_kept += 1

    kept = df.filter(pl.Series(keep_mask))
    cfg.semantic_path.parent.mkdir(parents=True, exist_ok=True)
    kept = kept.sort("id")
    kept.write_parquet(cfg.semantic_path)

    # Cache embeddings of the KEPT rows for the clustering step (sorted by id
    # to match the parquet order).
    kept_ids = kept.get_column("id").to_list()
    id_to_idx = {rid: i for i, rid in enumerate(df.get_column("id").to_list())}
    kept_emb = emb[[id_to_idx[rid] for rid in kept_ids]]
    save_embeddings(kept_ids, kept_emb, cfg.embeddings_path, cfg.embedding_ids_path)

    kept_pct = round(100 * kept.height / max(rows_in, 1), 1)
    manifest.step_finish(
        "filter_semantic", rows_in=rows_in, rows_out=kept.height, kept_pct=kept_pct,
        borderline_kept=n_borderline_kept, similarity_quantiles=quantiles,
    )
    log.info("semantic_done", rows_in=rows_in, rows_out=kept.height, kept_pct=kept_pct)
