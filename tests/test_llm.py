"""The LLM layer against fake providers: errors, limits, budget, retries, validation, cache."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest
from pydantic import BaseModel

from rpf.llm.gateway import BadOutput, Budget, Cancelled, Gateway, ModelRef, Paused, RateLimiter, strict_schema
from rpf.llm.providers import AnthropicAdapter, LLMRequest, OpenAIAdapter, ProviderError
from rpf.llm.registry import Limits, Model, Provider


class Inner(BaseModel):
    kind: str | None


class Answer(BaseModel):
    value: int
    items: list[Inner]


GOOD = '{"value": 1, "items": [{"kind": null}]}'
MODEL = Model.model_validate({"name": "Test model", "in": 1.0, "out": 10.0, "context": 100_000, "max_out": 4000})


def provider(**extra) -> Provider:
    return Provider(name="Test", kind="openai", base_url="https://api.test.example/v1", models={"m": MODEL}, **extra)


def ok(text=GOOD, finish="stop", usage=(100, 20), **message):
    body = {"choices": [{"message": {"content": text, **message}, "finish_reason": finish}]}
    if usage:
        body["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1]}
    return httpx.Response(200, json=body)


def error(status, message="nope", headers=None, **more):
    return httpx.Response(status, json={"error": {"message": message, **more}}, headers=headers or {})


class Script:
    """Answers with the given responses in order and remembers what was asked."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(json.loads(request.content))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, Exception):
            raise step
        return step


def make(app_db, script, *, budget=1.0, run="r1", prov=None, cancel=None):
    prov = prov or provider()
    ref = ModelRef("test", "m", prov, MODEL)
    naps: list[float] = []
    gateway = Gateway(
        app_db,
        run,
        {"bulk": ref, "strong": ref},
        lambda _id: OpenAIAdapter(prov, "sk-secret-123", httpx.MockTransport(script)),
        budget,
        cancel,
        sleep=naps.append,
    )
    return gateway, naps


def ask(gateway, user="hello", **extra):
    return gateway.call("bulk", "extract", "system", user, Answer, max_tokens=1000, **extra)


def test_good_answer_is_parsed_and_logged(app_db):
    script = Script(ok())
    gateway, _ = make(app_db, script)
    assert ask(gateway).value == 1
    row = app_db.one("SELECT * FROM llm_usage")
    assert (row["input"], row["output"], row["estimated"]) == (100, 20, 0)
    assert row["cost"] == pytest.approx((100 * 1 + 20 * 10) / 1e6)
    assert gateway.budget.spent == pytest.approx(row["cost"])
    schema = script.bodies[0]["response_format"]["json_schema"]
    assert schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False


def test_schema_is_strict_and_flat():
    schema = strict_schema(Answer)
    assert "$defs" not in json.dumps(schema)
    inner = schema["properties"]["items"]["items"]
    assert inner["required"] == ["kind"]
    assert inner["additionalProperties"] is False
    assert {"type": "null"} in inner["properties"]["kind"]["anyOf"]


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (error(401, "bad key sk-secret-123"), "auth"),
        # What Gemini and OVHcloud answered to a made-up key on 2026-12-25.
        (httpx.Response(400, json=[{"error": {"code": 400, "message": "Please pass a valid API key"}}]), "auth"),
        (error(403, "Forbidden: authentication failed.  Please generate a new one at https://kepler.ai"), "auth"),
        (error(403), "permission"),
        (error(404), "model"),
        (error(402), "credit"),
        (error(429, "You exceeded your current quota", type="insufficient_quota"), "credit"),
        (error(429, "No credit left", code="credit_balance_exhausted"), "credit"),
        (error(429, "Stopped", code="project_spend_limit_exceeded"), "credit"),
        (error(400, "Your credit balance is too low. Please go to Plans & Billing"), "credit"),
        (
            error(400, "You have reached your specified API usage limits. You will regain access on 2027-02-01"),
            "credit",
        ),
        (
            error(429, "You have reached your API usage limits: your organization has", type="rate_limit_error"),
            "credit",
        ),
        (error(400, "something odd"), "request"),
    ],
)
def test_errors_that_a_retry_cannot_fix_pause_at_once(app_db, response, reason):
    script = Script(response)
    gateway, naps = make(app_db, script)
    with pytest.raises(Paused) as caught:
        ask(gateway)
    assert caught.value.reason == reason
    assert len(script.bodies) == 1
    assert not naps
    assert "sk-secret-123" not in json.dumps(caught.value.details)
    assert app_db.value("SELECT COUNT(*) FROM llm_usage") == 0


