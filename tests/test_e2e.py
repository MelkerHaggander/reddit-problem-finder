"""End-to-end smoke + reproducibility test (spec phase 8, criteria 1 & 6).

Runs the WHOLE pipeline (ingest -> report) twice on the same SYNTHETIC fixture
dump with the same seed and asserts identical rankings. The kill switch is on:
synthesis writes marked [DRY RUN] placeholders, so no external calls and no
cost. This verifies pipeline mechanics and determinism — it does NOT replace
the real phase-8 run on actual bulk data (which requires downloaded dumps).

Requires the [ml] extras; downloads the embedding model on first run.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
import zstandard

pytest.importorskip("sentence_transformers")

from rpf.config import AppConfig
from rpf.manifest import RunManifest

# --- synthetic corpus: 3 problem themes + noise, spread over months ---

THEMES = [
    (
        "Tracking my portfolio across {n} brokers is {adj}. I can't get a "
        "consolidated view and I waste hours in spreadsheets every {period}. "
        "Is there a tool that just shows everything in one place?"
    ),
    (
        "Calculating cost basis for taxes is {adj}. My broker's export "
        "constantly fails and I have to fix the CSV manually every {period}. "
        "I wish there was an app that did this automatically."
    ),
    (
        "I'm struggling to understand the fees I actually pay on my funds. "
        "The statements are {adj} and there is no way to compare across {n} "
        "providers. How do you track your real costs every {period}?"
    ),
]
NOISE = [
    "The market opened higher today and tech stocks led the gains across the board.",
    "Congrats on your first dividend payment, that is a great milestone to celebrate.",
    "Here is a summary of this week's earnings reports from the largest companies.",
]
ADJS = ["a nightmare", "frustrating", "broken", "tedious", "painful", "annoying"]
PERIODS = ["week", "month", "quarter"]


def _make_dump(dumps_dir: Path, seed: int = 7) -> None:
    rng = random.Random(seed)
    rows = []
    i = 0
    for theme_idx, theme in enumerate(THEMES):
        for _ in range(60):
            i += 1
            month_offset = rng.randint(0, 11)
            rows.append(
                {
                    "id": f"e2e{i}",
                    "subreddit": rng.choice(["investing", "stocks"]),
                    "author": f"synthetic_user_{rng.randint(1, 40)}",
                    "created_utc": 1735689600 + month_offset * 2592000 + i,
                    "title": f"Problem report {i} (theme {theme_idx})",
                    "selftext": theme.format(
                        n=rng.randint(2, 5), adj=rng.choice(ADJS), period=rng.choice(PERIODS)
                    )
                    + f" Extra detail token {rng.randint(100, 999)}.",
                    "score": rng.randint(1, 200),
                    "num_comments": rng.randint(0, 30),
                    "permalink": f"/r/investing/comments/e2e{i}/",
                }
            )
    for _ in range(40):
        i += 1
        rows.append(
            {
                "id": f"e2e{i}",
                "subreddit": "investing",
                "author": f"synthetic_user_{rng.randint(1, 40)}",
                "created_utc": 1735689600 + rng.randint(0, 11) * 2592000 + i,
                "title": f"Misc post {i}",
                "selftext": rng.choice(NOISE) + f" Filler {rng.randint(100, 999)}.",
                "score": rng.randint(1, 50),
                "num_comments": rng.randint(0, 5),
                "permalink": f"/r/investing/comments/e2e{i}/",
            }
        )
    dumps_dir.mkdir(parents=True, exist_ok=True)
    cctx = zstandard.ZstdCompressor()
    with (dumps_dir / "investing_submissions.zst").open("wb") as f:
        f.write(cctx.compress(b"\n".join(json.dumps(r).encode() for r in rows)))


def _e2e_config(data_dir: Path) -> AppConfig:
    cfg = AppConfig(
        industry="e2e-test", subreddits=["investing", "stocks"], data_dir=data_dir, seed=42
    )
    cfg.structural.near_dup.enabled = True
    cfg.semantic.keep_threshold = 0.30  # small synthetic corpus, looser gate
    cfg.cluster.min_cluster_size = 5
    cfg.cluster.umap_n_components = 5
    cfg.cluster.umap_n_neighbors = 10
    return cfg


def _run_pipeline(data_dir: Path) -> list[dict]:
    import numpy as np

    from rpf.cluster import run_cluster
    from rpf.filter.lexicon import run_lexicon
    from rpf.filter.semantic import run_semantic
    from rpf.filter.structural import run_structural
    from rpf.ingest import run_ingest
    from rpf.llm.synthesize import run_synthesize
    from rpf.normalize import run_normalize
    from rpf.rank import run_rank
    from rpf.report import run_report
    from rpf.score import run_score

    cfg = _e2e_config(data_dir)
    _make_dump(cfg.dumps_dir)
    random.seed(cfg.seed)
    np.random.seed(cfg.seed)
    manifest = RunManifest.create(cfg.model_dump(mode="json"), cfg.seed, cfg.industry)
    for step in [
        run_ingest, run_normalize, run_structural, run_lexicon,
        run_semantic, run_score, run_cluster, run_synthesize, run_rank, run_report,
    ]:
        step(cfg, manifest)
    payload = json.loads(cfg.problems_json_path.read_text(encoding="utf-8"))
    return payload["problems"]


def test_e2e_dry_run_and_reproducible(tmp_path, monkeypatch):
    monkeypatch.setenv("RPF_KILL_SWITCH", "1")  # no external calls, no cost
    monkeypatch.setenv("RPF_AUTHOR_SALT", "e2e-salt")

    problems_a = _run_pipeline(tmp_path / "run_a")

    # Success criterion 3 (structure): every problem has the required fields
    # and >= 5 pseudonymized quotes.
    assert len(problems_a) >= 1
    for p in problems_a:
        assert p["dry_run"] is True  # placeholders are explicitly marked
        assert len(p["quotes"]) >= 5
        for key in ["problem_name", "description", "frequency", "severity_score",
                    "who", "why_root_cause", "trend", "subreddits"]:
            assert key in p
        for q in p["quotes"]:
            assert "synthetic_user_" not in q["quote"]

    # Success criterion 6: same input + same seed => same ranking.
    problems_b = _run_pipeline(tmp_path / "run_b")
    ranking_a = [(p["rank"], p["problem_id"], p["frequency"], p["final_score"]) for p in problems_a]
    ranking_b = [(p["rank"], p["problem_id"], p["frequency"], p["final_score"]) for p in problems_b]
    assert ranking_a == ranking_b
