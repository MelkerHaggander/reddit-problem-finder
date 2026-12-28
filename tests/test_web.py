"""The web interface: who is let in, what the forms accept, and the way through an analysis."""

from __future__ import annotations

import datetime as dt
import html
import io
import json
import re
import time
from itertools import pairwise

import pytest
from fastapi.testclient import TestClient

from rpf import i18n, paths
from rpf.llm.providers import ProviderError
from rpf.models import default_period
from rpf.pipeline.job import run_dir
from rpf.report.words import Words
from rpf.settings import GITHUB_KEY, KeyStore, load_settings, save_settings
from rpf.sources import places
from rpf.sources.demo import demo_request
from rpf.web import app as web
from rpf.web import forms, views
from tests.helpers import (
    FORUM,
    HN,
    LEMMY,
    Model,
    as_saved_before,
    choosing,
    demo_internet,
    demo_records,
    file_request,
    import_demo,
    notice,
    ready_for_files,
    said,
    squeeze,
    start_engine,
)

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def engine(app_db):
    model = Model()
    engine = start_engine(app_db, model)
    engine.model = model
    yield engine
    engine.close()


@pytest.fixture
def stranger(engine):
    """A browser that has not opened the app's own link."""
    app = web.create_app(engine, PORT, "the-code")
    with TestClient(app, base_url=BASE, follow_redirects=False, headers={"accept-language": "en"}) as client:
        yield client


@pytest.fixture
def browser(stranger):
    assert stranger.get("/open?code=the-code").status_code == 303
    stranger.headers["origin"] = BASE
    return stranger


def upload(browser, content: bytes, name="file.jsonl", **form):
    file_id = browser.post("/data/upload", content=content).json()["id"]
    answer = browser.post("/data/import", data={"upload": f"{file_id}:{name}", "rights": "1", **form})
    if answer.status_code == 303:
        importer = browser.app.state.importer
        for dataset_id in list(importer._threads):
            importer.wait(dataset_id)
    return answer


# The door ----------------------------------------------------------------------------------------------------


def test_only_the_own_browser_is_let_in(stranger):
    assert stranger.get("/").status_code == 403
    assert stranger.get("/open?code=wrong").status_code == 403
    assert stranger.post("/demo", headers={"origin": BASE}).status_code == 403
    assert stranger.get("/alive").json()["app"] == "reddit-problem-finder"
    assert stranger.get("/static/app.css").status_code == 200
    answer = stranger.get("/open?code=the-code")
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "the-code" not in cookie
    assert stranger.get("/").status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:8765", "127.0.0.1", "127.0.0.1:1", "localhost.evil:8765"]
)
def test_other_host_names_are_refused(browser, host):
    """A foreign page can point its own name at this computer (DNS rebinding)."""
    assert browser.get("/", headers={"host": host}).status_code == 421


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.example"}, {"origin": "null"}, {"origin": f"http://127.0.0.1:{PORT + 1}"},
        {"origin": BASE, "sec-fetch-site": "cross-site"}, {"origin": BASE, "sec-fetch-site": "same-site"},
    ],
)  # fmt: skip
def test_posts_from_other_sites_are_refused(browser, headers):
    assert browser.post("/demo", headers=headers).status_code == 403
    assert browser.app is not None and browser.get("/analyses").text.count("/analyses/") == 0


def test_a_post_without_origin_is_refused(browser):
    del browser.headers["origin"]
    assert browser.post("/demo").status_code == 403