@pytest.mark.parametrize(
    "first",
    [error(429), error(500), error(503), httpx.ConnectError("down"), httpx.ReadTimeout("slow"), error(429, headers={"retry-after": "7"})],
)  # fmt: skip
def test_temporary_errors_are_retried(app_db, first):
    script = Script(first, ok())
    gateway, naps = make(app_db, script)
    assert ask(gateway).value == 1
    assert len(script.bodies) == 2
    assert len(naps) == 1
    if isinstance(first, httpx.Response) and "retry-after" in first.headers:
        assert naps == [pytest.approx(7, abs=0.1)]


def test_gives_up_after_five_attempts(app_db):
    script = Script(error(503))
    gateway, naps = make(app_db, script)
    with pytest.raises(Paused) as caught:
        ask(gateway)
    assert caught.value.reason == "server"
    assert len(script.bodies) == 5
    assert naps == sorted(naps)


# As the providers write them, with a word about billing that has nothing to do with the credit.
GROQ = (
    "Rate limit reached for model `openai/gpt-oss-120b` in organization `org_1` service tier `on_demand` on tokens "
    "per {what}. Please try again in {wait}. Need more tokens? Upgrade to Dev Tier today at "
    "https://console.groq.com/settings/billing"
)
GEMINI = [{"error": {
    "code": 429, "status": "RESOURCE_EXHAUSTED",
    "message": "You exceeded your current quota, please check your plan and billing details.",
    "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "24s"}],
}}]  # fmt: skip


@pytest.mark.parametrize(
    ("answer", "wait"),
    [
        (error(429, GROQ.format(what="minute (TPM): Limit 8000", wait="7.66s"), type="tokens"), 7.66),
        (error(429, GROQ.format(what="minute (TPM): Limit 8000", wait="1m2.5s"), type="tokens"), 62.5),
        (error(429, GROQ.format(what="minute (TPM): Limit 8000", wait="730ms"), type="tokens"), 0.73),
        (httpx.Response(429, json=GEMINI), 24),
    ],
)
def test_wait_that_is_only_told_in_words(app_db, answer, wait):
    gateway, naps = make(app_db, Script(answer, ok()))
    assert ask(gateway).value == 1
    assert naps == [pytest.approx(wait, abs=0.1)]


def test_daily_limit_told_in_words_pauses_until_then(app_db):
    gateway, naps = make(app_db, Script(error(429, GROQ.format(what="day (TPD): Limit 200000", wait="6m50.832s"))))
    with pytest.raises(Paused) as caught:
        ask(gateway)
    assert caught.value.reason == "rate_limit" and not naps
    assert caught.value.details["until"] == pytest.approx(time.time() + 410.8, abs=5)


def test_waits_for_a_limit_per_minute_last_longer_than_a_minute(app_db):
    gateway, naps = make(app_db, Script(error(429)))
    with pytest.raises(Paused, match="rate_limit"):
        ask(gateway)
    assert len(naps) == 4 and sum(naps) > 60


class SlowAccount:
    """An account that lets one call through every `every` seconds and says exactly how long to wait."""

    def __init__(self, every: float):
        self.every, self.free_at, self.lock = every, 0.0, threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            left = self.free_at - time.monotonic()
            if left > 0:
                return error(429, headers={"retry-after-ms": str(1000 * left)})
            self.free_at = time.monotonic() + self.every
        time.sleep(self.every / 2)
        return ok()


def test_calls_side_by_side_all_get_through_a_slow_account(app_db):
    gateway, _ = make(app_db, SlowAccount(0.02), budget=100)
    gateway._sleep_impl = None  # real waits, which are short here
    with ThreadPoolExecutor(4) as pool:
        assert all(a.value == 1 for a in pool.map(lambda i: ask(gateway, f"text {i}"), range(60)))


