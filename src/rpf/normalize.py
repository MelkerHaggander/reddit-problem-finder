"""Step 2 - Normalize to the canonical schema + pseudonymize (GDPR, section 11).

All sources map to ONE schema; the rest of the pipeline never sees source
formats. Authors are hashed SHA-256(salt + author) HERE and plaintext is
dropped — no downstream file may contain a plaintext author
(enforced by tests/test_pseudonymization.py).

Bot removal also happens here (architecturally part of filter level 1, but it
requires plaintext author names, which only exist before hashing — deviation
from the scaffold layout flagged per spec rule 2).
"""

from __future__ import annotations

import re

import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.pseudo import hash_value, resolve_salt

log = structlog.get_logger()

# Canonical schema (spec section 5). Embeddings live in a separate npy file.
CANONICAL_SCHEMA: dict[str, pl.DataType] = {
    "id": pl.Utf8,
    "type": pl.Utf8,  # "submission" | "comment"
    "subreddit": pl.Utf8,
    "industry": pl.Utf8,
    "author_hash": pl.Utf8,  # SHA-256(salt + author) - NEVER plaintext
    "created_utc": pl.Int64,
    "title": pl.Utf8,  # submissions only, else null
    "body": pl.Utf8,
    "score": pl.Int64,  # fuzzed by Reddit -> approximate signal
    "num_replies": pl.Int64,
    "parent_id": pl.Utf8,
    "permalink_hash": pl.Utf8,
    "lang": pl.Utf8,
    "problem_signal_score": pl.Float64,
    "is_problem_candidate": pl.Boolean,
    "pain_score": pl.Float64,
    "cluster_id": pl.Int64,
}

# Columns that must never exist in canonical (or later) outputs.
FORBIDDEN_COLUMNS = {"author", "permalink", "author_fullname", "author_flair_text"}


def run_normalize(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("normalize")
    salt = resolve_salt(cfg.salt_file)
    bot_re = re.compile(cfg.structural.bot_name_regex)
    bot_names = {b.lower() for b in cfg.structural.bot_names}

    parts = sorted(cfg.raw_parquet_dir.glob("*/part_*.parquet"))
    if not parts:
        raise FileNotFoundError(
            f"No raw parquet found under {cfg.raw_parquet_dir}. Run `rpf ingest` first."
        )
    raw = pl.concat([pl.read_parquet(p) for p in parts], how="vertical")
    rows_in = raw.height

    # Bot removal (pre-hashing; requires plaintext author).
    is_bot = pl.col("author").str.to_lowercase().is_in(list(bot_names)) | pl.col(
        "author"
    ).str.contains(bot_re.pattern)
    raw = raw.filter(~is_bot)
    bots_dropped = rows_in - raw.height

    def _hash_series(s: pl.Series) -> pl.Series:
        return pl.Series([hash_value(v, salt) if v else None for v in s], dtype=pl.Utf8)

    canonical = raw.with_columns(
        pl.col("author").map_batches(_hash_series, return_dtype=pl.Utf8).alias("author_hash"),
        pl.col("permalink").map_batches(_hash_series, return_dtype=pl.Utf8).alias("permalink_hash"),
        pl.col("kind").alias("type"),
        pl.lit(cfg.industry).alias("industry"),
        # Submissions: body = selftext. Comments: body = body.
        pl.when(pl.col("kind") == "submission")
        .then(pl.col("selftext").fill_null(""))
        .otherwise(pl.col("body").fill_null(""))
        .alias("body"),
        pl.when(pl.col("kind") == "submission").then(pl.col("title")).otherwise(None).alias("title"),
        pl.when(pl.col("num_comments") >= 0).then(pl.col("num_comments")).otherwise(None).alias(
            "num_replies"
        ),
        pl.lit(None, dtype=pl.Utf8).alias("lang"),
        pl.lit(None, dtype=pl.Float64).alias("problem_signal_score"),
        pl.lit(None, dtype=pl.Boolean).alias("is_problem_candidate"),
        pl.lit(None, dtype=pl.Float64).alias("pain_score"),
        pl.lit(None, dtype=pl.Int64).alias("cluster_id"),
    ).select(list(CANONICAL_SCHEMA.keys()))

    # Hard guarantee: no forbidden plaintext columns in the output.
    leaked = FORBIDDEN_COLUMNS.intersection(canonical.columns)
    if leaked:
        raise RuntimeError(f"Pseudonymization failure: forbidden columns in output: {leaked}")

    cfg.canonical_path.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_parquet(cfg.canonical_path)
    manifest.step_finish(
        "normalize", rows_in=rows_in, rows_out=canonical.height, bots_dropped=bots_dropped
    )
    log.info("normalize_done", rows_in=rows_in, rows_out=canonical.height, bots=bots_dropped)