def test_pages_allow_nothing_from_outside(browser):
    for path in ("/", "/analyses", "/data", "/settings", "/nothing-here"):
        answer = browser.get(path)
        policy = answer.headers["content-security-policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy
        assert answer.headers["cache-control"] == "no-store" and answer.headers["x-frame-options"] == "DENY"
        assert not re.search(
            r'(?:src|href)="(?:https?:)?//(?!www\.reddit)[^"]*"[^>]*(?:stylesheet|script)', answer.text
        )
        assert not re.search(r"<script(?![^>]*\bsrc=)|\son\w+=|\sstyle=", answer.text), path
    assert browser.get("/nothing-here").status_code == 404


# The way through ---------------------------------------------------------------------------------------------


def all_there(page: str, report) -> bool:
    """The page holds everything that the files hold, and draws every person once in the picture of a problem."""
    seen = squeeze(html.unescape(re.sub(r"<[^>]+>", " ", page)))
    missing = [part for part in said(report, Words(report)) if squeeze(part) not in seen]
    assert not missing, missing[:3]
    for p in [*report.problems, *report.adjacent]:
        own = page.split(f'<section class="chapter" id="{p.id}">')[1].split('<p class="count">')[0]
        assert len(re.findall(r'class="dot (?:l[0-3]|plain-dot)"', own)) == p.authors
        assert own.count('class="pod"') == len(p.pods)
    return True


@pytest.mark.parametrize("mode", ["discover", "validate"])
def test_from_demo_to_download(browser, engine, mode):
    answer = browser.post("/demo", data={"mode": mode})
    assert answer.status_code == 303
    page = answer.headers["location"]
    run_id = page.rsplit("/", 1)[1]
    assert engine.wait(run_id, 60) == "done"
    text = browser.get(page).text
    assert all_there(text, engine.report(run_id)) and text.count("SYNTHETIC DEMO") > 1
    assert run_id in browser.get("/analyses").text
    kinds = {"pdf": b"%PDF-", "md": b"# ", "json": b"{"}
    for kind, start in kinds.items():
        answer = browser.get(f"{page}/report.{kind}")
        assert answer.status_code == 200 and start in answer.content[:200]
        assert "attachment" in answer.headers["content-disposition"] and "DEMO" in answer.headers["content-disposition"]
    assert browser.get(f"{page}/report.exe").status_code == 404
    assert browser.post(f"{page}/delete").headers["location"] == "/analyses"
    assert browser.get(page).status_code == 404


@pytest.mark.parametrize("mode", ["discover", "validate"])
def test_a_report_from_an_earlier_version_still_opens(browser, engine, mode):
    page = browser.post("/demo", data={"mode": mode}).headers["location"]
    run_id = page.rsplit("/", 1)[1]
    assert engine.wait(run_id, 60) == "done"
    report = as_saved_before(engine.report(run_id))
    (run_dir(run_id) / "report.json").write_text(report.model_dump_json(), encoding="utf-8")
    text = browser.get(page).text
    # Nobody knows how hard each of them was hit, so all have the same neutral dot.
    assert all_there(text, report) and not re.search(r'class="dot l[0-3]"', text)
    for kind in ("pdf", "md", "json"):
        assert browser.get(f"{page}/report.{kind}").status_code == 200


@pytest.mark.parametrize("lang", ["sv", "en"])
@pytest.mark.parametrize("mode", ["discover", "validate"])
def test_the_picture_on_the_start_page_is_the_demos_own(engine, mode, lang):
    run_id = engine.create(demo_request(mode, lang))
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    p, example, t = engine.report(run_id).problems[0], views.EXAMPLE_PEOPLE[mode], i18n.translator(lang)
    assert example["pods"] == p.pods
    before, marked = t(f"demo.{mode}.before"), t(f"demo.{mode}.marked")
    quote = next(q for q in p.quotes if q.text == marked.rstrip(".") or q.text == marked)
    assert quote.person == example["person"][lang] and f"{before} {marked}" in quote.context
    spelled = {5: ("fem", "five"), 6: ("sex", "six"), 10: ("Tio", "Ten"), 12: ("Tolv", "Twelve")}
    people, discussions = (spelled[n][lang == "en"] for n in (p.authors, p.discussions))
    assert re.match(rf"{people} \w+ (i|in) {discussions} \w+ ", t(f"demo.{mode}.count"))


@pytest.mark.parametrize("mode", ["discover", "validate"])
def test_headings_in_the_report_never_jump_a_level(browser, engine, mode):
    """People who use a screen reader move between the headings."""
    page = browser.post("/demo", data={"mode": mode}).headers["location"]
    assert engine.wait(page.rsplit("/", 1)[1], 60) == "done"
    levels = [int(n) for n in re.findall(r"<h([1-6])[ >]", browser.get(page).text)]
    assert levels[0] == 1 and len(levels) > 20
    assert all(after <= before + 1 for before, after in pairwise(levels))


def test_strangers_text_is_shown_as_text(browser, engine):
    records = demo_records()
    for record in records:
        if "clicks to chart a turn" in record.get("body", ""):
            record["body"] = record["body"].replace("I counted.", "I counted. <script>alert(1)</script>")
    ready_for_files(engine.app)
    assert upload(browser, "\n".join(map(json.dumps, records)).encode()).status_code == 303
    dataset_id = engine.app.value("SELECT id FROM datasets")

    def show(request, answer):
        if request.task == "extract":
            for text in request.context["texts"]:
                if "<script>" in text["text"]:
                    answer["labels"][text["i"] - 1]["label"] = "P"
                    answer["mentions"].append({
                        "i": text["i"], "kind": "problem", "fit": "core", "holder": "self", "direct": True,
                        "statement": "Simple tasks in the electronic record need far too many clicks.",
                        "quote": "Fourteen clicks to chart a turn. I counted. <script>alert(1)</script>",
                        "emotion": "neutral", "severity": [],
                        **dict.fromkeys(("who", "situation", "consequence", "cause", "solution", "shortcoming")),
                    })  # fmt: skip
        return answer

    engine.model.change = show
    run_id = engine.create(file_request(dataset_id))
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    text = browser.get(f"/analyses/{run_id}").text
    assert "&lt;script&gt;alert(1)" in text and "<script>alert" not in text


def test_a_stopped_analysis_explains_itself_and_goes_on(browser, engine):
    engine.model.fail_at("deep", 1, ProviderError("credit", "Your credit balance is too low"))
    run_id = browser.post("/demo", data={"mode": "discover"}).headers["location"].rsplit("/", 1)[1]
    assert engine.wait(run_id, 60) == "paused"
    text = browser.get(f"/analyses/{run_id}").text
    assert "INCOMPLETE REPORT" in text and i18n.text("en", "pause.credit.title") in text
    assert browser.get(f"/analyses/{run_id}/progress").headers["x-active"] == "0"
    engine.model.calm()
    browser.post(f"/analyses/{run_id}/resume", data={"budget_usd": "3,5"})
    assert engine.wait(run_id, 60) == "done"
    assert engine.request(run_id).budget_usd == 3.5
    assert "INCOMPLETE REPORT" not in browser.get(f"/analyses/{run_id}").text


def test_progress_can_be_followed_and_stopped(browser, engine):
    seen = []

    def slow(request, number):
        time.sleep(0.02)
        if not seen:
            answer = browser.get(f"/analyses/{run_id}/progress")
            seen.append((answer.headers["x-active"], i18n.text("en", "step.plan") in answer.text))
            browser.post(f"/analyses/{run_id}/stop")

    engine.model.trouble = slow
    run_id = engine.create(demo_request("discover", "en"))
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "cancelled"
    assert seen == [("1", True)]


def test_long_texts_stand_under_a_step_and_not_beside_its_name(browser, engine):
    """They once took the whole width, so that the name of the step was left with one letter on each line."""
    plan = "Examine discussions from the last twelve months for first-hand accounts of problems that nurses face. " * 2
    lemmy = ["goodoffmychest", "vent", "asklemmy", "nostupidquestions", "mildlyinfuriating", "maliciouscompliance"]
    names = [HN, *(f"{name}@lemmy.world" for name in lemmy), "nursing@lemmy.ca", FORUM, places.GITHUB]
    counts = {"interpretation": plan, "subreddits": 12, "subreddit_names": names, "fetched": 3002}
    state = {"counts": counts, "done": ["plan", "subreddits"], "step": "collect", "share": 0.11}
    run_id = engine.create(demo_request("discover", "en").model_copy(update={"area": "nursing  in hospitals"}))
    engine.app.execute("UPDATE runs SET status='running', progress=? WHERE id=?", (json.dumps(state), run_id))

    steps = {step["name"]: step for step in views.progress(engine, run_id, "en")["steps"]}
    assert max(len(step["found"]) for step in steps.values()) < 40
    assert steps["plan"]["about"] == [{"name": "", "text": plan}]
    assert steps["subreddits"]["found"] == i18n.count("en", "subreddits", 12)
    assert [(part["name"], part["text"]) for part in steps["subreddits"]["about"]] == [
        ("Hacker News", ""), ("Lemmy", ", ".join([*lemmy, "nursing@lemmy.ca"])), ("Independent forums", FORUM),
        ("GitHub", ""), ("", "and 2 more"),
    ]  # fmt: skip
    page = browser.get(f"/analyses/{run_id}/progress").text
    assert re.findall(r'<span class="found">(.+?)</span>', page) == [s["found"] for s in steps.values() if s["found"]]
    # What the user typed is the heading until the plan has given it a better one.
    assert 'data-title="Nursing in hospitals"' in page
    engine.app.execute("UPDATE runs SET status='cancelled' WHERE id=?", (run_id,))


# Forms -------------------------------------------------------------------------------------------------------


GOOD = {"mode": "discover", "area": "Nursing", "audience": "nurses", "source": "files", "budget_usd": "2"}


def test_nothing_starts_before_everything_is_in_place(browser, engine, tmp_path):
    answer = browser.post("/analyses", data=GOOD)
    assert answer.status_code == 422
    for code in ("no_key", "no_consent", "no_data"):
        assert i18n.text("en", f"error.{code}") in answer.text
    assert engine.app.value("SELECT COUNT(*) FROM runs") == 0
    # What was typed is still there.
    assert 'value="Nursing"' in answer.text

    KeyStore().set("anthropic", "sk-test")
    dataset_id = import_demo(engine.app, tmp_path)
    answer = browser.post("/analyses", data={**GOOD, "datasets": dataset_id})
    assert answer.status_code == 422 and i18n.text("en", "error.no_consent") in answer.text
    answer = browser.post("/analyses", data={**GOOD, "datasets": dataset_id, "consent": "anthropic"})
    assert answer.status_code == 303
    assert engine.wait(answer.headers["location"].rsplit("/", 1)[1], 60) == "done"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"area": ""}, "area_missing"), ({"mode": "validate", "problem": "short"}, "problem_missing"),
        ({"start": "2026-05-01", "end": "2026-01-01"}, "period_reversed"), ({"start": "yesterday"}, "bad_date"),
        ({"budget_usd": "0"}, "bad_budget_usd"), ({"budget_usd": "much"}, "bad_budget_usd"),
        ({"top_n": "99"}, "bad_top_n"), ({"include_subs": "not a/sub!"}, "bad_subreddit"),
        ({"sub_mode": "manual"}, "manual_without_subreddits"), ({"area": "x" * 400}, "too_long"),
    ],
)  # fmt: skip
def test_mistakes_are_explained_next_to_the_field(browser, change, code):
    answer = browser.post("/analyses", data={**GOOD, **change})
    assert answer.status_code == 422
    assert i18n.has(f"error.{code}") and i18n.text("en", f"error.{code}") in answer.text


