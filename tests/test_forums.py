"""Several open sources in one analysis: which are chosen, how they are read, and what happens when one fails."""

from __future__ import annotations

import json
from collections import Counter
from types import SimpleNamespace

import httpx
import pytest

from rpf.db import DATASET_SCHEMA, Db
from rpf.embed import HashEmbedder
from rpf.engine import missing_for
from rpf.models import AnalysisRequest
from rpf.paths import home as private_folder
from rpf.pipeline import detect
from rpf.pipeline.job import Job, run_dir
from rpf.settings import KeyStore, load_settings, save_settings
from rpf.sources import forums, places
from rpf.sources.demo import demo_request
from rpf.sources.reader import Need
from tests.fake_forums import Internet
from tests.helpers import (
    FORUM,
    HN,
    LEMMY,
    Model,
    choosing,
    demo_internet,
    forum_request,
    notice,
    ready_for_files,
    run,
    start_engine,
)  # fmt: skip


@pytest.fixture
def ready(app_db):
    ready_for_files(app_db)
    return app_db


@pytest.fixture
def begin(ready):
    """Start an engine that reads the pretend internet."""
    engines = []

    def begin(model: Model, net: Internet):
        engines.append(start_engine(ready, model, web=net.web))
        return engines[-1]

    yield begin
    for engine in engines:
        engine.close()


def test_a_whole_analysis_without_reddit(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY, HN), net)
    run_id, status = run(engine, forum_request(include_subs=[FORUM]))
    assert status == "done", notice(engine, run_id)
    report = engine.report(run_id)
    counts = report.method["counts"]
    # Everything in the demo, and three polite answers to each of the six stories on Hacker News.
    assert (counts["posts"], counts["comments"], counts["subreddits"]) == (41, 54 + 18, 3)
    assert len(report.problems) == 10 and not report.notices
    # Every quote leads to the text it comes from.
    addresses = {q.sub: q.link for p in report.problems for q in p.quotes}
    assert addresses[LEMMY].startswith("https://lemmy.world/") and addresses[FORUM].startswith(f"https://{FORUM}/t/")
    assert addresses[HN].startswith(f"https://{HN}/item?id=")
    # Only the forums that were chosen are read, and every discussion is opened once.
    assert {s["name"] for s in report.method["subreddits"]} == {LEMMY, FORUM, HN}
    opened = [str(r.url) for r in net.asked if "/t/" in r.url.path or "comment/list" in r.url.path]
    assert len(opened) == len(set(opened)) and net.times("gardening") == net.times("forum.manager.io") == 0
    assert net.times("reddit") == 0


