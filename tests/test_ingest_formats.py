"""Ingest must detect compression from magic bytes, not file extension.

Regression test for a real case: the Arctic Shift download tool delivered
plain uncompressed jsonl in files named *.zst.
"""

from __future__ import annotations

import gzip
import json

import polars as pl
import pytest

from rpf.config import AppConfig
from rpf.ingest import detect_compression, find_dump_files, run_ingest
from rpf.manifest import RunManifest
from tests.conftest import make_comment, make_submission


@pytest.fixture
def manifest(test_config: AppConfig) -> RunManifest:
    return RunManifest.create(test_config.model_dump(mode="json"), 42, "test")


def _ndjson_bytes(rows: list[dict]) -> bytes:
    return b"\n".join(json.dumps(r).encode() for r in rows)


def test_plain_jsonl_in_zst_named_file(test_config, manifest):
    """The exact user-reported case: .zst extension, plain jsonl content."""
    d = test_config.dumps_dir
    d.mkdir(parents=True, exist_ok=True)
    rows = [make_submission(i, "plain_author") for i in range(5)]
    (d / "investing_posts.zst").write_bytes(_ndjson_bytes(rows))
    assert detect_compression(d / "investing_posts.zst") == "plain"

    run_ingest(test_config, manifest)
    df = pl.concat(
        [pl.read_parquet(p) for p in test_config.raw_parquet_dir.glob("*/part_*.parquet")]
    )
    assert df.height == 5
    # "_posts" filename maps to submissions.
    assert set(df.get_column("kind").to_list()) == {"submission"}


def test_filename_r_prefix_matches_subreddit(test_config):
    """Arctic Shift names files 'r_medicine_comments' — the leading r_ must not
    break subreddit matching. Also: .crswap temp files must be ignored."""
    d = test_config.dumps_dir
    d.mkdir(parents=True, exist_ok=True)
    (d / "r_investing_posts.jsonl").write_text("{}", encoding="utf-8")
    (d / "r_stocks_comments.jsonl").write_text("{}", encoding="utf-8")
    (d / "r_stocks_comments.jsonl.crswap").write_text("partial", encoding="utf-8")

    matched = find_dump_files(d, test_config.subreddits)
    names = {p.name for p in matched}
    assert names == {"r_investing_posts.jsonl", "r_stocks_comments.jsonl"}
    assert matched[d / "r_investing_posts.jsonl"] == "investing"
    # The .crswap temp file is not picked up.
    assert not any(p.name.endswith(".crswap") for p in matched)


def test_gzip_and_jsonl_extensions(test_config, manifest):
    d = test_config.dumps_dir
    d.mkdir(parents=True, exist_ok=True)
    subs = [make_submission(i, "gz_author") for i in range(3)]
    with gzip.open(d / "investing_submissions.gz", "wb") as f:
        f.write(_ndjson_bytes(subs))
    coms = [make_comment(i, "jsonl_author") for i in range(4)]
    (d / "stocks_comments.jsonl").write_bytes(_ndjson_bytes(coms))

    assert detect_compression(d / "investing_submissions.gz") == "gzip"
    run_ingest(test_config, manifest)
    df = pl.concat(
        [pl.read_parquet(p) for p in test_config.raw_parquet_dir.glob("*/part_*.parquet")]
    )
    assert df.height == 7
    assert set(df.get_column("kind").to_list()) == {"submission", "comment"}
