"""Canonical schema acceptance (spec section 5 + step 2 AK)."""

from __future__ import annotations

import polars as pl
import pytest

from rpf.config import AppConfig, load_config
from rpf.ingest import run_ingest
from rpf.manifest import RunManifest
from rpf.normalize import CANONICAL_SCHEMA, run_normalize


@pytest.fixture
def manifest(test_config: AppConfig) -> RunManifest:
    return RunManifest.create(test_config.model_dump(mode="json"), 42, "test")


def test_canonical_schema_columns_and_types(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.setenv("RPF_AUTHOR_SALT", "s")
    run_ingest(test_config, manifest)
    run_normalize(test_config, manifest)
    df = pl.read_parquet(test_config.canonical_path)

    assert list(df.columns) == list(CANONICAL_SCHEMA.keys())
    for col, dtype in CANONICAL_SCHEMA.items():
        assert df.schema[col] == dtype, f"{col}: {df.schema[col]} != {dtype}"

    # Required fields are non-null.
    for col in ["id", "type", "subreddit", "industry", "author_hash", "created_utc", "body"]:
        assert df.get_column(col).null_count() == 0, f"nulls in required column {col}"

    # Types are constrained.
    assert set(df.get_column("type").unique().to_list()) <= {"submission", "comment"}
    # Submissions carry titles; comments don't.
    assert df.filter(pl.col("type") == "comment").get_column("title").null_count() == \
        df.filter(pl.col("type") == "comment").height


def test_invalid_config_rejected(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("industry: x\nsubreddits: []\n", encoding="utf-8")
    with pytest.raises(Exception):
        load_config(bad)


def test_missing_config_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nope.yaml")


def test_ingest_refuses_empty_dumps(test_config, manifest):
    """Spec rule 5: no data source -> stop and report, never fabricate."""
    with pytest.raises(FileNotFoundError):
        run_ingest(test_config, manifest)
