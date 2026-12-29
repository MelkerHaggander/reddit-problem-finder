"""The whole chain on the made-up demo texts, where every right answer is known."""

from __future__ import annotations

import json
import random
import sqlite3
import time

import pytest

from fpf.db import Db
from fpf.llm.providers import ProviderError
from fpf.llm.simulated import answers
from fpf.pipeline.job import run_dir
from fpf.settings import load_settings, save_settings
from fpf.sources.demo import demo_request
from tests.helpers import (
    Model,
    content,
    file_request,
    gold,
    import_demo,
    notice,
    ready_for_files,
    run,
    start_engine,
    tasks,
)  # fmt: skip

TITLES = {item["title"][1]: key for key, item in answers()["problems"].items()}


@pytest.fixture
def model():
    return Model()


@pytest.fixture
def engine(app_db, model):
    engine = start_engine(app_db, model)
    yield engine
    engine.close()


def discover(**changes):
    return demo_request("discover", "en").model_copy(update=changes)


def validate(**changes):
    return demo_request("validate", "en").model_copy(update=changes)


# Right answers -----------------------------------------------------------------------------------------------


def test_discover_counts_people_and_not_texts(engine):
    run_id, status = run(engine, discover())
    assert status == "done"
    report = engine.report(run_id)
    assert report.complete and report.demo and len(report.problems) == 10
    for problem in report.problems:
        right = gold(TITLES[problem.title])
        assert problem.authors == right["authors"], problem.title
        assert problem.discussions == right["discussions"], problem.title
        assert problem.mentions == right["mentions"], problem.title
        assert problem.opposite == right["opposite"], problem.title
        assert len(problem.subreddits) == right["subreddits"], problem.title
    assert [p.rank for p in report.problems] == list(range(1, 11))
    assert all(a.score >= b.score for a, b in zip(report.problems, report.problems[1:], strict=False))
    # The eleventh problem is listed, not hidden.
    assert [m["rank"] for m in report.more] == [11]
    assert all(q.ok for q in report.qa)


def test_validate_finds_support_and_resistance(engine):
    run_id, status = run(engine, validate())
    assert status == "done"
    report = engine.report(run_id)
    main = report.problems[0]
    right = gold("double")
    assert main.id == "M"
    assert (main.authors, main.discussions, main.opposite) == (
        right["authors"],
        right["discussions"],
        right["opposite"],
    )
    assert report.verdict["code"] == "supported"
    # The forms of the problem share its people. Nobody is added on the way.
    assert sum(p.authors for p in report.problems[1:]) >= right["authors"]
    assert {TITLES.get(p.title) for p in report.adjacent} == {"overtime", "slow"}
    assert report.answers and all(a["question"] for a in report.answers)


def test_too_little_evidence_is_never_confirmed(engine):
    # Thirteen people are asked for and twelve have the problem.
    run_id, status = run(engine, validate(min_evidence=13))
    report = engine.report(run_id)
    assert status == "done" and report.verdict["code"] == "insufficient"
    run_id, status = run(engine, discover(min_evidence=30))
    report = engine.report(run_id)
    assert status == "done"
    assert report.problems == [] and len(report.weak) == 11
    assert all(w["rank"] is None and w["evidence_level"] == "insufficient" for w in report.weak)


def test_same_question_twice_gives_the_same_report_for_free(app_db, model):
    """Answers arrive in a new order every time. The result must not depend on it, and nothing is asked twice."""
    engine = start_engine(app_db, model)
    model.trouble = lambda request, number: time.sleep(random.random() / 50)
    first, _ = run(engine, discover())
    calls = len(model.asked)
    second, _ = run(engine, discover())
    assert len(model.asked) == calls
    assert content(engine.report(first)) == content(engine.report(second))
    # The same goes for a model that is asked again, without the stored answers.
    app_db.execute("DELETE FROM llm_cache")
    third, _ = run(engine, discover())
    assert len(model.asked) == 2 * calls
    assert content(engine.report(first)) == content(engine.report(third))
    engine.close()


