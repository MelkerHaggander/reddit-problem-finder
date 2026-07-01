"""Filter cascade levels 1-2: reduction logging + signal scoring (phase 3 milestone)."""

from __future__ import annotations

import polars as pl
import pytest

from rpf.config import AppConfig
from rpf.filter.lexicon import Lexicon, run_lexicon
from rpf.filter.structural import run_structural
from rpf.ingest import run_ingest
from rpf.manifest import RunManifest
from rpf.normalize import run_normalize


@pytest.fixture
def manifest(test_config: AppConfig) -> RunManifest:
    return RunManifest.create(test_config.model_dump(mode="json"), 42, "test")


def test_structural_filter_logs_reductions(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.setenv("RPF_AUTHOR_SALT", "s")
    run_ingest(test_config, manifest)
    run_normalize(test_config, manifest)
    run_structural(test_config, manifest)

    rec = manifest.steps["filter_structural"]
    assert rec.rows_out <= rec.rows_in
    # AK: reduction per sub-step is recorded.
    assert "reductions" in rec.extra
    assert {"deleted_empty", "length", "language", "exact_dup"} <= set(rec.extra["reductions"])

    df = pl.read_parquet(test_config.structural_path)
    assert df.height == rec.rows_out
    assert (df.get_column("lang") == "en").all()


def test_lexicon_scores_problem_text_higher():
    lex = Lexicon.load(AppConfig(industry="x", subreddits=["a"]).lexicon.path)
    problem, _ = lex.score("I can't find a tool for this, it's so frustrating and broken")
    neutral, _ = lex.score("The weather is nice today and the market opened higher")
    assert problem > neutral
    assert neutral == 0.0


def test_lexicon_strong_pattern_keeps():
    lex = Lexicon.load(AppConfig(industry="x", subreddits=["a"]).lexicon.path)
    _, strong = lex.score("I wish there was an app that did my taxes for free")
    assert strong


def test_lexicon_filter_end_to_end(test_config, dump_dir, manifest, monkeypatch):
    monkeypatch.setenv("RPF_AUTHOR_SALT", "s")
    run_ingest(test_config, manifest)
    run_normalize(test_config, manifest)
    run_structural(test_config, manifest)
    run_lexicon(test_config, manifest)

    df = pl.read_parquet(test_config.candidates_path)
    assert df.height > 0  # fixtures contain clear problem expressions
    assert df.get_column("is_problem_candidate").all()
    assert df.get_column("problem_signal_score").null_count() == 0