def test_all_mistakes_are_shown_at_once(browser):
    wrong = {"mode": "validate", "problem": "", "period": "own", "start": "yesterday", "top_n": "", "min_evidence": "?"}
    text = browser.post("/analyses", data={**GOOD, **wrong, "budget_usd": "much"}).text
    for code in ("problem_missing", "bad_date", "bad_min_evidence", "bad_budget_usd"):
        assert i18n.text("en", f"error.{code}") in text, code


@pytest.mark.parametrize(
    ("today", "months", "start"),
    [
        ((2026, 12, 25), 12, (2025, 12, 25)), ((2026, 12, 25), 3, (2026, 9, 25)), ((2026, 1, 31), 24, (2024, 1, 31)),
        # The day does not exist in every month.
        ((2024, 2, 29), 12, (2023, 2, 28)), ((2026, 8, 31), 6, (2026, 2, 28)),
    ],
)  # fmt: skip
def test_a_period_ends_today_and_starts_on_the_same_day(today, months, start):
    assert default_period(dt.date(*today), months) == (dt.date(*start), dt.date(*today))


def test_a_ready_made_period_goes_before_the_dates(engine):
    base = forms.defaults(engine.app, load_settings(engine.app), "en")
    old = {"start": "2026-01-01", "end": "2026-02-01"}
    for months in forms.PERIODS:
        request, values, _ = forms.read_request({**GOOD, **old, "period": months}, base)
        assert (request.start, request.end) == default_period(months=int(months)) and values["period"] == months
    # Two dates without a choice are dates that somebody typed.
    for form in ({**GOOD, **old, "period": "own"}, {**GOOD, **old}):
        request, values, _ = forms.read_request(form, base)
        assert (request.start.isoformat(), request.end.isoformat()) == tuple(old.values())
        assert values["period"] == "own"
    request, values, _ = forms.read_request(GOOD, base)
    assert (request.start, request.end) == default_period() and values["period"] == "12"


