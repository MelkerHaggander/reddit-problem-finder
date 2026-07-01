"""Budget guard acceptance (spec sections 10 + 15.3-15.4). MUST stay green.

- A call that would exceed the hard cap is blocked BEFORE being sent.
- Token counting happens pre-call; context margin is enforced.
- The kill switch blocks all external calls.
"""

from __future__ import annotations

import pytest

from rpf.config import LLMConfig, LLMModelConfig
from rpf.llm.client import (
    BudgetExceededError,
    ContextLimitExceeded,
    KillSwitchActive,
    LLMClient,
    estimate_cost_usd,
    estimate_tokens,
    extract_json,
)
from rpf.manifest import LLMCallRecord, RunManifest


def _client(tmp_path, cap=5.0, context_limit=1000) -> LLMClient:
    llm_cfg = LLMConfig(budget_cap_usd=cap)
    model = LLMModelConfig(
        provider="gemini", model="test-model",
        price_in_per_m=1000.0, price_out_per_m=1000.0,  # absurd prices for cheap testing
        context_limit=context_limit, max_output_tokens=100,
    )
    manifest = RunManifest.create({}, 42, "test")
    return LLMClient(llm_cfg, model, "B", manifest, tmp_path / "manifest.json")


def test_estimate_tokens_sane():
    assert estimate_tokens("a" * 400, chars_per_token=4.0) == 100
    # Safety factor inflates the estimate; ceil rounds toward the safe side.
    assert estimate_tokens("a" * 400, chars_per_token=4.0, safety_factor=1.1) >= 110


def test_call_blocked_before_exceeding_cap(tmp_path, monkeypatch):
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    client = _client(tmp_path, cap=0.001)
    # ~275 tokens in + 100 max out at $1000/M each => ~$0.375 > $0.001 cap.
    with pytest.raises(BudgetExceededError):
        client.preflight("system", "x" * 1000)
    # Nothing was recorded: the call never happened.
    assert client.guard.manifest.llm_calls == []
    assert client.guard.spent_usd == 0.0


def test_accumulated_cost_counts_toward_cap(tmp_path, monkeypatch):
    monkeypatch.delenv("RPF_KILL_SWITCH", raising=False)
    client = _client(tmp_path, cap=0.5)
    # Simulate prior spending just under the cap.
    client.guard.record(
        LLMCallRecord(at="t", level="B", model="m", est_input_tokens=1,
                      max_output_tokens=1, est_cost_usd=0.49, purpose="prior")
    )
    with pytest.raises(BudgetExceededError):
        client.preflight("system", "x" * 1000)


def test_context_margin_enforced(tmp_path):
    client = _client(tmp_path, cap=1e9, context_limit=100)
    # 100-token limit * 0.6 margin = 60; this prompt is ~275 tokens.
    with pytest.raises(ContextLimitExceeded):
        client.preflight("system", "x" * 1000)


def test_kill_switch_blocks_external_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("RPF_KILL_SWITCH", "1")
    client = _client(tmp_path, cap=1e9, context_limit=1_000_000)
    with pytest.raises(KillSwitchActive):
        client.preflight("system", "hello")


def test_worst_case_cost_estimate():
    model = LLMModelConfig(provider="gemini", model="m", price_in_per_m=1.25,
                           price_out_per_m=10.0, context_limit=1, max_output_tokens=1)
    # 240k in + 2048 out on level-B prices (spec 7.6 worked example scale).
    cost = estimate_cost_usd(model, 240_000, 2048)
    assert cost == pytest.approx(0.3 + 0.02048)


def test_extract_json_tolerates_fences():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('noise {"a": {"b": 2}} trailing') == {"a": {"b": 2}}