@pytest.mark.parametrize(("wrong", "calls"), [(1, 2), (9, 2)])
def test_a_plan_in_the_wrong_language_is_asked_for_once_more(engine, model, wrong, calls):
    """The plan is read while the analysis runs and gives the report its title."""
    swedish, english = answers()["plan"]["discover"]["interpretation"]
    asked = []

    def change(request, answer):
        if request.task == "plan":
            asked.append(request)
            if len(asked) <= wrong:
                answer |= {"interpretation": english, "questions": ["Which problems do nurses have with their notes?"]}
        return answer

    model.change = change
    run_id, status = run(engine, demo_request("discover", "sv"))
    assert status == "done" and len(asked) == calls
    assert "sentences in Swedish" in asked[0].system
    assert "must be written in Swedish" not in asked[0].user and "must be written in Swedish" in asked[1].user
    # A model that will not listen is no reason to stop.
    shown = json.loads(engine.app.value("SELECT progress FROM runs WHERE id=?", (run_id,)))["counts"]["interpretation"]
    assert shown == (swedish if wrong == 1 else english)


# The user's choices ------------------------------------------------------------------------------------------


def test_choices_have_an_effect(engine):
    run_id, _ = run(engine, discover(top_n=3))
    report = engine.report(run_id)
    assert len(report.problems) == 3 and len(report.more) == 8

    run_id, _ = run(engine, discover(ranking="severity"))
    report = engine.report(run_id)
    ranked = [p.severity * p.evidence_factor for p in report.problems]
    assert ranked == sorted(ranked, reverse=True)

    run_id, _ = run(engine, discover(ranking="frequency"))
    people = [p.authors for p in engine.report(run_id).problems]
    assert people == sorted(people, reverse=True)

    run_id, _ = run(engine, discover(content="posts"))
    report = engine.report(run_id)
    assert report.method["counts"]["filtered"]["other_kind"] == 54
    assert sum(s["read"] for s in report.method["subreddits"]) == report.method["counts"]["read"] <= 41


def test_subreddits_can_be_chosen_and_left_out(engine):
    run_id, _ = run(engine, discover(exclude_subs=["newgrads.example"]))
    names = {s["name"] for s in engine.report(run_id).method["subreddits"]}
    assert "newgrads.example" not in names and "nursing.example" in names

    run_id, _ = run(engine, discover(sub_mode="manual", include_subs=["nursing.example", "nowhere"]))
    report = engine.report(run_id)
    assert [s["name"] for s in report.method["subreddits"]] == ["nursing.example"]
    assert {"code": "subreddits_missing", "names": ["nowhere"]} in report.notices
    assert all(s["name"] == "nursing.example" for p in report.problems for s in p.subreddits)


def test_period_is_respected_and_gaps_are_told(engine):
    whole = discover()
    middle = whole.start + (whole.end - whole.start) / 2
    run_id, _ = run(engine, whole.model_copy(update={"start": middle}))
    report = engine.report(run_id)
    assert report.period["first"] >= middle.isoformat()
    assert report.method["counts"]["posts"] < 41

    long_ago = whole.start.replace(year=whole.start.year - 2)
    run_id, _ = run(engine, whole.model_copy(update={"start": long_ago}))
    codes = {n["code"] for n in engine.report(run_id).notices}
    assert "period_gaps" in codes


def test_nothing_in_the_period_pauses_with_a_reason(engine):
    old = discover()
    old = old.model_copy(update={"start": old.start.replace(year=2010), "end": old.start.replace(year=2011)})
    run_id, status = run(engine, old)
    assert status == "paused" and notice(engine, run_id)["code"] == "no_data_in_period"


