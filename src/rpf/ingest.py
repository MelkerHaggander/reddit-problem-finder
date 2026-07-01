"""Step 1 - Ingest: stream ndjson bulk dumps to per-subreddit Parquet.

Data sources (no manual URL entry, spec section 3.3):
  - Arctic Shift per-subreddit dumps / monthly dumps
  - Pushshift per-subreddit dumps via Academic Torrents
Place downloaded dump files in data/raw/dumps/. Recognized layouts:
  - per-subreddit: <subreddit>_submissions.* / <subreddit>_posts.* /
    <subreddit>_comments.*
  - monthly: RS_YYYY-MM.* (submissions) / RC_YYYY-MM.* (comments),
    filtered on the `subreddit` field while streaming.

Compression is detected from the file's MAGIC BYTES, not the extension —
the Arctic Shift download tool can deliver plain jsonl in files named .zst.
Supported: zstd, gzip, plain ndjson.

NEVER fabricates data: if no dump file covers a configured subreddit the run
stops with an error (spec rule 5).
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any

import polars as pl
import structlog
import zstandard

from rpf.config import AppConfig
from rpf.manifest import RunManifest

log = structlog.get_logger()

BATCH_ROWS = 50_000

# Raw fields kept at ingest (data minimization starts here; everything else
# in the source records is dropped immediately).
RAW_FIELDS = [
    "id",
    "kind",
    "subreddit",
    "author",
    "created_utc",
    "title",
    "selftext",
    "body",
    "score",
    "num_comments",
    "parent_id",
    "permalink",
]

RAW_SCHEMA: dict[str, pl.DataType] = {
    "id": pl.Utf8,
    "kind": pl.Utf8,
    "subreddit": pl.Utf8,
    "author": pl.Utf8,
    "created_utc": pl.Int64,
    "title": pl.Utf8,
    "selftext": pl.Utf8,
    "body": pl.Utf8,
    "score": pl.Int64,
    "num_comments": pl.Int64,
    "parent_id": pl.Utf8,
    "permalink": pl.Utf8,
}


ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GZIP_MAGIC = b"\x1f\x8b"


def detect_compression(path: Path) -> str:
    """Sniff magic bytes: 'zstd' | 'gzip' | 'plain'. Extensions lie."""
    with path.open("rb") as fh:
        magic = fh.read(4)
    if magic[:4] == ZSTD_MAGIC:
        return "zstd"
    if magic[:2] == GZIP_MAGIC:
        return "gzip"
    return "plain"


def stream_ndjson(path: Path) -> Iterator[dict[str, Any]]:
    """Stream an ndjson dump line by line (never load fully into memory).

    Decompresses zstd/gzip transparently based on magic bytes; files that are
    actually plain text are read as-is regardless of their extension.
    """
    compression = detect_compression(path)
    log.info("ingest_compression_detected", file=path.name, compression=compression)
    with path.open("rb") as fh:
        if compression == "zstd":
            dctx = zstandard.ZstdDecompressor(max_window_size=2**31)
            stream = dctx.stream_reader(fh)
        elif compression == "gzip":
            import gzip

            stream = gzip.open(fh, "rb")
        else:
            stream = fh
        text = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
        for line in text:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                # Corrupt lines happen in community dumps; count, don't crash.
                yield {"__bad_line__": True}


def _detect_kind(rec: dict[str, Any], filename: str) -> str:
    name = filename.lower()
    if "submission" in name or "post" in name or name.startswith("rs_"):
        return "submission"
    if "comment" in name or name.startswith("rc_"):
        return "comment"
    return "submission" if "title" in rec else "comment"


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _extract(rec: dict[str, Any], kind: str) -> dict[str, Any]:
    return {
        "id": str(rec.get("id") or ""),
        "kind": kind,
        "subreddit": str(rec.get("subreddit") or ""),
        "author": str(rec.get("author") or ""),
        "created_utc": _to_int(rec.get("created_utc")),
        "title": rec.get("title"),
        "selftext": rec.get("selftext"),
        "body": rec.get("body"),
        "score": _to_int(rec.get("score")),
        "num_comments": _to_int(rec.get("num_comments"), default=-1),
        "parent_id": rec.get("parent_id"),
        "permalink": rec.get("permalink"),
    }


DUMP_EXTENSIONS = ("*.zst", "*.jsonl", "*.ndjson", "*.json", "*.gz")


def find_dump_files(dumps_dir: Path, subreddits: list[str]) -> dict[Path, str | None]:
    """Map dump file -> subreddit (per-sub file) or None (monthly, filter in-stream)."""
    result: dict[Path, str | None] = {}
    if not dumps_dir.exists():
        return result
    sub_lower = {s.lower(): s for s in subreddits}
    files = sorted({f for pattern in DUMP_EXTENSIONS for f in dumps_dir.glob(pattern)})
    for f in files:
        stem = f.stem.lower()  # e.g. "investing_submissions" or "rs_2023-01"
        if stem.startswith(("rs_", "rc_")):
            result[f] = None
            continue
        # Tolerate a leading "r_"/"r-" prefix (Arctic Shift names files like
        # "r_medicine_comments"); strip it before matching the subreddit name.
        norm = stem[2:] if stem.startswith(("r_", "r-")) else stem
        for key, original in sub_lower.items():
            if norm.startswith(key + "_") or norm == key:
                result[f] = original
                break
    return result


def run_ingest(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("ingest")
    files = find_dump_files(cfg.dumps_dir, cfg.subreddits)
    if not files:
        raise FileNotFoundError(
            f"No bulk dump files ({', '.join(DUMP_EXTENSIONS)}) found in "
            f"{cfg.dumps_dir} matching subreddits {cfg.subreddits}. Download "
            "Arctic Shift per-subreddit dumps "
            "(https://arctic-shift.photon-reddit.com/download-tool) or "
            "monthly RS_/RC_ dumps and place them there. "
            "The pipeline does not fabricate data (spec rule 5)."
        )

    wanted = {s.lower() for s in cfg.subreddits}
    start_ts = int(
        datetime.combine(cfg.window.start_date, time(), tzinfo=timezone.utc).timestamp()
    )

    counts: dict[str, int] = {s: 0 for s in cfg.subreddits}
    bad_lines = 0
    batches: dict[str, list[dict[str, Any]]] = {}
    part_no: dict[str, int] = {}

    def flush(sub: str) -> None:
        rows = batches.get(sub) or []
        if not rows:
            return
        out_dir = cfg.raw_parquet_dir / sub
        out_dir.mkdir(parents=True, exist_ok=True)
        n = part_no.get(sub, 0)
        pl.DataFrame(rows, schema=RAW_SCHEMA).write_parquet(out_dir / f"part_{n:04d}.parquet")
        part_no[sub] = n + 1
        batches[sub] = []

    for path, fixed_sub in files.items():
        log.info("ingest_file_start", file=path.name, subreddit=fixed_sub or "(monthly)")
        for rec in stream_ndjson(path):
            if rec.get("__bad_line__"):
                bad_lines += 1
                continue
            sub = str(rec.get("subreddit") or fixed_sub or "")
            if sub.lower() not in wanted:
                continue
            created = _to_int(rec.get("created_utc"))
            if created < start_ts:
                continue
            row = _extract(rec, _detect_kind(rec, path.name))
            row["subreddit"] = sub
            canonical_sub = next(s for s in cfg.subreddits if s.lower() == sub.lower())
            counts[canonical_sub] += 1
            batches.setdefault(canonical_sub, []).append(row)
            if len(batches[canonical_sub]) >= BATCH_ROWS:
                flush(canonical_sub)

    for sub in list(batches):
        flush(sub)

    total = sum(counts.values())
    for sub, n in counts.items():
        if n == 0:
            # AK: empty result for a subreddit is a warning, not a silent failure.
            log.warning("ingest_empty_subreddit", subreddit=sub)
        else:
            log.info("ingest_subreddit_done", subreddit=sub, rows=n)
    if total == 0:
        raise RuntimeError(
            "Ingest produced 0 rows for all subreddits. Check that the dumps "
            "cover the configured subreddits and time window."
        )
    manifest.step_finish(
        "ingest", rows_in=None, rows_out=total, per_subreddit=counts, bad_lines=bad_lines
    )
    log.info("ingest_done", total=total, bad_lines=bad_lines)