def test_calls_that_wait_give_up_together(app_db):
    script = Script(error(429))
    gateway, naps = make(app_db, script, budget=100)

    def one(i):
        with pytest.raises(Paused, match="rate_limit"):
            ask(gateway, f"text {i}")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, range(8)))
    # At most four are sent before the first is told to wait, and only that one goes on trying.
    assert len(script.bodies) <= 8 and len(naps) == 4


def test_unreasonable_wait_pauses_instead_of_sleeping(app_db):
    gateway, naps = make(app_db, Script(error(429, headers={"retry-after": "624234"})))
    with pytest.raises(Paused) as caught:
        ask(gateway)
    assert caught.value.reason == "rate_limit"
    assert caught.value.details["until"] > time.time() + 600_000
    assert not naps


def test_timeout_is_counted_as_possibly_billed(app_db):
    gateway, _ = make(app_db, Script(httpx.ReadTimeout("slow"), ok()))
    ask(gateway)
    rows = app_db.query("SELECT cost, estimated FROM llm_usage ORDER BY id")
    assert rows[0]["cost"] > 0
    assert rows[0]["estimated"] == 1


@pytest.mark.parametrize("bad", ["not json", '{"value": "x", "items": []}', '{"value": 1}', ""])
def test_invalid_answer_gets_one_more_chance(app_db, bad):
    script = Script(ok(bad), ok())
    gateway, _ = make(app_db, script)
    assert ask(gateway).value == 1
    assert "rejected" in script.bodies[1]["messages"][1]["content"]

    gateway, _ = make(app_db, Script(ok(bad)), run="r2")
    with pytest.raises(BadOutput) as caught:
        ask(gateway, "other")
    assert caught.value.kind == "invalid"


def test_own_check_can_reject_an_answer(app_db):
    gateway, _ = make(app_db, Script(ok()))
    with pytest.raises(BadOutput, match="wrong ids"):
        ask(gateway, check=lambda answer: "wrong ids")


def test_cut_off_and_refused_answers(app_db):
    for finish, message, kind in (("length", {}, "length"), ("stop", {"refusal": "no"}, "refusal")):
        gateway, _ = make(app_db, Script(ok('{"value": 1', finish, **message)))
        with pytest.raises(BadOutput) as caught:
            ask(gateway, kind)
        assert caught.value.kind == kind


def test_a_cut_off_answer_gets_more_room_once(app_db):
    cut = ok('{"value": 1', "length")
    script = Script(cut, ok())
    gateway, _ = make(app_db, script)
    assert ask(gateway).value == 1
    assert [b["max_tokens"] for b in script.bodies] == [1000, 2000]

    script = Script(cut)
    gateway, _ = make(app_db, script)
    with pytest.raises(BadOutput, match="length"):
        ask(gateway, "still too long")
    assert [b["max_tokens"] for b in script.bodies] == [1000, 2000]


@pytest.mark.parametrize(("limit", "calls"), [(1900, 2), (1000, 1)])
def test_more_room_stays_within_the_limit_per_minute(app_db, limit, calls):
    script = Script(ok("{", "length"))
    gateway, _ = make(app_db, script, prov=provider(limits=Limits(tpm=limit)))
    gateway._wait_for_slot = lambda *_: None
    with pytest.raises(BadOutput, match="length"):
        ask(gateway)
    asked = [b["max_tokens"] for b in script.bodies]
    assert len(asked) == calls and asked == sorted(set(asked))
    assert asked[-1] < limit or calls == 1


def test_an_answer_that_the_provider_found_broken_is_asked_for_again(app_db):
    broken = error(400, "Generated JSON does not match the expected schema.", code="json_validate_failed")
    script = Script(broken, ok())
    gateway, _ = make(app_db, script)
    assert ask(gateway).value == 1
    assert [b["response_format"]["type"] for b in script.bodies] == ["json_schema"] * 2
    assert app_db.value("SELECT cost FROM llm_usage ORDER BY id LIMIT 1") > 0


def test_a_long_answer_gets_more_time(app_db):
    asked = []
    gateway, _ = make(app_db, Script(ok()))
    gateway._adapter("test").complete, real = (
        lambda *a: asked.append(a[2]) or real(*a),
        gateway._adapter("test").complete,
    )
    ask(gateway)
    gateway.call("strong", "deep", "system", "long", Answer, max_tokens=4000)
    assert [round(r.timeout) for r in asked] == [180, 193]


