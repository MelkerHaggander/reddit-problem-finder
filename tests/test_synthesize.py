"""Synthesis resilience: resume, persist-on-abort, friendly missing-input error."""

from __future__ import annotations

import json

import polars as pl
import pytest

from rpf.config import AppConfig
from rpf.llm import client as client_mod
from rpf.llm.synthesize import run_synthesize
from rpf.manifest import RunManifest


@pytest.fixture
def cfg(tmp_path) -> AppConfig:
    c = AppConfig(industry="t", subreddits=["medicine"], data_dir=tmp_path / "d")
    c.clusters_path.parent.mkdir(parents=True, exist_ok=True)
    return c


def _make_inputs(cfg: AppConfig, cids: list[int]) -> None:
    meta = [
        {"cluster_id": c, "size": 20, "pain_median": 0.3, "pain_p90": 0.5,
         "n_subreddits": 1, "subreddits": ["medicine"], "first_seen_utc": 1,
         "last_seen_utc": 2, "n_unique_authors": 10}
        for c in cids
    ]
    pl.DataFrame(meta).write_parquet(cfg.clusters_path)
    quotes = [
        {"cluster_id": c, "rank": r, "id": f"{c}_{r}", "subreddit": "medicine",
         "created_utc": 1, "pain_score": 0.3, "quote": f"problem text {c} {r}"}
        for c in cids for r in range(6)
    ]
    pl.DataFrame(quotes).write_parquet(cfg.quotes_path)


def _completed_row(cid: int) -> dict:
    return {
        "cluster_id": cid, "dry_run": False, "problem_name": f"prev {cid}",
        "description": "d", "severity_rationale": "s", "who": "unknown",
        "why_root_cause": "r", "merge_with_cluster_ids": json.dumps([]),
        "solvable_by_software": "yes: x", "solvability_value": 1.0, "confidence": "high",
    }


def _canned(self, system, user, purpose):
    return {
        "problem_name": "P", "description": "d", "severity_rationale": "s",
        "who": "unknown", "why_root_cause": "r", "merge_with_cluster_ids": [],
        "solvable_by_software": "yes: x", "confidence": "high",
    }


def _manifest(cfg):
    return RunManifest.create(cfg.model_dump(mode="json"), 42, "t")


def test_missing_input_friendly_error(cfg):
    with pytest.raises(FileNotFoundError, match="rpf cluster"):
        run_synthesize(cfg, _manifest(cfg))


def test_resume_skips_completed_clusters(cfg, monkeypatch):
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    _make_inputs(cfg, [0, 1])
    # Cluster 0 already done in a previous run.
    pl.DataFrame([_completed_row(0)]).write_parquet(cfg.synthesis_path)

    called: list[str] = []

    def spy(self, system, user, purpose):
        called.append(purpose)
        return _canned(self, system, user, purpose)

    monkeypatch.setattr(client_mod.LLMClient, "generate_json", spy)
    run_synthesize(cfg, _manifest(cfg))

    out = pl.read_parquet(cfg.synthesis_path)
    assert set(out.get_column("cluster_id").to_list()) == {0, 1}
    assert called == ["synthesis_c1"]  # cluster 0 resumed, only cluster 1 called


def test_abort_persists_partial(cfg, monkeypatch):
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    _make_inputs(cfg, [0, 1])

    def fail_on_1(self, system, user, purpose):
        if purpose == "synthesis_c1":
            raise RuntimeError("boom")
        return _canned(self, system, user, purpose)

    monkeypatch.setattr(client_mod.LLMClient, "generate_json", fail_on_1)
    with pytest.raises(RuntimeError, match="aborted"):
        run_synthesize(cfg, _manifest(cfg))

    # Cluster 0 was completed before the abort and was persisted (resumable).
    out = pl.read_parquet(cfg.synthesis_path)
    assert out.get_column("cluster_id").to_list() == [0]


def test_dry_run_ignores_resume(cfg, monkeypatch):
    monkeypatch.setenv("RPF_KILL_SWITCH", "1")
    _make_inputs(cfg, [0, 1])
    pl.DataFrame([_completed_row(0)]).write_parquet(cfg.synthesis_path)
    run_synthesize(cfg, _manifest(cfg))
    out = pl.read_parquet(cfg.synthesis_path)
    # Dry run rewrites all clusters as placeholders, ignoring prior real results.
    assert set(out.get_column("cluster_id").to_list()) == {0, 1}
    assert out.get_column("dry_run").all()
