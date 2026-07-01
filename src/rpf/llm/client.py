"""Thin LLM abstraction layer (spec sections 4 + 10) [FAST].

- Two tiers: level A (cheap volume) and level B (synthesis), provider-agnostic.
- Token counting happens BEFORE every call (chars/token heuristic + safety
  factor; UNCERTAIN by nature — hence the safety factor and context margin).
- Hard budget guard: a call that would push accumulated cost past the cap is
  blocked BEFORE being sent. Cost state lives in the run manifest.
- Kill switch: env RPF_KILL_SWITCH=1 blocks all external calls (dry runs).
- Context guarantee: input tokens <= context_limit * context_margin.

Provider SDKs are imported lazily; only the configured provider is needed.
Note (flagged per spec rule 2): batch-API submission (-50% cost) is NOT
implemented in V1 — calls are synchronous. The abstraction isolates this so
batch mode can be added in client code only. Budget figures therefore err on
the expensive side.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog

from rpf.config import LLMConfig, LLMModelConfig
from rpf.manifest import LLMCallRecord, RunManifest

log = structlog.get_logger()

KILL_SWITCH_ENV = "RPF_KILL_SWITCH"


class BudgetExceededError(RuntimeError):
    """Raised BEFORE a call that would exceed the hard budget cap."""


class KillSwitchActive(RuntimeError):
    """Raised when RPF_KILL_SWITCH blocks an external call."""


class ContextLimitExceeded(RuntimeError):
    """Raised when a prompt would exceed context_limit * context_margin."""


def kill_switch_on() -> bool:
    return os.environ.get(KILL_SWITCH_ENV, "").strip() in {"1", "true", "yes", "on"}


# HTTP status codes worth retrying (rate limit / transient server / timeouts).
_TRANSIENT_CODES = {408, 409, 425, 429, 500, 502, 503, 504}
# Exception class-name fragments for network/transient errors that carry no code.
_TRANSIENT_NAMES = ("timeout", "connection", "connect", "unavailable", "overloaded", "server")


def is_transient_error(exc: BaseException) -> bool:
    """Classify a provider exception as worth retrying (provider-agnostic).

    Prefers the HTTP status code (google ClientError/ServerError, openai/anthropic
    APIStatusError all expose one) so 4xx like 400/401/403 are NOT retried; falls
    back to the class name for codeless network errors (httpx ConnectError, etc.).
    """
    code = getattr(exc, "code", None)
    if not isinstance(code, int):
        code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code in _TRANSIENT_CODES
    name = type(exc).__name__.lower()
    return any(frag in name for frag in _TRANSIENT_NAMES)


def estimate_tokens(text: str, chars_per_token: float, safety_factor: float = 1.0) -> int:
    """Pre-call token estimate. Heuristic (~4 chars/token for English);
    the safety factor compensates for underestimation."""
    return math.ceil(len(text) / chars_per_token * safety_factor)


def estimate_cost_usd(model: LLMModelConfig, input_tokens: int, max_output_tokens: int) -> float:
    """Worst-case cost estimate: assumes the full output budget is used."""
    return (
        input_tokens * model.price_in_per_m + max_output_tokens * model.price_out_per_m
    ) / 1_000_000


class BudgetGuard:
    """Hard budget cap, checked BEFORE every call (spec section 10)."""

    def __init__(self, cap_usd: float, manifest: RunManifest, manifest_path: Path | None):
        self.cap_usd = cap_usd
        self.manifest = manifest
        self.manifest_path = manifest_path

    @property
    def spent_usd(self) -> float:
        return self.manifest.llm_cost_usd

    def check(self, est_cost_usd: float) -> None:
        if self.spent_usd + est_cost_usd > self.cap_usd:
            raise BudgetExceededError(
                f"Blocked LLM call: spent ${self.spent_usd:.4f} + estimated "
                f"${est_cost_usd:.4f} would exceed the hard cap ${self.cap_usd:.2f}. "
                "Raise llm.budget_cap_usd in config to continue."
            )

    def record(self, rec: LLMCallRecord) -> None:
        self.manifest.record_llm_call(rec)
        if self.manifest_path is not None:
            self.manifest.save(self.manifest_path)


class EmptyResponseError(RuntimeError):
    """Model returned no usable text (often MAX_TOKENS eaten by thinking)."""


def _gemini_text(resp: Any) -> str:
    """Safely extract text from a google-genai response.

    `resp.text` raises or returns None when a candidate has no text parts —
    which happens with Gemini 2.5 thinking models if max_output_tokens is so
    low that reasoning consumes the whole budget (finish_reason=MAX_TOKENS).
    We read parts directly and raise a clear, actionable error instead of
    silently returning "" (which would look like invalid JSON and burn retries).
    """
    candidates = getattr(resp, "candidates", None) or []
    for cand in candidates:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        text = "".join(
            p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)
        )
        if text.strip():
            return text
    finish = getattr(candidates[0], "finish_reason", "unknown") if candidates else "no_candidates"
    raise EmptyResponseError(
        f"Gemini returned no text (finish_reason={finish}). If MAX_TOKENS, raise "
        "llm.level_b.max_output_tokens — thinking models need headroom above the "
        "JSON output size."
    )


def extract_json(text: str) -> dict[str, Any]:
    """Parse a JSON object from a model response (tolerates code fences)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