def test_answer_in_a_code_fence_is_accepted(app_db):
    gateway, _ = make(app_db, Script(ok(f"Here you go:\n```json\n{GOOD}\n```")))
    assert ask(gateway).value == 1


def test_missing_usage_is_estimated(app_db):
    gateway, _ = make(app_db, Script(ok(usage=None)))
    ask(gateway)
    row = app_db.one("SELECT input, output, estimated FROM llm_usage")
    assert row["estimated"] == 1
    assert row["input"] > 0
    assert row["output"] > 0


def test_unsupported_parameters_are_dropped_and_remembered(app_db):
    script = Script(
        error(400, "Unsupported parameter: reasoning_effort"),
        error(400, "Use max_completion_tokens instead of max_tokens"),
        error(400, "response_format json_schema is not supported"),
        ok(),
    )
    gateway, _ = make(app_db, script)
    assert ask(gateway).value == 1
    assert ask(gateway, "again").value == 1
    last = script.bodies[-1]
    assert "reasoning_effort" not in last
    assert "max_tokens" not in last
    assert last["max_completion_tokens"] == 1000
    assert last["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in last["messages"][0]["content"]
    assert len(script.bodies) == 5


def test_budget_blocks_before_the_call(app_db):
    script = Script(ok())
    gateway, _ = make(app_db, script, budget=0.005)
    with pytest.raises(Paused) as caught:
        ask(gateway)
    assert caught.value.reason == "budget"
    assert not script.bodies


def test_budget_continues_from_earlier_spending(app_db):
    gateway, _ = make(app_db, Script(ok(usage=(1000, 900))), budget=0.0205)
    ask(gateway)
    spent = gateway.budget.spent
    assert spent == pytest.approx(0.01)
    again, _ = make(app_db, Script(ok(usage=(1000, 900))), budget=0.0205)
    assert again.budget.spent == pytest.approx(spent)
    ask(again, "second")
    with pytest.raises(Paused):
        ask(again, "third")


def test_budget_holds_when_calls_run_in_parallel(app_db):
    gateway, _ = make(app_db, Script(ok(usage=(1000, 900))), budget=0.05)

    def one(i):
        try:
            ask(gateway, f"text {i}")
            return True
        except Paused:
            return False

    with ThreadPoolExecutor(8) as pool:
        done = sum(pool.map(one, range(20)))
    assert done == 4  # worst case 0.0101 per call, real cost 0.01: the fifth no longer fits
    assert app_db.value("SELECT SUM(cost) FROM llm_usage") <= 0.05


def test_waiting_calls_use_budget_that_others_give_back():
    budget = Budget(1.0)
    budget.reserve(0.9)
    threading.Timer(0.05, budget.settle, (0.9, 0.1)).start()
    budget.reserve(0.8)
    assert budget.spent == pytest.approx(0.1)


def test_same_question_is_answered_from_the_cache(app_db):
    script = Script(ok())
    gateway, _ = make(app_db, script)
    ask(gateway)
    ask(gateway)
    assert len(script.bodies) == 1
    assert [r["from_cache"] for r in app_db.query("SELECT from_cache FROM llm_usage ORDER BY id")] == [0, 1]
    assert app_db.value("SELECT cost FROM llm_usage ORDER BY id DESC LIMIT 1") == 0


def test_kill_switch_and_cancel(app_db, monkeypatch):
    script = Script(ok())
    cancel = threading.Event()
    gateway, _ = make(app_db, script, cancel=cancel)
    monkeypatch.setenv("RPF_KILL_SWITCH", "1")
    with pytest.raises(Paused, match="kill_switch"):
        ask(gateway)
    monkeypatch.delenv("RPF_KILL_SWITCH")
    cancel.set()
    with pytest.raises(Cancelled):
        ask(gateway)
    assert not script.bodies


def test_too_long_input_is_never_sent(app_db):
    script = Script(ok())
    gateway, _ = make(app_db, script)
    with pytest.raises(BadOutput) as caught:
        ask(gateway, "word " * 100_000)
    assert caught.value.kind == "too_large"
    assert not script.bodies


def test_minute_window():
    now = [0.0]
    limiter = RateLimiter(Limits(rpm=2, tpm=100), clock=lambda: now[0])
    assert limiter.wait_time(40) == 0
    now[0] = 10
    assert limiter.wait_time(70) == pytest.approx(50)
    assert limiter.wait_time(50) == 0
    assert limiter.wait_time(1) == pytest.approx(50)
    now[0] = 60
    assert limiter.wait_time(50) == 0


def test_daily_limit_pauses_with_a_time(app_db):
    prov = provider(limits=Limits(rpd=2))
    gateway, _ = make(app_db, Script(ok()), prov=prov)
    ask(gateway, "1")
    ask(gateway, "2")
    with pytest.raises(Paused) as caught:
        ask(gateway, "3")
    assert caught.value.reason == "daily_limit"
    assert caught.value.details["until"] > time.time() + 86_000


def test_openrouter_only_uses_providers_that_do_not_collect_data(app_db):
    script = Script(ok())
    prov = provider(openrouter_routing=True)
    gateway, _ = make(app_db, script, prov=prov)
    ask(gateway)
    routing = script.bodies[0]["provider"]
    assert routing["data_collection"] == "deny"
    assert routing["max_price"] == {"prompt": 1.0, "completion": 10.0}


# --- Claude through the real SDK, against a small local server that speaks the streaming format ---


class FakeClaude(BaseHTTPRequestHandler):
    status = 200
    stop_reason = "end_turn"
    seen: list[dict] = []

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        type(self).seen.append({"body": body, "path": self.path, "headers": dict(self.headers)})
        if self.status != 200:
            data = json.dumps({"type": "error", "error": {"type": "x", "message": "key sk-ant-1 is wrong"}}).encode()
            self.send_response(self.status)
            self.send_header("content-type", "application/json")
            self.send_header("retry-after", "3")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        usage = {
            "input_tokens": 50,
            "output_tokens": 1,
            "cache_read_input_tokens": 700,
            "cache_creation_input_tokens": 0,
        }
        message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                   "stop_reason": None, "stop_sequence": None, "usage": usage}  # fmt: skip
        events = [
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": GOOD}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": self.stop_reason, "stop_sequence": None}, "usage": {"output_tokens": 42}},
            {"type": "message_stop"},
        ]  # fmt: skip
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    handler = type("Handler", (FakeClaude,), {"seen": []})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    adapter = AnthropicAdapter("sk-ant-1", f"http://127.0.0.1:{server.server_port}")
    yield adapter, handler
    adapter.close()
    server.shutdown()
    server.server_close()


