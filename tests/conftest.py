"""Shared fixtures. No test touches the network or the user's own data folder."""

from __future__ import annotations

import os

# Small matrices do not gain from several threads, and test files can then run side by side.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import pytest

from rpf.db import APP_SCHEMA, Db


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("RPF_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RPF_NO_KEYRING", "1")
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    for name in (
        "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
        "OVH_AI_ENDPOINTS_ACCESS_TOKEN", "RPF_CUSTOM_API_KEY", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET",
    ):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "home"


@pytest.fixture
def app_db(tmp_path):
    with Db(tmp_path / "app.db", APP_SCHEMA) as db:
        yield db