def test_nothing_about_people_is_kept_or_sent(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    secret = "Ask my friend Wilhelmina about the ward"
    run_id, status = run(engine, forum_request(include_subs=[FORUM], focus=secret))
    assert status == "done"
    sent = " ".join(f"{r.url} {dict(r.headers)}" for r in net.asked)
    assert "Wilhelmina" not in sent and "writer_" not in sent
    for path in [run_dir(run_id) / "report.json", *private_folder().rglob("*.db")]:
        assert b"writer_" not in path.read_bytes()


def test_the_plan_may_only_choose_from_what_is_on_offer(begin):
    net = demo_internet()
    model = choosing(LEMMY, "forum.invented.org", "gardening@lemmy.world", "nursing")
    seen = []
    model.trouble = lambda request, number: seen.append(request) if request.task == "plan" else None
    engine = begin(model, net)
    run_id, status = run(engine, forum_request())
    assert status == "done"
    offered = seen[0].context["available"]
    assert {LEMMY, "gardening@lemmy.world", HN, "github.com", "forum.manager.io"} <= {f["name"] for f in offered}
    # One was made up and one is a subreddit, although Reddit is not open. The user need not hear about that.
    assert net.times("forum.invented.org") == 0 and not engine.report(run_id).notices
    names = {s["name"] for s in engine.report(run_id).method["subreddits"]}
    assert LEMMY in names and "nursing" not in names


@pytest.mark.parametrize(
    ("changes", "sources", "english"),
    [
        ({}, ["lemmy", "discourse"], True),
        # Reddit has forums in other languages, and so may a forum that the user names.
        ({}, ["lemmy", "reddit"], False), ({"include_subs": [FORUM]}, ["lemmy"], False),
        ({"language": "en", "include_subs": [FORUM]}, ["lemmy", "reddit"], True), ({"language": "sv"}, ["reddit"], False),
        ({"language": "en"}, [], True), ({}, [], False),
    ],
)  # fmt: skip
def test_when_everything_is_in_english(changes, sources, english):
    job = SimpleNamespace(request=forum_request(**changes), sources=sources)
    assert Job.english.fget(job) is english


def test_only_the_users_own_forums(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    run_id, status = run(engine, forum_request(sub_mode="manual", include_subs=[FORUM]))
    assert status == "done"
    assert [s["name"] for s in engine.report(run_id).method["subreddits"]] == [FORUM]
    assert {r.url.host for r in net.asked} == {FORUM}


def test_only_the_users_own_sources(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    _, status = run(engine, forum_request(sources=["lemmy"]))
    assert status == "done" and {r.url.host for r in net.asked} == {"lemmy.world"}


def test_one_silent_site_does_not_stop_the_others(begin):
    net = demo_internet()
    del net.sites["lemmy.world"]
    engine = begin(choosing(), net)
    run_id, status = run(engine, forum_request(include_subs=[FORUM, LEMMY]))
    assert status == "done"
    report = engine.report(run_id)
    assert report.notices[0] == {"code": "sources_failed", "sources": [{"name": "lemmy.world", "reason": "down"}]}
    assert report.method["counts"]["posts"] == 10


def test_a_site_that_falls_silent_while_it_is_read(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY, HN), net)
    lemmy = net.sites["lemmy.world"]
    real = lemmy.answer

    def breaks(path, ask):
        if "comment/list" in path and net.times("comment/list") > 3:
            raise httpx.ConnectError("gone")
        return real(path, ask)

    lemmy.answer = breaks
    run_id, status = run(engine, forum_request(include_subs=[FORUM]))
    assert status == "done"
    report = engine.report(run_id)
    assert report.notices[0]["sources"] == [{"name": "lemmy.world", "reason": "down"}]
    # What had come in before is used: all the first posts.
    assert report.method["counts"]["posts"] == 41 and report.method["counts"]["comments"] < 54 + 18


def fall_silent(net: Internet, *hosts: str) -> None:
    """These sites stop answering when three discussions have been opened on each."""
    for host in hosts:

        def limited(path, ask, real=net.sites[host].answer, left=[3]):  # noqa: B006
            if "/t/" in path or "comment/list" in path:
                left[0] -= 1
                if left[0] < 0:
                    raise httpx.ReadTimeout("slow")
            return real(path, ask)

        net.sites[host].answer = limited


def switch_off(app, *sources: str) -> None:
    settings = load_settings(app)
    settings.sources_off = list(sources)
    save_settings(app, settings)


def test_when_every_site_is_silent_the_analysis_waits_and_goes_on_where_it_stopped(begin):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    fall_silent(net, "lemmy.world", FORUM)
    run_id, status = run(engine, forum_request(include_subs=[FORUM], sources=["lemmy", "discourse"]))
    assert status == "paused" and notice(engine, run_id)["code"] == "sources_down"
    lists = {str(r.url) for r in net.asked if r.url.path.endswith(("post/list", "latest.json", "top.json"))}

    fresh = demo_internet()
    net.sites, net.asked = fresh.sites, []
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    again = [str(r.url) for r in net.asked]
    # The lists are not fetched again, and neither are the three discussions that had been opened on each site.
    assert len(lists) == 4 and not lists & set(again) and len(again) == len(set(again))
    report = engine.report(run_id)
    assert report.method["counts"]["posts"] == 35 and not report.notices


def test_a_forum_that_says_no_is_named_and_left_alone(begin):
    net = demo_internet()
    net.sites[FORUM].terms = "<p>You may not automate access to the forum.</p>"
    engine = begin(choosing(LEMMY), net)
    run_id, status = run(engine, forum_request(include_subs=[FORUM, "missing@lemmy.world", "nursing"]))
    assert status == "done"
    assert engine.report(run_id).notices == [
        {"code": "places_closed", "places": [
            {"name": FORUM, "reason": "terms"}, {"name": "missing@lemmy.world", "reason": "missing"},
            {"name": "nursing", "reason": "no_reddit"},
        ]}
    ]  # fmt: skip
    assert net.times(f"{FORUM}/latest") == 0


def test_when_every_chosen_forum_says_no(begin):
    net = demo_internet()
    net.sites[FORUM].robots = "User-agent: *\nDisallow: /"
    engine = begin(choosing(), net)
    run_id, status = run(engine, forum_request(sub_mode="manual", include_subs=[FORUM]))
    assert status == "paused" and notice(engine, run_id)["code"] == "no_subreddits"


def test_a_source_can_be_switched_off(begin, ready):
    switch_off(ready, "hackernews", "github")
    net = demo_internet()
    _, status = run(begin(choosing(LEMMY), net), forum_request())
    assert status == "done" and {r.url.host for r in net.asked} == {"lemmy.world"}


def test_a_source_can_be_switched_off_while_the_analysis_waits(begin, ready):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    fall_silent(net, "lemmy.world", FORUM)
    run_id, status = run(engine, forum_request(include_subs=[FORUM], sources=["lemmy", "discourse"]))
    assert status == "paused"
    net.sites, net.asked = demo_internet().sites, []

    switch_off(ready, "lemmy", "discourse")
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "paused" and notice(engine, run_id)["code"] == "no_sources"
    assert not net.asked
    switch_off(ready, "lemmy")
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done" and {r.url.host for r in net.asked} == {FORUM}
    report = engine.report(run_id)
    assert report.notices == [{"code": "places_closed", "places": [{"name": LEMMY, "reason": "source_off"}]}]
    # What had come in before is used.
    assert all(s["read"] for s in report.method["subreddits"])


def test_other_sources_do_not_help_when_no_chosen_forum_is_in_them(begin, ready):
    net = demo_internet()
    engine = begin(choosing(LEMMY), net)
    fall_silent(net, "lemmy.world")
    del net.sites["hn.algolia.com"]
    run_id, status = run(engine, forum_request())
    assert status == "paused" and notice(engine, run_id)["code"] == "sources_down"
    switch_off(ready, "lemmy", "hackernews")
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "paused" and notice(engine, run_id)["code"] == "no_sources"


def test_what_must_be_arranged_first(ready):
    keys = KeyStore()
    english = forum_request()
    assert missing_for(ready, english, keys) == []
    # The open forums are in English. Swedish texts need Reddit, own forums or files.
    assert missing_for(ready, forum_request(language="sv"), keys) == ["forums_in_english"]
    assert missing_for(ready, forum_request(language="sv", include_subs=[FORUM]), keys) == []
    assert missing_for(ready, forum_request(sources=["reddit"]), keys) == ["no_reddit_key", "reddit_rights"]
    settings = load_settings(ready)
    settings.sources_off = [*places.SOURCES]
    save_settings(ready, settings)
    assert missing_for(ready, english, keys) == ["no_sources"]


def test_old_requests_still_work():
    old = {**demo_request("discover", "en").model_dump(mode="json"), "source": "reddit", "include_subs": ["r/nursing"]}
    del old["sources"]
    read = AnalysisRequest.model_validate_json(json.dumps(old))
    assert (read.source, read.sources, read.include_subs) == ("forums", ["reddit"], ["nursing"])


# How the reading is shared ------------------------------------------------------------------------------------


class Reading:
    """As much of a job as the sharing needs: texts on two sites, and what has been read so far."""

    def __init__(self, tmp_path, small: int, large: int, found: dict[str, tuple[int, int]]):
        from rpf.db import RUN_SCHEMA, Db

        self.run = Db(tmp_path / "run.db", RUN_SCHEMA)
        rows, hits, n = [], [], 0
        for place, size in (("a.example.org", small), ("b.example.org", large)):
            read, problems = found.get(place, (0, 0))
            for i in range(size):
                n += 1
                rows.append((n, f"d{n}", place, f"t{n}", int(i < read), "X" if i < read else None, 1.0 - n / 1e6))
                hits += [(n,)] if i < problems else []
        self.run.many(
            "INSERT INTO docs(n,id,dataset,kind,sub,author,created,post_id,parent_id,thread,picked,label,score) "
            "VALUES(?,?,'d',0,?,'',0,'p','',?,?,?,?)",
            rows,
        )
        self.run.many(
            "INSERT INTO mentions(n,kind,fit,statement,quote,data,holder,explicit) VALUES(?,'problem','core','','','{}','self',1)",
            hits,
        )

    def sites(self):
        return {"a.example.org": ["a.example.org"], "b.example.org": ["b.example.org"]}


def test_discussions_are_opened_evenly_over_the_forums_of_a_site(tmp_path):
    """The forums on one site share the calls. A quiet one leaves the rest of its share to the others."""
    sizes = {"busy@lemmy.world": 60, "calm@lemmy.world": 20, "quiet@lemmy.world": 3}
    rows = [(f"{place}/{n}", place, f"Weekend plans {n}", n % 7) for place, size in sizes.items() for n in range(size)]
    # Nobody has answered this one, so there is nothing more to read in it.
    rows.append(("lonely", "calm@lemmy.world", "Paper charting after the shift", 0))
    rows.append(("best", "calm@lemmy.world", "Paper charting after the shift, every day", 2))
    plan = SimpleNamespace(topic_phrases=["paper charting"], problem_phrases=["charting after the shift"])
    job = SimpleNamespace(plan=plan, embedder=HashEmbedder)
    need = Need("quick", 0, 2000, [], comments=True)
    with Db(tmp_path / "texts.db", DATASET_SCHEMA) as db:
        db.many(
            "INSERT INTO docs(id,sub,title,comments,kind,author,created,body,post_id,parent_id) "
            "VALUES(?,?,?,?,0,'',1000,'','','')",
            rows,
        )
        chosen = forums.best_discussions(job, db, list(sizes), need, 22)
    assert Counter(place for place, _ in chosen) == dict(zip(sizes, (10, 10, 2), strict=True))
    assert next(name for place, name in chosen if place.startswith("calm")) == "best"
    assert "lonely" not in dict(map(reversed, chosen))


def test_what_people_wrote_says_more_than_the_headline(tmp_path):
    """The search found comments about the question below a headline that says nothing about it."""
    site = "news.ycombinator.com"
    plan = SimpleNamespace(topic_phrases=["paper charting"], problem_phrases=["charting after the shift"])
    job = SimpleNamespace(plan=plan, embedder=HashEmbedder)
    heads = [(f"other{n}", site, f"Weekend plans {n}", 1000, 300) for n in range(20)]
    heads += [("merger", site, "Hospital chain buys its rival", 1000, 90), ("title", site, "Paper charting", 1000, 9)]
    comments = [("merger", f"The paper charting is left until after the shift, ward {n}") for n in range(4)]
    comments += [("other3", "My shift ended early so we went to the beach")]
    with Db(tmp_path / "texts.db", DATASET_SCHEMA) as db:
        db.many("INSERT INTO heads(id,sub,title,created,comments) VALUES(?,?,?,?,?)", heads)
        db.many(
            "INSERT INTO docs(id,sub,post_id,body,kind,author,created,title,parent_id) VALUES(?,?,?,?,1,'',1000,'','')",
            [(f"c{n}", site, story, body) for n, (story, body) in enumerate(comments)],
        )
        chosen = [name for _, name in forums.best_discussions(job, db, [site], Need("quick", 0, 2000, [], True), 2)]
    assert chosen == ["merger", "title"]


def test_a_large_forum_does_not_take_all_the_reading(tmp_path):
    job = Reading(tmp_path, small=300, large=5000, found={})
    numbers = detect._best(job, 200)
    small = sum(n <= 300 for n in numbers)
    assert len(numbers) == 200 and 98 <= small <= 102


def test_more_is_read_where_problems_are_found_but_every_site_gets_some(tmp_path):
    found = {"a.example.org": (100, 1), "b.example.org": (100, 60)}
    job = Reading(tmp_path, small=1000, large=1000, found=found)
    numbers = detect._best(job, 200)
    first = sum(n <= 1000 for n in numbers)
    assert 30 <= first < 60 and len(numbers) == 200


def test_what_a_small_forum_does_not_need_goes_to_the_others(tmp_path):
    job = Reading(tmp_path, small=20, large=1000, found={})
    numbers = detect._best(job, 200)
    assert len(numbers) == 200 and sum(n <= 20 for n in numbers) == 20