REQUEST = LLMRequest("extract", "system", "user", strict_schema(Answer), 1000)


def test_claude_answer_and_usage(claude):
    adapter, handler = claude
    reply = adapter.complete("claude-haiku-5-5", MODEL, REQUEST)
    assert reply.finish == "stop"
    assert json.loads(reply.text)["value"] == 1
    assert (reply.tokens_in, reply.tokens_out, reply.cached) == (750, 42, 700)
    sent = handler.seen[0]["body"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["output_config"]["effort"] == "low"
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(sent)


def test_claude_refusal_fallback_is_requested_for_models_that_have_it(claude):
    adapter, handler = claude
    adapter.complete("claude-opus-5-6", MODEL.model_copy(update={"refusal_fallback": True}), REQUEST)
    assert handler.seen[0]["body"]["fallbacks"] == "default"


@pytest.mark.parametrize(
    ("stop", "finish"), [("max_tokens", "length"), ("refusal", "refusal"), ("schema_enforcement_failed", "invalid")]
)
def test_claude_stop_reasons(claude, stop, finish):
    adapter, handler = claude
    handler.stop_reason = stop
    assert adapter.complete("m", MODEL, REQUEST).finish == finish


@pytest.mark.parametrize(
    ("status", "kind"), [(401, "auth"), (403, "permission"), (404, "model"), (429, "rate_limit"), (529, "server")]
)
def test_claude_errors(claude, status, kind):
    adapter, handler = claude
    handler.status = status
    with pytest.raises(ProviderError) as caught:
        adapter.complete("m", MODEL, REQUEST)
    assert caught.value.kind == kind
    assert "sk-ant-1" not in str(caught.value)
    if status == 429:
        assert caught.value.retry_after == 3