# Interruptions -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("task", "number", "partial"),
    [
        ("plan", 1, False), ("extract", 1, False), ("extract", 3, True), ("group", 1, True), ("members", 1, True),
        ("deep", 4, True), ("support", 1, True), ("overall", 1, True),
    ],
)  # fmt: skip
def test_goes_on_where_it_stopped(app_db, task, number, partial):
    whole = Model()
    engine = start_engine(app_db, whole)
    expected, _ = run(engine, discover())
    app_db.execute("DELETE FROM llm_cache")

    model = Model()
    engine._adapters = lambda settings, keys: lambda provider: model
    model.fail_at(task, number, ProviderError("auth", "key revoked"))
    run_id, status = run(engine, discover())
    assert status == "paused"
    assert notice(engine, run_id) | {"message": ""} == {
        "code": "auth", "step": notice(engine, run_id)["step"], "provider": "Demo", "model": "Demo", "message": "",
    }  # fmt: skip
    early = engine.report(run_id)
    assert (early is not None) == partial
    if early:
        assert not early.complete
        # Groups that no model has looked at yet need a warning of their own.
        warned = "partial" in {n["code"] for n in early.notices}
        assert warned == (task in ("extract", "group", "members"))

    model.calm()
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    report = engine.report(run_id)
    assert report.complete and "partial" not in {n["code"] for n in report.notices}
    assert content(report) == content(engine.report(expected))
    # Everything that was answered before the stop is used again.
    assert model.refused and tasks(model).total() - model.refused == tasks(whole).total()
    engine.close()


def test_stop_and_continue(app_db):
    model = Model()
    engine = start_engine(app_db, model)
    run_id = engine.create(discover())

    def stop(request, number):
        if request.task == "deep" and number == 8:
            engine.cancel(run_id)

    model.trouble = stop
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "cancelled"
    early = engine.report(run_id)
    done = [p for p in early.problems if p.deep]
    assert not early.complete and 1 <= len(done) < 10
    model.calm()
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    # Ten problems, ten deep analyses: none was done twice.
    assert tasks(model)["deep"] == 10
    engine.close()


def test_a_crash_can_be_continued(app_db):
    """The app disappears in the middle of a step. The next start marks the run, and the user continues it."""
    model = Model()
    engine = start_engine(app_db, model)
    model.fail_at("group", 1, ProviderError("auth", ""))
    run_id, _ = run(engine, discover())
    engine.close()
    app_db.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
    with Db(run_dir(run_id) / "run.db") as db:
        db.execute("UPDATE steps SET status='running' WHERE name='group'")

    model.calm()
    engine = start_engine(app_db, model)
    assert engine.status(run_id) == "interrupted"
    read = tasks(model)["extract"]
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    assert tasks(model)["extract"] == read
    engine.close()


def test_closing_the_app_leaves_the_analysis_ready_to_continue(app_db):
    model = Model()
    engine = start_engine(app_db, model)
    run_id = engine.create(discover())
    model.trouble = lambda request, number: engine._current[1].set() or setattr(engine, "_closing", True)
    engine.start(run_id)
    engine._thread.join(20)
    assert engine.status(run_id) == "interrupted"


def test_one_at_a_time_and_waiting_ones_can_be_taken_back(app_db):
    model = Model()
    engine = start_engine(app_db, model)
    first, second, third = (engine.create(discover()) for _ in range(3))
    seen = []
    model.trouble = lambda request, number: seen.append(engine.status(second)) or time.sleep(0.002)
    for run_id in (first, second, third):
        engine.start(run_id)
    engine.cancel(third)
    assert engine.status(third) == "cancelled"
    assert engine.wait(first, 60) == "done"
    assert set(seen) == {"queued"}
    assert engine.wait(second, 60) == "done"
    assert not (run_dir(third) / "run.db").exists()
    engine.close()


def test_an_unexpected_error_is_reported_and_can_be_retried(app_db, monkeypatch):
    model = Model()
    engine = start_engine(app_db, model)
    from fpf import engine as module

    real = module.WORK["rank"]
    monkeypatch.setitem(module.WORK, "rank", lambda job: 1 / 0)
    run_id, status = run(engine, discover())
    assert status == "failed"
    assert notice(engine, run_id) == {
        "code": "internal", "step": "rank", "error": "ZeroDivisionError: division by zero",
    }  # fmt: skip
    monkeypatch.setitem(module.WORK, "rank", real)
    calls = len(model.asked)
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    assert tasks(model)["extract"] and calls < len(model.asked)
    engine.close()


# Money -------------------------------------------------------------------------------------------------------


@pytest.fixture
def paid(app_db, tmp_path):
    """An engine that reads files with a model that costs five cents per call."""
    ready_for_files(app_db)
    model = Model(price=0.05)
    engine = start_engine(app_db, model)
    engine.model = model
    engine.dataset = import_demo(app_db, tmp_path)
    yield engine
    engine.close()


