"""Filter cascade level 4 - pain scoring (composite, spec 7.4).

pain_score = w1*engagement + w2*emotional + w3*problem_signal
           + w4*specificity + w5*recency

[FAST] Engagement is normalized PER SUBREDDIT (percentile rank of
log1p(score + replies)) — raw scores are not comparable across communities,
and Reddit fuzzes scores, so engagement is a signal, not a measurement.

UNCERTAIN: emotional intensity and specificity are heuristics (VADER + simple
text statistics), not calibrated against labeled data. Treat component values
as relative, not absolute.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timezone

import numpy as np
import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()

_CAPS_RE = re.compile(r"\b[A-Z]{3,}\b")
_NUM_RE = re.compile(r"\$?\d[\d,.]*%?")
_TOOLISH_RE = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")  # CamelCase product names


def _emotional_intensity(texts: list[str]) -> np.ndarray:
    """0..1 heuristic: negative sentiment magnitude + exclamation + shouting."""
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

    analyzer = SentimentIntensityAnalyzer()
    out = np.zeros(len(texts), dtype=np.float64)
    for i, t in enumerate(texts):
        sample = t[:1000]
        compound = analyzer.polarity_scores(sample)["compound"]
        neg_mag = max(0.0, -compound)  # pain reads negative; positive rants are rare
        exclaim = min(sample.count("!") / 3.0, 1.0)
        words = sample.split()
        caps = min(len(_CAPS_RE.findall(sample)) / max(len(words), 1) * 10, 1.0)
        out[i] = 0.7 * neg_mag + 0.15 * exclaim + 0.15 * caps
    return out


def _specificity(texts: list[str]) -> np.ndarray:
    """0..1 heuristic: density of numbers, currency, tickers, tool-like names."""
    out = np.zeros(len(texts), dtype=np.float64)
    for i, t in enumerate(texts):
        sample = t[:2000]
        words = max(len(sample.split()), 1)
        concrete = len(_NUM_RE.findall(sample)) + len(_TOOLISH_RE.findall(sample))
        out[i] = min(concrete / words * 10, 1.0)
    return out


def _minmax(x: np.ndarray) -> np.ndarray:
    lo, hi = float(np.min(x)), float(np.max(x))
    if hi - lo < 1e-12:
        return np.zeros_like(x)
    return (x - lo) / (hi - lo)


def run_score(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("pain_score")
    require_input(cfg.semantic_path, "filter-semantic")
    df = pl.read_parquet(cfg.semantic_path)
    rows_in = df.height
    if rows_in == 0:
        raise RuntimeError(
            "No candidates survived the semantic filter, so there is nothing to "
            "score. Lower semantic.keep_threshold or lexicon.keep_threshold."
        )
    w = cfg.pain_weights

    # w1: engagement, percentile rank of log1p(score+replies) per subreddit.
    df = df.with_columns(
        (pl.col("score").clip(lower_bound=0) + pl.col("num_replies").fill_null(0))
        .log1p()
        .alias("_eng_raw")
    ).with_columns(
        ((pl.col("_eng_raw").rank("average").over("subreddit") - 1)
         / (pl.col("id").count().over("subreddit") - 1).clip(lower_bound=1))
        .alias("_engagement")
    )

    texts = (
        df.select(
            (pl.col("title").fill_null("") + pl.lit("\n") + pl.col("body").fill_null(""))
            .str.strip_chars()
            .alias("text")
        )
        .get_column("text")
        .to_list()
    )
    emotional = _emotional_intensity(texts)
    specificity = _specificity(texts)

    # w3: problem signal from level 2, min-max normalized over the candidate set.
    signal = _minmax(df.get_column("problem_signal_score").to_numpy().astype(np.float64))

    # w5: document recency, linear 0..1 from window start to the NEWEST post in
    # the dataset (not wall clock — reproducibility requires that same input +
    # seed gives identical scores regardless of when the pipeline runs).
    start_ts = datetime.combine(cfg.window.start_date, time(), tzinfo=timezone.utc).timestamp()
    created = df.get_column("created_utc").to_numpy().astype(np.float64)
    end_ts = float(created.max())
    recency = np.clip((created - start_ts) / max(end_ts - start_ts, 1.0), 0.0, 1.0)

    engagement = df.get_column("_engagement").to_numpy().astype(np.float64)
    pain = (
        w.w1_engagement * engagement
        + w.w2_emotional * emotional
        + w.w3_problem_signal * signal
        + w.w4_specificity * specificity
        + w.w5_recency * recency
    )

    df = (
        df.with_columns(pl.Series("pain_score", pain, dtype=pl.Float64))
        .drop("_eng_raw", "_engagement")
        .sort("id")
    )
    cfg.scored_path.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(cfg.scored_path)
    manifest.step_finish(
        "pain_score", rows_in=rows_in, rows_out=df.height,
        pain_median=float(np.median(pain)) if len(pain) else None,
    )
    log.info("pain_score_done", rows=df.height, median=round(float(np.median(pain)), 4) if len(pain) else None)
