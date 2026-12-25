"""Provider adapters: one for OpenAI-compatible APIs and one for Claude through Anthropic's SDK.

An adapter makes exactly one attempt. Retries, budget, rate limits and validation live in the gateway,
so they work the same for every provider.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal, Protocol

import httpx

from rpf.llm.registry import Model, Provider

ErrorKind = Literal[
    "auth", "credit", "permission", "model", "request", "too_large", "rate_limit", "timeout", "network", "server"
]


@dataclass(frozen=True)
class LLMRequest:
    task: str
    system: str
    user: str
    schema: dict[str, Any]
    max_tokens: int
    effort: Literal["low", "medium", "high"] = "low"
    timeout: float = 180.0  # seconds
    # Structured copy of the input. Only the simulated provider reads it; real providers never see it.
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMReply:
    text: str
    finish: Literal["stop", "length", "refusal", "invalid"]
    tokens_in: int = 0
    tokens_out: int = 0
    cached: int = 0
    written: int = 0
    reasoning: int = 0
    cost: float | None = None
    estimated: bool = False


class ProviderError(Exception):
    def __init__(self, kind: ErrorKind, message: str = "", retry_after: float | None = None, status: int | None = None):
        super().__init__(message or kind)
        self.kind = kind
        self.retry_after = retry_after
        self.status = status


class Adapter(Protocol):
    def complete(self, model_id: str, model: Model, request: LLMRequest) -> LLMReply: ...

    def check_key(self) -> bool:
        """Ask the provider if the key is valid, without a paid call. False when there is no free way to ask."""

    def close(self) -> None: ...


def rough_tokens(text: str) -> int:
    """Cautious estimate: about 3.3 characters per token, which overestimates for English and fits Swedish."""
    return int(len(text) / 3.3) + 1


_WAIT = re.compile(
    r"(?:try again|retry) in (?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?)(m?s)\b)?"
    r"|\"retryDelay\":\s*\"(\d+(?:\.\d+)?)s",
    re.I,
)


def wait_in_text(text: str) -> float | None:
    """Seconds to wait, from an answer that only says so in words. Groq: "Please try again in 6m50.832s"."""
    for hours, minutes, amount, unit, delay in _WAIT.findall(text):
        if delay:
            return float(delay)
        if hours or minutes or amount:
            seconds = float(amount or 0) / (1000 if unit.lower() == "ms" else 1)
            return int(hours or 0) * 3600 + int(minutes or 0) * 60 + seconds
    return None


def retry_after_seconds(headers: Any) -> float | None:
    raw_ms = headers.get("retry-after-ms")
    raw = headers.get("retry-after")
    try:
        if raw_ms:
            return max(float(raw_ms) / 1000, 0.0)
        if raw:
            return max(float(raw), 0.0)
    except ValueError:
        pass
    if raw:
        try:
            return max((parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds(), 0.0)
        except (TypeError, ValueError):
            return None
    return None


_TOO_LARGE = re.compile(r"context.{0,20}(length|window)|too (long|large)|maximum.{0,20}tokens|reduce the length", re.I)
# No credit left, or a limit for the month. The word "billing" alone says nothing: Groq and Google also write it when
# a limit per minute is reached.
_CREDIT = re.compile(
    r"insufficient_quota|insufficient (credits|funds)|credit.balance|(spend|usage)_limit|api usage limits|billing_error"
    r"|payment required",
    re.I,
)
# Gemini answers 400 and OVHcloud 403 to a key they do not know. The others answer 401.
_BAD_KEY = re.compile(
    r"authentication failed|(in)?valid api.?key|incorrect api.?key|api.?key (not valid|expired)", re.I
)
_BROKEN_SCHEMA = re.compile(r"json_validate_failed|does not match the expected schema|failed to generate json", re.I)


def classify_status(status: int, message: str) -> ErrorKind:
    if status == 401 or (status in (400, 403) and _BAD_KEY.search(message)):
        return "auth"
    if status == 402 or (status in (400, 403, 429) and _CREDIT.search(message)):
        return "credit"
    if status == 403:
        return "permission"
    if status == 404:
        return "model"
    if status == 408:
        return "timeout"
    if status == 413 or (status in (400, 422) and _TOO_LARGE.search(message)):
        return "too_large"
    if status == 429:
        return "rate_limit"
    if status in (409, 425) or status >= 500:
        return "server"
    return "request"


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(body, list) and body:  # Gemini puts the error in a list
        body = body[0]
    error = body.get("error", body) if isinstance(body, dict) else body
    if isinstance(error, dict):
        return " ".join(str(error[k]) for k in ("code", "type", "message") if error.get(k))[:500]
    return str(error)[:500]


class OpenAIAdapter:
    """Chat Completions, the format OpenAI, Groq, OVHcloud, Gemini and OpenRouter share."""

    def __init__(self, provider: Provider, key: str, transport: httpx.BaseTransport | None = None):
        self.provider = provider
        self._key = key
        self._client = httpx.Client(
            base_url=provider.base_url,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "reddit-problem-finder"},
            transport=transport,
        )
        # What each model turned out not to support, learned from its first 400 answer.
        self._structure: dict[str, str] = {}
        self._no_effort: set[str] = set()
        self._token_param: dict[str, str] = {}

    def close(self) -> None:
        self._client.close()

    def check_key(self) -> bool:
        if not self.provider.check_path:
            return False
        try:
            response = self._client.get(self.provider.check_path, timeout=20.0)
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout", type(exc).__name__) from None
        except httpx.TransportError as exc:
            raise ProviderError("network", type(exc).__name__) from None
        if response.status_code != 200:
            message = _error_text(response).replace(self._key, "***")
            raise ProviderError(classify_status(response.status_code, message), message, status=response.status_code)
        return True

    def _body(self, model_id: str, model: Model, request: LLMRequest) -> dict[str, Any]:
        structure = self._structure.get(model_id, "json_schema")
        system = request.system
        body: dict[str, Any] = {"model": model_id}
        if structure == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": request.task, "strict": True, "schema": request.schema},
            }
        else:
            system += "\n\nAnswer with one JSON object and nothing else. It must follow this JSON Schema:\n"
            system += json.dumps(request.schema, ensure_ascii=False)
            if structure == "json_object":
                body["response_format"] = {"type": "json_object"}
        body["messages"] = [{"role": "system", "content": system}, {"role": "user", "content": request.user}]
        body[self._token_param.get(model_id, self.provider.token_param)] = request.max_tokens
        if model.effort and model_id not in self._no_effort:
            body["reasoning_effort"] = request.effort
        if self.provider.openrouter_routing:
            body["provider"] = {
                "data_collection": "deny",
                "require_parameters": True,
                "max_price": {"prompt": model.price_in, "completion": model.price_out},
            }
        return body

    def _adapt(self, model_id: str, message: str) -> bool:
        """Drop one unsupported parameter after a 400. Returns False when there is nothing left to drop."""
        text = message.lower()
        if "max_completion_tokens" in text or "max_tokens" in text:
            current = self._token_param.get(model_id, self.provider.token_param)
            other = "max_tokens" if current == "max_completion_tokens" else "max_completion_tokens"
            if model_id not in self._token_param:
                self._token_param[model_id] = other
                return True
        if "reasoning" in text and model_id not in self._no_effort:
            self._no_effort.add(model_id)
            return True
        if any(word in text for word in ("response_format", "json_schema", "structured", "json mode", "schema")):
            step = {"json_schema": "json_object", "json_object": "none"}.get(
                self._structure.get(model_id, "json_schema")
            )
            if step:
                self._structure[model_id] = step
                return True
        return False

    def complete(self, model_id: str, model: Model, request: LLMRequest) -> LLMReply:
        while True:
            try:
                response = self._client.post(
                    "/chat/completions",
                    json=self._body(model_id, model, request),
                    timeout=httpx.Timeout(request.timeout, connect=15.0),
                )
            except httpx.TimeoutException as exc:
                raise ProviderError("timeout", type(exc).__name__) from None
            except httpx.TransportError as exc:
                raise ProviderError("network", type(exc).__name__) from None
            if response.status_code == 200:
                return self._reply(response, request)
            message = _error_text(response).replace(self._key, "***")
            kind = classify_status(response.status_code, message)
            if kind == "request" and _BROKEN_SCHEMA.search(message):
                # Groq answers 400 when the model's own answer broke the schema. The call may have been billed.
                return LLMReply("", "invalid", tokens_in=rough_tokens(request.system + request.user), estimated=True)
            if kind == "request" and self._adapt(model_id, message):
                continue
            wait = retry_after_seconds(response.headers)
            if wait is None and kind in ("rate_limit", "server"):
                wait = wait_in_text(response.text[:5000])
            raise ProviderError(kind, message, wait, response.status_code)

    def _reply(self, response: httpx.Response, request: LLMRequest) -> LLMReply:
        try:
            body = response.json()
        except ValueError:
            raise ProviderError("server", "The answer was not JSON", status=200) from None
        choices = body.get("choices") if isinstance(body, dict) else None
        if not choices:
            message = _error_text(response).replace(self._key, "***")
            error = body.get("error") if isinstance(body, dict) else None
            code = error.get("code") if isinstance(error, dict) else None
            kind = classify_status(code, message) if isinstance(code, int) else "server"
            raise ProviderError(kind, message, status=200)
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
        finish: Literal["stop", "length", "refusal", "invalid"] = "stop"
        if choice.get("finish_reason") == "length":
            finish = "length"
        elif message.get("refusal") or choice.get("finish_reason") == "content_filter":
            finish = "refusal"
        usage = body.get("usage") or {}
        details_in = usage.get("prompt_tokens_details") or {}
        details_out = usage.get("completion_tokens_details") or {}
        known = usage.get("prompt_tokens") is not None and usage.get("completion_tokens") is not None
        return LLMReply(
            text=content,
            finish=finish,
            tokens_in=usage["prompt_tokens"] if known else rough_tokens(request.system + request.user),
            tokens_out=usage["completion_tokens"] if known else rough_tokens(content),
            cached=details_in.get("cached_tokens") or 0,
            reasoning=details_out.get("reasoning_tokens") or 0,
            cost=usage.get("cost") if self.provider.openrouter_routing else None,
            estimated=not known,
        )


class AnthropicAdapter:
    """Claude through the official SDK. Without a saved key the SDK finds an `ant auth login` sign-in itself."""

    def __init__(self, key: str | None, base_url: str | None = None):
        import anthropic
        import httpx2  # the HTTP client the SDK is built on

        self._sdk = anthropic
        self._dropped = httpx2.TransportError
        self._key = key
        options: dict[str, Any] = {"max_retries": 0}
        if key:
            options["api_key"] = key
        if base_url:
            options["base_url"] = base_url
        self._client = anthropic.Anthropic(**options)

    def close(self) -> None:
        self._client.close()

    def check_key(self) -> bool:
        with self._errors():
            self._client.models.list(limit=1)
        return True

    @contextmanager
    def _errors(self) -> Iterator[None]:
        """Translate the SDK's errors to the kinds that the gateway knows."""
        sdk = self._sdk
        try:
            yield
        except sdk.APITimeoutError:
            raise ProviderError("timeout", "Request timed out") from None
        except sdk.APIConnectionError as exc:
            raise ProviderError("network", type(exc.__cause__ or exc).__name__) from None
        except sdk.APIStatusError as exc:
            text = str(exc.message)[:500]
            if self._key:
                text = text.replace(self._key, "***")
            kind = classify_status(exc.status_code, text)
            raise ProviderError(kind, text, retry_after_seconds(exc.response.headers), exc.status_code) from None
        except sdk.AnthropicError as exc:
            # Raised before any request is sent, for example when no sign-in can be found.
            raise ProviderError("auth", type(exc).__name__) from None
        except self._dropped as exc:
            # The connection broke in the middle of the stream.
            raise ProviderError("network", type(exc).__name__) from None

    def complete(self, model_id: str, model: Model, request: LLMRequest) -> LLMReply:
        params: dict[str, Any] = {
            "model": model_id,
            "max_tokens": request.max_tokens,
            "system": [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": request.user}],
            "output_config": {
                "effort": request.effort,
                "format": {"type": "json_schema", "schema": request.schema},
            },
            "timeout": request.timeout,
        }
        with self._errors():
            # Streaming avoids idle timeouts. The SDK still hands over one complete message.
            if model.refusal_fallback:
                stream = self._client.beta.messages.stream(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                stream = self._client.messages.stream(**params)
            with stream as events:
                message = events.get_final_message()

        finish: Literal["stop", "length", "refusal", "invalid"] = "stop"
        if message.stop_reason in ("max_tokens", "model_context_window_exceeded"):
            finish = "length"
        elif message.stop_reason == "refusal":
            finish = "refusal"
        elif message.stop_reason != "end_turn":
            finish = "invalid"
        usage = message.usage
        cached = usage.cache_read_input_tokens or 0
        written = usage.cache_creation_input_tokens or 0
        details = getattr(usage, "output_tokens_details", None)
        reply = LLMReply(
            text=next((b.text for b in reversed(message.content) if b.type == "text"), ""),
            finish=finish,
            tokens_in=usage.input_tokens + cached + written,
            tokens_out=usage.output_tokens,
            cached=cached,
            written=written,
            reasoning=getattr(details, "thinking_tokens", None) or 0,
        )
        if message.model and message.model != model_id:
            # A declined request was answered by Anthropic's fallback model, which can cost up to 25 % more.
            reply.cost = 1.25 * model.cost(reply.tokens_in, reply.tokens_out, cached, written)
            reply.estimated = True
        return reply