@pytest.mark.parametrize(
    ("sent_to", "form", "belongs_to"),
    [
        ("/analyses", {"mode": "discover"}, "/"), ("/data/import", {}, "/data"),
        ("/settings/limits", {"budget_usd": "x"}, "/settings"),
    ],
)  # fmt: skip
def test_the_menu_shows_where_you_are_after_a_mistake(browser, sent_to, form, belongs_to):
    answer = browser.post(sent_to, data=form)
    assert answer.status_code == 422
    assert re.findall(r'<a href="([^"]+)" aria-current="page"', answer.text) == [belongs_to]


def test_fields_of_the_other_mode_do_not_steer(browser, engine):
    ready_for_files(engine.app)
    base = forms.defaults(engine.app, load_settings(engine.app), "en")
    request, _, _ = forms.read_request({**GOOD, "problem": "An old text in a hidden field", "questions": "?"}, base)
    assert request.problem == request.questions == ""
    request, _, _ = forms.read_request(
        {"mode": "validate", "problem": "Double charting", "focus": "cost", "top_n": "3"}, base
    )
    assert request.focus == "" and request.top_n == 10


# Boxes on the start page come as one empty value and one for each that is ticked.
FORUMS = {"mode": "discover", "area": "Nursing", "source": "forums", "budget_usd": "2", "sources": [""]}


