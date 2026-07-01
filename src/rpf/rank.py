"""Step 6 - Aggregation + ranking [FAST] structure, [PARAMETER] weights.

final_score = a1*frequency + a2*severity + a3*trend + a4*breadth + a5*solvability

Clusters the LLM flagged as the same problem are merged (union-find).
Trend: declining problems are penalized, rising ones rewarded — computed from
monthly post counts (slope) + share of posts within the recency window.
Deterministic: stable sort with cluster-id tie-breaking (spec 1.5 repro).
"""

from __future__ import annotations

import json

import numpy as np
import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()


class UnionFind:
    def __init__(self, items: list[int]):
        self.parent = {i: i for i in items}

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Deterministic: smaller id becomes the root.
            lo, hi = min(ra, rb), max(ra, rb)
            self.parent[hi] = lo


def _minmax(x: np.ndarray) -> np.ndarray:
    lo, hi = float(np.min(x)), float(np.max(x))
    if hi - lo < 1e-12:
        return np.full_like(x, 0.5)
    return (x - lo) / (hi - lo)


def _month_index(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7])


def _trend_stats(
    months: pl.DataFrame, member_ids: list[int], recency_cutoff: int
) -> tuple[float, float]:
    """Return (slope, share_recent) for the merged problem's monthly counts.

    UNCERTAIN heuristic: linear slope over the monthly series normalized by
    its mean; adequate for rising/stable/falling labels, not forecasting.
    The recency cutoff is anchored to the newest month IN THE DATA (not wall
    clock) so identical input yields identical rankings (spec 1.5).
    """
    sub = months.filter(pl.col("cluster_id").is_in(member_ids))
    if sub.height == 0:
        return 0.0, 0.0
    series = sub.group_by("month").agg(pl.col("n").sum()).sort("month")
    counts = series.get_column("n").to_numpy().astype(np.float64)
    month_keys = series.get_column("month").to_list()
    if len(counts) >= 3:
        slope = float(np.polyfit(np.arange(len(counts)), counts, 1)[0]) / max(counts.mean(), 1.0)
    else:
        slope = 0.0
    recent = sum(
        n for m, n in zip(month_keys, counts) if _month_index(m) >= recency_cutoff
    )
    share_recent = float(recent / max(counts.sum(), 1.0))
    return slope, share_recent


def trend_label(slope: float) -> str:
    if slope > 0.05:
        return "rising"
    if slope < -0.05:
        return "falling"
    return "stable"


def run_rank(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("rank")
    require_input(cfg.synthesis_path, "synthesize")
    synth = pl.read_parquet(cfg.synthesis_path)
    meta = pl.read_parquet(cfg.clusters_path)
    months = pl.read_parquet(cfg.cluster_months_path)

    cluster_ids = sorted(synth.get_column("cluster_id").to_list())
    uf = UnionFind(cluster_ids)
    for row in synth.iter_rows(named=True):
        for other in json.loads(row["merge_with_cluster_ids"]):
            if other in uf.parent and other != row["cluster_id"]:
                uf.union(row["cluster_id"], other)

    groups: dict[int, list[int]] = {}
    for cid in cluster_ids:
        groups.setdefault(uf.find(cid), []).append(cid)

    meta_by_id = {r["cluster_id"]: r for r in meta.to_dicts()}
    synth_by_id = {r["cluster_id"]: r for r in synth.to_dicts()}

    # Recency anchored to the newest month present in the data (deterministic).
    latest_month = max(months.get_column("month").to_list())
    recency_cutoff = _month_index(latest_month) - cfg.window.recency_months + 1

    rows = []
    for root in sorted(groups):
        members = sorted(groups[root])
        m_meta = [meta_by_id[c] for c in members if c in meta_by_id]
        sizes = np.array([m["size"] for m in m_meta], dtype=np.float64)
        frequency = float(sizes.sum())
        # Severity: size-weighted blend of median and p90 pain across members.
        severity = float(
            np.average(
                [0.6 * m["pain_median"] + 0.4 * m["pain_p90"] for m in m_meta], weights=sizes
            )
        )
        subreddits = sorted({s for m in m_meta for s in m["subreddits"]})
        slope, share_recent = _trend_stats(months, members, recency_cutoff)
        # Representative synthesis = largest member cluster (deterministic tie-break on id).
        rep = synth_by_id[max(members, key=lambda c: (meta_by_id[c]["size"], -c))]
        # Solvability: size-weighted mean of members' values.
        solv = float(
            np.average([synth_by_id[c]["solvability_value"] for c in members], weights=sizes)
        )
        rows.append(
            {
                "problem_id": root,
                "member_cluster_ids": json.dumps(members),
                "problem_name": rep["problem_name"],
                "description": rep["description"],
                "severity_rationale": rep["severity_rationale"],
                "who": rep["who"],
                "why_root_cause": rep["why_root_cause"],
                "solvable_by_software": rep["solvable_by_software"],
                "confidence": rep["confidence"],
                "dry_run": bool(rep.get("dry_run", False)),
                "frequency": frequency,
                "severity": severity,
                "trend_slope": slope,
                "trend": trend_label(slope),
                "share_recent": share_recent,
                "n_subreddits": len(subreddits),
                "subreddits": json.dumps(subreddits),
                "solvability": solv,
            }
        )

    df = pl.DataFrame(rows)
    w = cfg.rank_weights
    freq_n = _minmax(np.log1p(df.get_column("frequency").to_numpy()))
    sev_n = _minmax(df.get_column("severity").to_numpy())
    # Trend score: slope (normalized) blended with recent share — a problem
    # with no recent posts is stale regardless of historical slope.
    trend_n = 0.5 * _minmax(df.get_column("trend_slope").to_numpy()) + 0.5 * df.get_column(
        "share_recent"
    ).to_numpy()
    breadth_n = _minmax(df.get_column("n_subreddits").to_numpy().astype(np.float64))
    solv = df.get_column("solvability").to_numpy()

    final = (
        w.a1_frequency * freq_n
        + w.a2_severity * sev_n
        + w.a3_trend * trend_n
        + w.a4_breadth * breadth_n
        + w.a5_solvability * solv
    )
    df = (
        df.with_columns(
            pl.Series("frequency_norm", freq_n),
            pl.Series("severity_norm", sev_n),
            pl.Series("trend_norm", trend_n),
            pl.Series("breadth_norm", breadth_n),
            pl.Series("final_score", final),
        )
        # Deterministic ranking (spec 1.5): score desc, problem_id asc as tie-break.
        .sort(["final_score", "problem_id"], descending=[True, False])
        .with_row_index("rank", offset=1)
    )

    cfg.ranked_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(cfg.ranked_path)
    manifest.step_finish("rank", rows_in=len(cluster_ids), rows_out=df.height,
                         merged_groups=len(groups))
    log.info("rank_done", problems=df.height, merged_from=len(cluster_ids))
