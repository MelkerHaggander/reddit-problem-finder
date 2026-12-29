"""Shared fixtures. No test touches the user's own data folder, and only those marked `internet` reach the network."""

from __future__ import annotations

import os
import socket

# Small matrices do not gain from several threads, and test files can then run side by side.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import pytest

from fpf.db import APP_SCHEMA, Db


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    monkeypatch.setenv("FPF_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FPF_NO_KEYRING", "1")
    monkeypatch.delenv("FPF_KILL_SWITCH", raising=False)
    for name in (
        "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
        "OVH_AI_ENDPOINTS_ACCESS_TOKEN", "FPF_CUSTOM_API_KEY", "REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET",
        "FPF_GITHUB_KEY", "FPF_USER_AGENT",
    ):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "home"


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    """Nothing outside this computer is reached, not even by mistake."""
    if request.node.get_closest_marker("internet"):
        return
    real = socket.getaddrinfo

    def only_here(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(f"a test tried to reach {host}")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", only_here)
    for name in [n for n in os.environ if n.lower() in ("http_proxy", "https_proxy", "all_proxy")]:
        monkeypatch.delenv(name)


@pytest.fixture
def app_db(tmp_path):
    with Db(tmp_path / "app.db", APP_SCHEMA) as db:
        yield db