@pytest.fixture
def online(engine):
    """An app that may use the AI model and reads pretend forums."""
    ready_for_files(engine.app)
    engine.model.change = choosing(LEMMY, HN).change
    engine._web = demo_internet().web
    return engine


def ticked(page: str, name: str) -> list[str]:
    boxes = re.findall(rf'<input type="checkbox"[^>]* name="{name}"[^>]*>', page)
    return [re.search(r'value="([^"]*)"', box)[1] for box in boxes if " checked" in box]


def test_the_start_page_offers_every_source_that_can_be_read(browser):
    page = browser.get("/").text
    assert ticked(page, "sources") == ["hackernews", "lemmy", "discourse", "github"]
    # Reddit needs a key and an approval first.
    assert re.search(r'name="sources" value="reddit" disabled', page)
    assert i18n.text("en", "source.unconnected") in page


def test_an_analysis_reads_the_ticked_sources_only(browser, online):
    answer = browser.post("/analyses", data={**FORUMS, "sources": ["", "lemmy", "github"]})
    run_id = answer.headers["location"].rsplit("/", 1)[1]
    assert online.wait(run_id, 60) == "done"
    assert [s["name"] for s in online.report(run_id).method["sources"]] == ["lemmy"]
    page = browser.get(f"/analyses/{run_id}").text
    assert f"{LEMMY}, 20" in page
    # The next analysis can start from the same choice.
    assert ticked(browser.get(f"/?from={run_id}").text, "sources") == ["lemmy", "github"]


def test_at_least_one_source_is_needed_unless_the_forums_are_named(browser, online):
    answer = browser.post("/analyses", data=FORUMS)
    assert answer.status_code == 422 and i18n.text("en", "error.no_sources") in answer.text
    assert ticked(answer.text, "sources") == []
    named = {"sub_mode": "manual", "include_subs": f"https://{FORUM}/latest"}
    answer = browser.post("/analyses", data={**FORUMS, **named})
    run_id = answer.headers["location"].rsplit("/", 1)[1]
    assert online.wait(run_id, 60) == "done"
    assert [s["name"] for s in online.report(run_id).method["subreddits"]] == [FORUM]


