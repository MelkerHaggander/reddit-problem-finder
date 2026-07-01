"""LLM client provider plumbing — exercised offline with fakes (no network).

Covers the real-run code path that cannot be hit in CI without an API key:
safe Gemini text extraction, the generate_json -> cost-record flow, and
JSON parsing of provider responses.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from rpf.config import LLMConfig, LLMModelConfig
from rpf.llm.client import (
    EmptyResponseError,
    LLMClient,
    _gemini_text,
    is_transient_error,
)
from rpf.manifest import RunManifest


def _resp(parts):
    """Build a minimal google-genai-like response object."""
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts), finish_reason="STOP")]
    )


def _part(text=None, thought=False):
    return SimpleNamespace(text=text, thought=thought)


def test_gemini_text_extracts_text():
    resp = _resp([_part('{"problem_name": "x"}')])
    assert _gemini_text(resp) == '{"problem_name": "x"}'


def test_gemini_text_skips_thought_parts():
    resp = _resp([_part("internal reasoning", thought=True), _part('{"a": 1}')])
    assert _gemini_text(resp) == '{"a": 1}'


def test_gemini_text_raises_on_empty():
    # Simulates MAX_TOKENS eaten by thinking: a candidate with no text parts.
    resp = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[]), finish_reason="MAX_TOKENS")]
    )
    with pytest.raises(EmptyResponseError):
        _gemini_text(resp)


def test_gemini_text_raises_on_no_candidates():
    with pytest.raises(EmptyResponseError):
        _gemini_text(SimpleNamespace(candidates=[]))


def _client(tmp_path, monkeypatch):
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    model = LLMModelConfig(
        provider="gemini", model="m", price_in_per_m=1.0, price_out_per_m=2.0,
        context_limit=1_000_000, max_output_tokens=100,
    )
    manifest = RunManifest.create({}, 42, "t")
    # backoff 0 so retry tests don't sleep.
    cfg = LLMConfig(budget_cap_usd=5.0, api_max_retries=3, api_backoff_seconds=0.0)
    return LLMClient(cfg, model, "B", manifest, tmp_path / "m.json")


class _CodedError(Exception):
    def __init__(self, code):
        super().__init__(f"http {code}")
        self.code = code


class _ConnectTimeout(Exception):
    """No status code — classified by name (network error)."""


def test_is_transient_error_by_code():
    assert is_transient_error(_CodedError(429))
    assert is_transient_error(_CodedError(503))
    assert not is_transient_error(_CodedError(400))
    assert not is_transient_error(_CodedError(401))


def test_is_transient_error_by_name():
    assert is_transient_error(_ConnectTimeout())
    assert not is_transient_error(ValueError("nope"))


def test_retry_transient_then_succeeds(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    calls = {"n": 0}

    def flaky(system, user):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _CodedError(429)
        return '{"ok": true}'

    monkeypatch.setattr(client, "_call_provider", flaky)
    out = client.generate_json("s", "u", purpose="t")
    assert out == {"ok": True}
    assert calls["n"] == 3                       # retried twice, succeeded on 3rd
    assert len(client.guard.manifest.llm_calls) == 1   # cost recorded once, on success


def test_non_transient_not_retried(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    calls = {"n": 0}

    def bad(system, user):
        calls["n"] += 1
        raise _CodedError(400)

    monkeypatch.setattr(client, "_call_provider", bad)
    with pytest.raises(_CodedError):
        client.generate_json("s", "u", purpose="t")
    assert calls["n"] == 1                        # 400 fails immediately, no retry
    assert client.guard.manifest.llm_calls == []  # nothing recorded


def test_generate_json_records_cost_and_parses(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(client, "_call_provider", lambda s, u: '```json\n{"ok": true}\n```')
    out = client.generate_json("sys", "user", purpose="test")
    assert out == {"ok": True}
    assert len(client.guard.manifest.llm_calls) == 1
    assert client.guard.spent_usd > 0  # cost was accumulated


def test_unknown_provider_rejected(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    client.model = client.model.model_copy(update={"provider": "nope"})
    with pytest.raises(ValueError):
        client._call_provider("s", "u")
