"""The only way out to a language model.

Every call passes the same guards: kill switch, cache, context size, rate limit, budget, retries and
validation of the answer. The budget is reserved at its worst case before a call and settled to the
real usage afterwards, so the user's limit holds also when calls run in parallel.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from rpf.db import Db
from rpf.llm.providers import Adapter, LLMReply, LLMRequest, ProviderError, rough_tokens
from rpf.llm.registry import Limits, Model, Provider, Role

KILL_SWITCH_ENV = "RPF_KILL_SWITCH"
MAX_ATTEMPTS = 5
MAX_WAIT_SECONDS = 120.0
# Tokens per second that even a slow provider writes. Decides how long to wait for an answer.
SLOWEST = 30
T = TypeVar("T", bound=BaseModel)


class Cancelled(Exception):
    """The user stopped the analysis."""


class Paused(Exception):
    """The analysis cannot go on right now, but nothing is lost and it can be resumed."""

    def __init__(self, reason: str, **details: Any):
        super().__init__(reason)
        self.reason = reason
        self.details = details


class BadOutput(Exception):
    """The model answered but the answer cannot be used: length, refusal, invalid or too_large."""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(f"{kind}: {message}" if message else kind)
        self.kind = kind


@dataclass(frozen=True)
class ModelRef:
    provider_id: str
    model_id: str
    provider: Provider
    model: Model

    @property
    def most_tokens(self) -> int:
        """Question and answer together. Providers refuse a single request above their limit per minute."""
        per_minute = self.provider.limits.tpm
        return min(self.model.context, int(per_minute * 0.95)) if per_minute else self.model.context


class Budget:
    def __init__(self, limit: float, spent: float = 0.0):
        self.limit = limit
        self.spent = spent
        self._held = 0.0
        self._changed = threading.Condition()

    def reserve(self, amount: float) -> None:
        with self._changed:
            while self.spent + self._held + amount > self.limit + 1e-12:
                if self._held <= 1e-12:
                    raise Paused("budget", spent=round(self.spent, 4), limit=self.limit, needed=round(amount, 4))
                # Calls in flight are held at their worst case. Wait for their real cost.
                self._changed.wait(timeout=1.0)
            self._held += amount

    def settle(self, held: float, actual: float) -> None:
        with self._changed:
            self._held = max(self._held - held, 0.0)
            self.spent += actual
            self._changed.notify_all()


class RateLimiter:
    """Sliding one-minute window for requests and tokens."""

    def __init__(self, limits: Limits, clock: Callable[[], float] = time.monotonic):
        self.limits = limits
        self._clock = clock
        self._sent: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    def wait_time(self, tokens: int) -> float:
        """Reserve a slot and return 0, or return how many seconds to wait before asking again."""
        with self._lock:
            now = self._clock()
            while self._sent and now - self._sent[0][0] >= 60:
                self._sent.popleft()
            wait = 0.0
            if self.limits.rpm and len(self._sent) >= self.limits.rpm:
                wait = 60 - (now - self._sent[0][0])
            if self.limits.tpm and self._sent and sum(t for _, t in self._sent) + tokens > self.limits.tpm:
                wait = max(wait, 60 - (now - self._sent[0][0]))
            if wait <= 0:
                self._sent.append((now, tokens))
                return 0.0
            return max(wait, 0.05)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema in the subset that strict structured outputs accept: no $ref, all fields required."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})
    keep = {"type", "properties", "items", "enum", "anyOf", "description", "const"}

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk({**defs[node["$ref"].rsplit("/", 1)[1]], **{k: v for k, v in node.items() if k != "$ref"}})
            out: dict[str, Any] = {}
            for key, value in node.items():
                if key == "properties":
                    out[key] = {name: walk(child) for name, child in value.items()}
                elif key in keep:
                    out[key] = walk(value) if key in ("items", "anyOf") else value
            if "const" in out:
                out["enum"] = [out.pop("const")]
            if out.get("type") == "object":
                out["additionalProperties"] = False
                out["required"] = list(out.get("properties", {}))
            return out
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    return walk(raw)


def parse_json(text: str) -> Any:
    """Read the JSON object in an answer, also when it is wrapped in a code fence or a sentence."""
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        return json.loads(fence.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    return json.loads(text[start : end + 1])


class Gateway:
    def __init__(
        self,
        app: Db,
        run_id: str,
        models: dict[Role, ModelRef],
        adapter_for: Callable[[str], Adapter],
        budget_usd: float,
        cancel: threading.Event | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        self.app = app
        self.run_id = run_id
        self.models = models
        self.cancel = cancel or threading.Event()
        self._adapter_for = adapter_for
        self._adapters: dict[str, Adapter] = {}
        self._limiters: dict[tuple[str, str], RateLimiter] = {}
        # Held by the one call that a provider has told to wait. The others wait for it, since calls that try side by
        # side take each other's place until some of them give up.
        self._queues: dict[tuple[str, str], threading.Lock] = {}
        self._paused: Paused | None = None
        self._lock = threading.Lock()
        self._sleep_impl = sleep
        spent = app.value("SELECT SUM(cost) FROM llm_usage WHERE run_id=?", (run_id,), 0.0)
        self.budget = Budget(budget_usd, spent)

    def close(self) -> None:
        for adapter in self._adapters.values():
            adapter.close()

    def _adapter(self, provider_id: str) -> Adapter:
        with self._lock:
            if provider_id not in self._adapters:
                self._adapters[provider_id] = self._adapter_for(provider_id)
            return self._adapters[provider_id]

    def _limiter(self, ref: ModelRef) -> RateLimiter:
        with self._lock:
            return self._limiters.setdefault((ref.provider_id, ref.model_id), RateLimiter(ref.provider.limits))

    def _queue(self, ref: ModelRef) -> threading.Lock:
        with self._lock:
            return self._queues.setdefault((ref.provider_id, ref.model_id), threading.Lock())

    def _stop_if_cancelled(self) -> None:
        if self.cancel.is_set():
            raise Cancelled

    def _stop_if_paused(self) -> None:
        """When one call has paused the analysis there is no point in sending those that wait."""
        self._stop_if_cancelled()
        if self._paused:
            raise Paused(self._paused.reason, **self._paused.details)

    def _sleep(self, seconds: float) -> None:
        if self._sleep_impl:
            self._sleep_impl(seconds)
        else:
            self.cancel.wait(seconds)
        self._stop_if_cancelled()

    def _daily_limit(self, ref: ModelRef, tokens: int) -> None:
        limits = ref.provider.limits
        if not (limits.rpd or limits.tpd):
            return
        day_ago = time.time() - 86400
        row = self.app.one(
            "SELECT COUNT(*), COALESCE(SUM(input+output),0), MIN(at) FROM llm_usage "
            "WHERE provider=? AND model=? AND at>? AND from_cache=0",
            (ref.provider_id, ref.model_id, day_ago),
        )
        count, used, oldest = row
        if (limits.rpd and count >= limits.rpd) or (limits.tpd and used + tokens > limits.tpd and count):
            raise Paused("daily_limit", model=ref.model.name, until=oldest + 86400)

    def _wait_for_slot(self, ref: ModelRef, tokens: int) -> None:
        self._daily_limit(ref, tokens)
        limiter = self._limiter(ref)
        while wait := limiter.wait_time(tokens):
            self._sleep(min(wait, 5.0))

    def _log(
        self, ref: ModelRef, task: str, reply: LLMReply, cost: float, items: int, seconds: float, from_cache: bool
    ) -> None:
        self.app.execute(
            "INSERT INTO llm_usage(at,run_id,step,provider,model,input,output,cached_input,reasoning,cost,items,"
            "seconds,from_cache,estimated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                time.time(), self.run_id, task, ref.provider_id, ref.model_id, reply.tokens_in, reply.tokens_out,
                reply.cached, reply.reasoning, cost, items, round(seconds, 3), int(from_cache), int(reply.estimated),
            ),
        )  # fmt: skip

    def call(
        self,
        role: Role,
        task: str,
        system: str,
        user: str,
        out: type[T],
        *,
        max_tokens: int,
        effort: str | None = None,
        items: int = 0,
        context: dict[str, Any] | None = None,
        check: Callable[[T], str | None] | None = None,
    ) -> T:
        """One validated answer. Raises Paused, Cancelled or BadOutput."""
        self._stop_if_cancelled()
        if os.environ.get(KILL_SWITCH_ENV, "").strip().lower() in {"1", "true", "yes", "on"}:
            raise Paused("kill_switch")
        ref = self.models[role]
        effort = effort or ("low" if role == "bulk" else "medium")
        schema = strict_schema(out)
        max_tokens = min(max_tokens, ref.model.max_out)
        key = hashlib.sha256(
            json.dumps([ref.provider_id, ref.model_id, effort, system, user, schema], sort_keys=True).encode()
        ).hexdigest()

        cached = self.app.one("SELECT text, usage FROM llm_cache WHERE key=?", (key,))
        if cached:
            try:
                answer = self._validate(cached["text"], out, check)
            except ValueError:
                self.app.execute("DELETE FROM llm_cache WHERE key=?", (key,))
            else:
                self._log(ref, task, LLMReply("", "stop", **json.loads(cached["usage"])), 0.0, items, 0.0, True)
                return answer

        estimate_in = rough_tokens(system + user + json.dumps(schema))
        if estimate_in + max_tokens > ref.model.context:
            raise BadOutput("too_large", f"{estimate_in} tokens")
        # A note after a rejected answer. It changes the question that is sent, never the one that is stored.
        note = ""
        enlarged = False
        while True:
            timeout = max(180.0, 60 + max_tokens / SLOWEST)
            request = LLMRequest(task, system, user + note, schema, max_tokens, effort, timeout, context or {})
            reply = self._send(ref, request, items, estimate_in)
            if reply.finish == "length":
                # Hidden reasoning counts as output, so a hard question can need more room than planned.
                larger = min(2 * max_tokens, ref.model.max_out, ref.most_tokens - estimate_in)
                if enlarged or larger <= max_tokens:
                    raise BadOutput("length")
                max_tokens, enlarged = larger, True
                continue
            if reply.finish == "refusal":
                raise BadOutput("refusal")
            try:
                if reply.finish == "invalid":
                    raise ValueError("the answer did not follow the schema")
                answer = self._validate(reply.text, out, check)
            except ValueError as exc:
                if note:
                    raise BadOutput("invalid", str(exc)[:300]) from None
                note = (
                    "\n\nYour previous answer was rejected: "
                    + re.sub(r"\s+", " ", str(exc))[:300]
                    + "\nAnswer again with one JSON object that follows the schema."
                )
                continue
            usage = {"tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out}
            self.app.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES(?,?,?,?,?)",
                (key, self.run_id, time.time(), reply.text, json.dumps(usage)),
            )
            return answer

    def _send(self, ref: ModelRef, request: LLMRequest, items: int, estimate_in: int) -> LLMReply:
        """One answer from the provider, with new attempts after temporary errors."""
        queue = self._queue(ref)
        first_in_line = False
        attempt = 0
        try:
            while True:
                if not first_in_line:
                    with queue:
                        self._stop_if_paused()
                try:
                    return self._attempt(ref, request, items, estimate_in)
                except ProviderError as exc:
                    attempt += 1
                    wait = self._wait_after(exc, attempt, ref)
                    if exc.kind == "rate_limit" and not first_in_line:
                        told = time.monotonic()
                        queue.acquire()
                        first_in_line = True
                        self._stop_if_paused()
                        wait = max(wait - (time.monotonic() - told), 0.0)
                self._sleep(wait)
        except Paused as exc:
            self._paused = self._paused or exc
            raise
        finally:
            if first_in_line:
                queue.release()

    def _attempt(self, ref: ModelRef, request: LLMRequest, items: int, estimate_in: int) -> LLMReply:
        """Send once. The highest possible cost is reserved first and replaced by the real cost after."""
        # Limits on tokens are checked against the whole room for the answer, whatever it turns out to use.
        self._wait_for_slot(ref, estimate_in + request.max_tokens)
        written = estimate_in if ref.provider.kind == "anthropic" else 0
        worst = ref.model.cost(estimate_in, request.max_tokens, written=written)
        self.budget.reserve(worst)
        started = time.monotonic()
        actual = 0.0
        try:
            reply = self._adapter(ref.provider_id).complete(ref.model_id, ref.model, request)
            actual = (
                reply.cost
                if reply.cost is not None
                else ref.model.cost(reply.tokens_in, reply.tokens_out, reply.cached, reply.written)
            )
            self._log(ref, request.task, reply, actual, items, time.monotonic() - started, False)
            return reply
        except ProviderError as exc:
            if exc.kind == "timeout":
                # The provider may bill a call that we stopped waiting for. Count its input.
                guess = LLMReply("", "stop", tokens_in=estimate_in, estimated=True)
                actual = ref.model.cost(estimate_in, 0)
                self._log(ref, request.task, guess, actual, 0, time.monotonic() - started, False)
            raise
        finally:
            self.budget.settle(worst, actual)

    def _wait_after(self, error: ProviderError, attempt: int, ref: ModelRef) -> float:
        """Seconds to wait before the next attempt. Raises when a new attempt would not help."""
        details = {"provider": ref.provider.name, "model": ref.model.name, "message": str(error)[:300]}
        if error.kind == "too_large":
            raise BadOutput("too_large", str(error)[:200])
        if error.kind in ("auth", "credit", "permission", "model", "request"):
            raise Paused(error.kind, **details)
        wait = error.retry_after
        if wait is not None and wait > MAX_WAIT_SECONDS:
            raise Paused("rate_limit", until=time.time() + wait, **details)
        if attempt >= MAX_ATTEMPTS:
            raise Paused(error.kind, **details)
        if wait is None:
            # Limits count per minute, so the waits must add up to more than that.
            wait = (5.0 if error.kind == "rate_limit" else 2.0) * 2.0 ** (attempt - 1) + random.uniform(0, 1)
        return wait

    @staticmethod
    def _validate(text: str, out: type[T], check: Callable[[T], str | None] | None) -> T:
        try:
            answer = out.model_validate(parse_json(text))
        except ValidationError as exc:
            first = exc.errors()[0]
            raise ValueError(f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None
        if check and (problem := check(answer)):
            raise ValueError(problem)
        return answer