def test_a_named_forum_is_read_although_its_source_is_not_ticked(browser, online):
    answer = browser.post("/analyses", data={**FORUMS, "sources": ["", "lemmy"], "include_subs": FORUM})
    run_id = answer.headers["location"].rsplit("/", 1)[1]
    assert online.wait(run_id, 60) == "done"
    assert {s["name"] for s in online.report(run_id).method["subreddits"]} == {FORUM, LEMMY}


def test_a_forum_whose_source_is_off_is_explained_before_the_start(browser, online):
    for place in ("r/nursing", "autism@lemmy.world"):
        settings = load_settings(online.app)
        settings.sources_off = ["lemmy"]
        save_settings(online.app, settings)
        answer = browser.post("/analyses", data={**FORUMS, "sources": ["", "hackernews"], "include_subs": place})
        assert answer.status_code == 422 and i18n.text("en", "error.source_off") in answer.text
    assert online.app.value("SELECT COUNT(*) FROM runs") == 0


def test_texts_in_swedish_are_not_promised(browser, online):
    data = {**FORUMS, "sources": ["", "lemmy"], "language": "sv"}
    answer = browser.post("/analyses", data=data)
    assert answer.status_code == 422 and i18n.text("en", "error.forums_in_english") in answer.text


def test_an_earlier_analysis_fills_the_form(browser, engine):
    run_id = engine.create(demo_request("discover", "en").model_copy(update={"top_n": 7, "exclude_subs": ["memes"]}))
    text = browser.get(f"/?from={run_id}").text
    assert 'value="7"' in text and "memes" in text
    assert browser.get("/?from=../../etc/passwd").status_code == 200


def test_the_price_is_shown_before_the_start(browser):
    normal = browser.post("/estimate", data=GOOD).text
    deep = browser.post("/estimate", data={**GOOD, "depth": "deep"}).text
    price = lambda text: float(re.search(r"(\d+\.\d\d) USD", text).group(1))  # noqa: E731
    assert 0.5 < price(normal) < price(deep)


# Material ----------------------------------------------------------------------------------------------------


def test_upload_import_and_delete(browser, engine):
    content = "\n".join(map(json.dumps, demo_records())).encode()
    assert upload(browser, content, "nurses.jsonl").status_code == 303
    text = browser.get("/data").text
    assert "nurses.jsonl" in text and "41\u00a0posts" in text and "54\u00a0comments" in text
    # The app's copy of the file is gone, the imported texts are not.
    assert not list((paths.home() / "incoming").glob("*"))
    dataset_id = engine.app.value("SELECT id FROM datasets")
    browser.post(f"/data/{dataset_id}/delete")
    assert "nurses.jsonl" not in browser.get("/data").text
    assert not list((paths.home() / "datasets").glob("*.db"))


def test_an_import_with_an_error_keeps_what_was_typed(browser):
    form = {"paths": "/no/such/<file>.jsonl", "subs": "nursing, Teachers"}
    page = browser.post("/data/import", data=form).text
    assert typed(page, "subs") == "nursing, Teachers" and "/no/such/&lt;file&gt;.jsonl</textarea>" in page


def test_imports_need_rights_and_a_real_file(browser, engine, tmp_path):
    answer = browser.post("/data/import", data={"paths": str(tmp_path / "gone.jsonl")})
    assert answer.status_code == 422
    assert (
        i18n.text("en", "error.rights_missing") in answer.text and i18n.text("en", "error.path_missing") in answer.text
    )
    answer = browser.post("/data/import", data={"upload": "../../secrets/keys.json:x", "rights": "1"})
    assert answer.status_code == 422
    upload(browser, b"this is not a file with posts")
    row = engine.app.one("SELECT status, notice FROM datasets")
    assert row["status"] == "failed" and i18n.has(f"import.{row['notice']}")
    assert i18n.text("en", f"import.{row['notice']}") in browser.get("/data").text


# Settings ----------------------------------------------------------------------------------------------------