def spent(engine, run_id):
    return engine.app.value("SELECT SUM(cost) FROM llm_usage WHERE run_id=?", (run_id,), 0.0)


def test_stops_at_the_budget_and_continues_with_a_higher_one(paid):
    run_id, status = run(paid, file_request(paid.dataset, budget_usd=1.3))
    assert status == "paused"
    details = notice(paid, run_id)
    assert details["code"] == "budget" and details["limit"] == 1.3
    assert 0.8 < spent(paid, run_id) <= 1.3
    early = paid.report(run_id)
    assert not early.complete and early.usage["cost"] == round(spent(paid, run_id), 4)

    paid.set_budget(run_id, 5)
    paid.start(run_id)
    assert paid.wait(run_id, 60) == "done"
    report = paid.report(run_id)
    assert report.usage["cost"] == pytest.approx(0.05 * len(paid.model.asked))
    assert report.usage["budget"] == 5
    assert report.method["models"] == {"bulk": ["Claude Haiku 5.5"], "strong": ["Claude Opus 5.6"]}


def test_a_hopeless_budget_stops_before_reading(paid):
    run_id, status = run(paid, file_request(paid.dataset, budget_usd=0.2))
    assert status == "paused" and notice(paid, run_id)["code"] == "budget_too_small"
    assert set(paid.model.asked) == {"plan"}


def test_links_lead_to_the_discussions(paid):
    run_id, status = run(paid, file_request(paid.dataset))
    assert status == "done"
    report = paid.report(run_id)
    assert not report.demo and report.method["files"] == ["nursing.jsonl"]
    for problem in report.problems:
        for quote in problem.quotes:
            assert quote.link.startswith(f"https://www.reddit.com/r/{quote.sub}/comments/f")
        assert len(set(problem.links)) == len(problem.links)


# Answers that cannot be trusted ------------------------------------------------------------------------------


def test_invented_quotes_never_reach_the_report(app_db, model):
    def invent(request, answer):
        if request.task == "extract":
            for mention in answer["mentions"][::4]:
                mention["quote"] = "Nobody in this material ever wrote these words"
        return answer

    model.change = invent
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover())
    assert status == "done"
    report = engine.report(run_id)
    assert "Nobody in this material" not in report.model_dump_json()
    check = next(q for q in report.qa if q.id == "quotes")
    assert check.ok and check.values["dropped"] > 10
    engine.close()


def test_claims_without_support_are_dropped(app_db, model):
    def invent(request, answer):
        if request.task == "deep":
            real = answer["claims"][0]["evidence"]
            answer["claims"] += [
                {"section": "causes", "text": "It costs hospitals 4711 dollars a week.", "evidence": real, "kind": "observation"},
                {"section": "causes", "text": "A claim that cites nothing.", "evidence": [], "kind": "observation"},
                {"section": "causes", "text": "A claim that cites a source that is not there.", "evidence": ["m99999"], "kind": "observation"},
                {"section": "causes", "text": "A claim that the second model rejects.", "evidence": real, "kind": "observation"},
            ]  # fmt: skip
        if request.task == "support":
            claims = {c["n"]: c["text"] for c in request.context["claims"]}
            for verdict in answer["verdicts"]:
                if "rejects" in claims[verdict["n"]]:
                    verdict["verdict"] = "unsupported"
        return answer

    model.change = invent
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover(top_n=4))
    assert status == "done"
    text = engine.report(run_id).model_dump_json()
    assert "4711" not in text and "A claim that" not in text
    check = next(q for q in engine.report(run_id).qa if q.id == "claims")
    assert check.values["dropped"] == 16
    engine.close()


@pytest.mark.parametrize(
    ("task", "code"), [("group", "grouping_fallback"), ("deep", "deep_failed"), ("overall", "overall_failed")]
)
def test_useless_answers_are_replaced_by_less_but_never_by_guesses(app_db, model, task, code):
    model.trouble = lambda request, number: "I would rather talk about the weather." if request.task == task else None
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover())
    assert status == "done"
    report = engine.report(run_id)
    assert code in {n["code"] for n in report.notices}
    assert report.problems
    if task == "deep":
        assert all(p.deep_failed and not p.sections and p.quotes for p in report.problems)
    if task == "overall":
        assert not report.summary and not report.overall
    engine.close()