class LLMClient:
    def __init__(
        self,
        llm_cfg: LLMConfig,
        model_cfg: LLMModelConfig,
        level: str,
        manifest: RunManifest,
        manifest_path: Path | None,
    ):
        self.cfg = llm_cfg
        self.model = model_cfg
        self.level = level
        self.guard = BudgetGuard(llm_cfg.budget_cap_usd, manifest, manifest_path)

    # --- pre-call guarantees ---
    def preflight(self, system: str, user: str) -> tuple[int, float]:
        """Token + cost check before any network traffic. Returns (tokens, cost)."""
        input_tokens = estimate_tokens(
            system + user, self.cfg.chars_per_token, self.cfg.token_safety_factor
        )
        limit = int(self.model.context_limit * self.cfg.context_margin)
        if input_tokens > limit:
            raise ContextLimitExceeded(
                f"Prompt of ~{input_tokens} tokens exceeds context_limit "
                f"{self.model.context_limit} x margin {self.cfg.context_margin} = {limit}. "
                "Reduce quotes per cluster or batch fewer clusters per call."
            )
        est_cost = estimate_cost_usd(self.model, input_tokens, self.model.max_output_tokens)
        self.guard.check(est_cost)
        if kill_switch_on():
            raise KillSwitchActive(
                f"{KILL_SWITCH_ENV} is set; external LLM calls are disabled (dry run)."
            )
        return input_tokens, est_cost

    def generate_json(self, system: str, user: str, purpose: str) -> dict[str, Any]:
        """One guarded call returning a parsed JSON object.

        Budget/token/kill-switch are checked once (preflight); the network call
        itself is retried with exponential backoff on transient errors (429/5xx/
        network) so a rate-limit blip mid-run doesn't kill the whole synthesis.
        """
        input_tokens, est_cost = self.preflight(system, user)
        raw = self._call_with_retries(system, user, purpose)
        self.guard.record(
            LLMCallRecord(
                at=datetime.now(timezone.utc).isoformat(),
                level=self.level,
                model=self.model.model,
                est_input_tokens=input_tokens,
                max_output_tokens=self.model.max_output_tokens,
                est_cost_usd=est_cost,
                purpose=purpose,
            )
        )
        return extract_json(raw)

    def _call_with_retries(self, system: str, user: str, purpose: str) -> str:
        """Call the provider, retrying transient failures with backoff."""
        for attempt in range(self.cfg.api_max_retries + 1):
            try:
                return self._call_provider(system, user)
            except Exception as exc:  # noqa: BLE001 - classify then re-raise
                last_attempt = attempt >= self.cfg.api_max_retries
                if last_attempt or not is_transient_error(exc):
                    raise
                wait = self.cfg.api_backoff_seconds * (2**attempt) + random.uniform(0, 1)
                log.warning(
                    "llm_transient_retry", purpose=purpose, attempt=attempt + 1,
                    max_attempts=self.cfg.api_max_retries, wait_s=round(wait, 1),
                    error=type(exc).__name__,
                )
                time.sleep(wait)
        raise RuntimeError("unreachable")  # pragma: no cover

    # --- providers (lazy imports) ---
    def _call_provider(self, system: str, user: str) -> str:
        provider = self.model.provider.lower()
        if provider == "gemini":
            return self._call_gemini(system, user)
        if provider == "openai":
            return self._call_openai(system, user)
        if provider == "anthropic":
            return self._call_anthropic(system, user)
        raise ValueError(f"Unknown LLM provider: {self.model.provider}")

    def _call_gemini(self, system: str, user: str) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client()  # reads GEMINI_API_KEY / GOOGLE_API_KEY
        resp = client.models.generate_content(
            model=self.model.model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=self.cfg.temperature,
                max_output_tokens=self.model.max_output_tokens,
                response_mime_type="application/json",
            ),
        )
        return _gemini_text(resp)

    def _call_openai(self, system: str, user: str) -> str:
        from openai import OpenAI

        client = OpenAI()  # reads OPENAI_API_KEY
        resp = client.chat.completions.create(
            model=self.model.model,
            temperature=self.cfg.temperature,
            max_tokens=self.model.max_output_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        return resp.choices[0].message.content or ""

    def _call_anthropic(self, system: str, user: str) -> str:
        import anthropic

        client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        resp = client.messages.create(
            model=self.model.model,
            max_tokens=self.model.max_output_tokens,
            temperature=self.cfg.temperature,
            # Cache the reused system prompt (spec section 10: prompt cache).
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