def test_a_key_is_saved_and_never_shown_again(browser, engine):
    form = {"provider": "openai", "key_openai": "sk-abcdefghijklmnop-WXYZ", "consent_openai": "1"}
    assert browser.post("/settings/ai", data=form).status_code == 303
    text = browser.get("/settings").text
    assert "sk-abcdefghijklmnop" not in text and "WXYZ" in text
    assert KeyStore().get("openai") == "sk-abcdefghijklmnop-WXYZ"
    assert load_settings(engine.app).provider == "openai"
    # The key is not in the database either.
    assert "abcdefghijklmnop" not in json.dumps(engine.app.get("settings"))
    browser.post("/settings/key/delete", data={"name": "openai"})
    assert KeyStore().get("openai") is None
    assert browser.post("/settings/ai", data={**form, "key_openai": "has a space"}).status_code == 422


@pytest.mark.parametrize("kind", ["auth", "credit", "permission", "network", "timeout", "server", "rate_limit"])
def test_a_key_that_fails_says_why(browser, monkeypatch, kind):
    class Adapter:
        def check_key(self):
            raise ProviderError(kind, "")

        def close(self):
            pass

    monkeypatch.setattr(web, "adapter_factory", lambda settings, keys: lambda provider: Adapter())
    answer = browser.post("/settings/ai", data={"provider": "openai", "key_openai": "sk-12345678", "test": "1"})
    page = browser.get(answer.headers["location"].split("#")[0]).text
    code = kind if i18n.has(f"settings.tested.{kind}") else "server"
    assert i18n.text("en", f"settings.tested.{code}") in page


def test_sources_are_switched_on_and_off(browser, engine):
    shown = ["hackernews", "lemmy", "discourse", "github"]
    answer = browser.post("/settings/sources", data={"shown": shown, "on": ["lemmy", "discourse"]})
    assert answer.status_code == 303 and load_settings(engine.app).sources_off == ["hackernews", "github"]
    page = browser.get("/").text
    assert ticked(page, "sources") == ["lemmy", "discourse"]
    assert re.search(r'name="sources" value="github" disabled', page) and i18n.text("en", "source.off") in page
    # Reddit was not shown as a switch, so nothing was said about it.
    browser.post("/settings/sources", data={"shown": shown, "on": shown})
    assert load_settings(engine.app).sources_off == []


def test_every_source_says_what_it_allows(browser):
    page = html.unescape(browser.get("/settings").text)
    known = places.catalogue()
    for source in known["sources"].values():
        assert source["name"]["en"] in page and source["about"]["en"] in page and source["note"]["en"] in page
        assert not source["rules"] or f'href="{source["rules"]}"' in page
    for forum, about in known["forums"].items():
        assert forum in page and about["licence"] in page


def test_the_keys_for_the_sources(browser, engine):
    everything = {"shown": "github", "on": "github"}
    assert browser.post("/settings/sources", data={**everything, "github_key": "two words"}).status_code == 422
    assert KeyStore().get(GITHUB_KEY) is None
    browser.post("/settings/sources", data={**everything, "github_key": "github_pat_abcdefgh_WXYZ"})
    page = browser.get("/settings").text
    assert "github_pat_abcdefgh" not in page and "WXYZ" in page
    assert KeyStore().get(GITHUB_KEY) == "github_pat_abcdefgh_WXYZ"
    answer = browser.post("/settings/key/delete", data={"name": GITHUB_KEY})
    assert answer.headers["location"].endswith("#sources") and KeyStore().get(GITHUB_KEY) is None

    # Reddit can be ticked once there are keys and the user has confirmed the right to use it.
    reddit = {"client_id": "abcdefghij", "client_secret": "klmnopqrstu"}
    browser.post("/settings/sources", data={**everything, **reddit})
    assert re.search(r'name="sources" value="reddit" disabled', browser.get("/").text)
    browser.post("/settings/sources", data={**everything, "rights": "1"})
    assert "reddit" in ticked(browser.get("/").text, "sources")
    assert "klmnopqrstu" not in browser.get("/settings").text


