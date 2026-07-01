"""Shared test fixtures.

NOTE: all records here are SYNTHETIC unit-test fixtures (invented usernames
and texts) used to verify pipeline mechanics. They are never used as analysis
input — the pipeline refuses to run without real bulk dumps (spec rule 5).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import zstandard

from rpf.config import AppConfig


TEST_AUTHORS = ["alice_test_user", "bob_test_user", "carol_test_user"]


def make_submission(i: int, author: str, subreddit: str = "investing") -> dict:
    return {
        "id": f"sub{i}",
        "subreddit": subreddit,
        "author": author,
        "created_utc": 1700000000 + i * 86400,
        "title": f"I can't track my portfolio across brokers, attempt {i}",
        "selftext": (
            "I am struggling to keep track of my positions across three different "
            "brokers and it is frustrating. Is there a tool that consolidates this? "
            f"Variant {i} of this complaint with extra words for length."
        ),
        "score": 10 + i,
        "num_comments": 3,
        "permalink": f"/r/{subreddit}/comments/sub{i}/",
    }


def make_comment(i: int, author: str, subreddit: str = "stocks") -> dict:
    return {
        "id": f"com{i}",
        "subreddit": subreddit,
        "author": author,
        "created_utc": 1700000000 + i * 86400,
        "body": (
            "Same problem here, the export constantly fails and I have to do it "
            f"manually every month which wastes hours. Unique filler {i}."
        ),
        "score": 5 + i,
        "parent_id": "t3_sub1",
        "permalink": f"/r/{subreddit}/comments/sub1/x/com{i}/",
    }


@pytest.fixture
def test_config(tmp_path: Path) -> AppConfig:
    cfg = AppConfig(
        industry="test-industry",
        subreddits=["investing", "stocks"],
        data_dir=tmp_path / "data",
    )
    cfg.structural.near_dup.enabled = False  # keep unit tests fast
    return cfg


@pytest.fixture
def dump_dir(test_config: AppConfig) -> Path:
    """Write a small synthetic zst-ndjson dump pair into the dumps dir."""
    d = test_config.dumps_dir
    d.mkdir(parents=True, exist_ok=True)
    cctx = zstandard.ZstdCompressor()

    subs = [make_submission(i, TEST_AUTHORS[i % len(TEST_AUTHORS)]) for i in range(12)]
    subs.append({**make_submission(99, "AutoModerator"), "id": "bot1"})
    with (d / "investing_submissions.zst").open("wb") as f:
        f.write(cctx.compress(b"\n".join(json.dumps(r).encode() for r in subs)))

    coms = [make_comment(i, TEST_AUTHORS[i % len(TEST_AUTHORS)]) for i in range(12)]
    with (d / "stocks_comments.zst").open("wb") as f:
        f.write(cctx.compress(b"\n".join(json.dumps(r).encode() for r in coms)))
    return d