def test_a_batch_that_cannot_be_read_is_split(app_db, model):
    """One text makes the model answer nonsense. The others in the same batch must not be lost."""
    model.trouble = lambda request, number: (
        "{}" if request.task == "extract" and "Fourteen clicks to chart a turn" in request.user else None
    )
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover())
    assert status == "done"
    with Db(run_dir(run_id) / "run.db") as db:
        assert db.value("SELECT COUNT(*) FROM docs WHERE label='!'") == 1
        assert db.value("SELECT COUNT(*) FROM docs WHERE label='P'") == 62
    slow = next(p for p in engine.report(run_id).problems if TITLES[p.title] == "slow")
    assert slow.mentions == gold("slow")["mentions"] - 1
    engine.close()


def test_missing_labels_are_asked_for_again(app_db, model):
    def forget(request, answer):
        if request.task == "extract" and "previous answer was rejected" not in request.user:
            answer["labels"].pop()
        return answer

    model.change = forget
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover())
    assert status == "done"
    assert all(p.authors == gold(TITLES[p.title])["authors"] for p in engine.report(run_id).problems)
    engine.close()


def test_a_member_in_the_wrong_group_is_moved(app_db, model):
    """The grouping puts two problems together. The second look takes them apart again."""

    def merge(request, answer):
        if request.task == "group" and not request.context["known"]:
            by_title = {TITLES[p["title"]]: p for p in answer["problems"]}
            by_title["overtime"]["groups"] += by_title["phone"]["groups"][:1]
            by_title["phone"]["groups"] = by_title["phone"]["groups"][1:] or by_title["phone"]["groups"]
        return answer

    model.change = merge
    engine = start_engine(app_db, model)
    run_id, status = run(engine, discover())
    assert status == "done"
    report = engine.report(run_id)
    found = {TITLES[p.title]: p.authors for p in report.problems}
    assert found["overtime"] == gold("overtime")["authors"]
    assert next(q for q in report.qa if q.id == "members").values["moved"] >= 1
    engine.close()


# Cleaning up -------------------------------------------------------------------------------------------------


def test_delete_removes_everything_but_the_cost(paid):
    run_id, _ = run(paid, file_request(paid.dataset))
    cost = spent(paid, run_id)
    assert paid.app.value("SELECT COUNT(*) FROM llm_cache") > 0
    assert paid.delete(run_id)
    assert not run_dir(run_id).exists()
    assert paid.app.value("SELECT COUNT(*) FROM llm_cache") == 0
    assert paid.status(run_id) == "" and paid.report(run_id) is None
    # What was paid stays in the books. The user's own files stay too.
    assert spent(paid, run_id) == cost > 0
    assert paid.app.value("SELECT COUNT(*) FROM datasets") == 1

    demo, _ = run(paid, discover())
    paid.delete(demo)
    assert paid.app.value("SELECT COUNT(*) FROM datasets") == 1


def test_texts_without_a_problem_are_not_kept(engine):
    run_id, _ = run(engine, discover())
    with Db(run_dir(run_id) / "run.db") as db:
        assert db.value("SELECT COUNT(*) FROM docs WHERE body IS NOT NULL AND label NOT IN ('P','C')") == 0
        assert db.value("SELECT COUNT(*) FROM docs WHERE body IS NOT NULL") > 60

    settings = load_settings(engine.app)
    settings.keep_texts = True
    save_settings(engine.app, settings)
    run_id, _ = run(engine, discover())
    with Db(run_dir(run_id) / "run.db") as db:
        assert db.value("SELECT COUNT(*) FROM docs WHERE body IS NOT NULL AND label='X'") > 0


def test_no_names_from_reddit_are_stored(paid):
    run_id, _ = run(paid, file_request(paid.dataset))
    for path in run_dir(run_id).parent.parent.rglob("*.db"):
        with sqlite3.connect(path) as con:
            for line in con.iterdump():
                assert "file_a1" not in line, path
    assert "file_a" not in json.dumps(paid.report(run_id).model_dump())