def test_limits_and_own_provider(browser, engine):
    assert browser.post("/settings/limits", data={"budget_usd": "0,75", "parallel_calls": "2"}).status_code == 303
    settings = load_settings(engine.app)
    assert (settings.budget_usd, settings.parallel_calls) == (0.75, 2)
    assert browser.post("/settings/limits", data={"budget_usd": "-1", "parallel_calls": "2"}).status_code == 422

    own = {
        "custom_name": "Mine", "custom_base_url": "https://api.example.com/v1", "custom_model_id": "m",
        "custom_price_in": "0,1", "custom_price_out": "0.2",
    }  # fmt: skip
    assert browser.post("/settings/custom", data=own).status_code == 303
    assert load_settings(engine.app).custom.price_in == 0.1
    answer = browser.post("/settings/custom", data={**own, "custom_base_url": "http://localhost:11434/v1"})
    assert answer.status_code == 422 and i18n.has("error.url_not_https")


def typed(page: str, name: str) -> str:
    return re.search(rf'<input[^>]* name="{name}"[^>]* value="([^"]*)"', page)[1]


def test_what_was_typed_stays_when_it_cannot_be_saved(browser):
    own = {
        "custom_name": "My <own>", "custom_base_url": "http://api.example.com/v1", "custom_model_id": "m-1",
        "custom_price_in": "0,1", "custom_price_out": "x",
    }  # fmt: skip
    page = browser.post("/settings/custom", data=own).text
    assert {name: html.unescape(typed(page, name)) for name in own} == own and "<own>" not in page
    page = browser.post("/settings/limits", data={"budget_usd": "abc", "parallel_calls": "3"}).text
    assert (typed(page, "budget_usd"), typed(page, "parallel_calls")) == ("abc", "3")
    page = browser.post("/settings/privacy", data={"api_cache_days": "99", "keep_texts": "1"}).text
    assert typed(page, "api_cache_days") == "99" and re.search(r'name="keep_texts" value="1" checked', page)
    page = browser.post("/settings/ai", data={"provider": "openai", "key_openai": "sk secret"}).text
    assert "sk secret" not in page


def test_numbers_in_fields_are_written_as_the_user_would(browser):
    browser.post("/settings/limits", data={"budget_usd": "0,75", "parallel_calls": "2"})
    swedish = {"accept-language": "sv"}
    assert typed(browser.get("/settings").text, "budget_usd") == "0.75"
    assert typed(browser.get("/settings", headers=swedish).text, "budget_usd") == "0,75"
    assert typed(browser.get("/", headers=swedish).text, "budget_usd") == "0,75"


def test_a_new_address_needs_a_new_consent(browser, engine):
    settings = load_settings(engine.app)
    settings.consents["custom"] = 1.0
    save_settings(engine.app, settings)
    browser.post("/settings/custom", data={
        "custom_name": "Mine", "custom_base_url": "https://api.example.com/v1", "custom_model_id": "m",
        "custom_price_in": "1", "custom_price_out": "2",
    })  # fmt: skip
    assert "custom" not in load_settings(engine.app).consents


def test_language_follows_the_browser_until_it_is_chosen(browser):
    assert '<html lang="en"' in browser.get("/").text
    assert '<html lang="sv"' in browser.get("/", headers={"accept-language": "sv-SE,sv;q=0.9,en;q=0.8"}).text
    assert browser.post("/language", data={"language": "sv", "back": "/settings"}).headers["location"] == "/settings"
    assert '<html lang="sv"' in browser.get("/").text
    assert browser.post("/language", data={"language": "sv", "back": "//evil.example"}).headers["location"] == "/"


def test_a_page_that_breaks_tells_where_the_log_is(browser, monkeypatch):
    monkeypatch.setattr(web.views, "runs", lambda *args: 1 / 0)
    with TestClient(browser.app, base_url=BASE, cookies=browser.cookies, raise_server_exceptions=False) as client:
        answer = client.get("/analyses")
    assert answer.status_code == 500 and "app.log" in answer.text and "ZeroDivisionError" not in answer.text


def test_pdf_opens(browser, engine):
    from pypdf import PdfReader

    run_id = browser.post("/demo", data={"mode": "validate"}).headers["location"].rsplit("/", 1)[1]
    engine.wait(run_id, 60)
    assert len(PdfReader(io.BytesIO(browser.get(f"/analyses/{run_id}/report.pdf").content)).pages) > 3
    assert notice(engine, run_id) == {}
