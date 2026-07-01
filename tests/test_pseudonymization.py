"""GDPR acceptance criterion (spec step 2 AK): no plaintext author may exist
in any output file. MUST stay green."""

from __future__ import annotations

import polars as pl
import pytest

from rpf.config import AppConfig
from rpf.ingest import run_ingest
from rpf.manifest import RunManifest
from rpf.normalize import FORBIDDEN_COLUMNS, run_normalize
from rpf.pseudo import hash_value, resolve_salt, scrub_text
from tests.conftest import TEST_AUTHORS


@pytest.fixture
def manifest(test_config: AppConfig) -> RunManifest:
    return RunManifest.create(test_config.model_dump(mode="json"), 42, "test")


def _run_through_normalize(cfg: AppConfig, manifest: RunManifest) -> pl.DataFrame:
    run_ingest(cfg, manifest)
    run_normalize(cfg, manifest)
    return pl.read_parquet(cfg.canonical_path)


def test_no_plaintext_authors_in_canonical(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.delenv("RPF_AUTHOR_SALT", raising=False)
    df = _run_through_normalize(test_config, manifest)

    # No forbidden columns survive.
    assert not FORBIDDEN_COLUMNS.intersection(df.columns)

    # No plaintext author appears in ANY string cell of the output.
    for col in df.columns:
        if df.schema[col] == pl.Utf8:
            values = " ".join(v for v in df.get_column(col).to_list() if v)
            for author in TEST_AUTHORS:
                assert author not in values, f"plaintext author leaked in column {col}"


def test_author_hash_is_salted_sha256(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.setenv("RPF_AUTHOR_SALT", "test-salt-123")
    df = _run_through_normalize(test_config, manifest)
    expected = hash_value(TEST_AUTHORS[0], "test-salt-123")
    assert expected in df.get_column("author_hash").to_list()
    # Unsalted hash must NOT appear (salt actually used).
    import hashlib

    unsalted = hashlib.sha256(TEST_AUTHORS[0].encode()).hexdigest()
    assert unsalted not in df.get_column("author_hash").to_list()


def test_bots_dropped_before_hashing(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.setenv("RPF_AUTHOR_SALT", "test-salt-123")
    df = _run_through_normalize(test_config, manifest)
    bot_hash = hash_value("AutoModerator", "test-salt-123")
    assert bot_hash not in df.get_column("author_hash").to_list()


def test_salt_resolution_persists(tmp_path, monkeypatch):
    monkeypatch.delenv("RPF_AUTHOR_SALT", raising=False)
    salt_file = tmp_path / "secrets" / "author_salt.txt"
    s1 = resolve_salt(salt_file)
    s2 = resolve_salt(salt_file)
    assert s1 == s2 and len(s1) == 64  # stable across runs, 32 random bytes hex


def test_scrub_text_removes_identifiers():
    raw = "ask u/some_user or /u/Other-User, mail me at a.b@example.com"
    scrubbed = scrub_text(raw)
    assert "some_user" not in scrubbed
    assert "Other-User" not in scrubbed
    assert "example.com" not in scrubbed
