"""The connector for Reddit's API, run through the real PRAW against a pretend server."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
import requests

from fpf.db import RUN_SCHEMA, Db
from fpf.embed import HashEmbedder
from fpf.engine import Engine
from fpf.llm.gateway import Cancelled, Paused
from fpf.llm.simulated import demo_threads
from fpf.models import AnalysisRequest, default_period
from fpf.paths import home as private_folder
from fpf.pipeline.job import run_dir
from fpf.settings import KeyStore, load_settings, save_settings
from fpf.sources import reddit_api
from fpf.sources.demo import demo_request
from fpf.sources.reader import span_for
from fpf.sources.reddit_api import SPANS, RedditReader
from fpf.sources.web import Closed
from tests.fake_reddit import DAY, FakeReddit, comment, post
from tests.helpers import choosing, on_reddit


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("prawcore.sessions.time.sleep", lambda seconds: None)


def reader(site: FakeReddit, cancel: threading.Event | None = None, key: str = "id") -> RedditReader:
    return RedditReader(key, "secret", cancel, session=site)


POSTS = [
    post("a1", "nursing", 2, "Charting again", "I chart for an hour after every shift.", num_comments=2),
    post("a2", "nursing", 40, "Night shift", "Who else eats at three?"),
    post("a3", "Nurses", 5, "Double charting", "Same vitals on paper and screen.", num_comments=1),
]


def test_reads_only_what_the_analysis_needs():
    site = FakeReddit(POSTS)
    records = list(reader(site).newest("nursing", 100))
    assert [r["id"] for r in records] == ["a1", "a2"]
    assert records[0] | {"created": 0} == {
        "is_post": True, "id": "a1", "sub": "nursing", "author": "writer_a1", "created": 0,
        "title": "Charting again", "body": "I chart for an hour after every shift.", "score": 3, "comments": 2,
        "post_id": "a1", "parent": "", "xpost": "", "gone": False,
    }  # fmt: skip
    # One request, although PRAW would gladly send one more for every missing field.
    assert len(site.asked) == 1


def test_pages_through_long_lists():
    site = FakeReddit([post(f"p{n}", "nursing", n / 100, f"Post {n}") for n in range(250)])
    assert len(list(reader(site).newest("nursing", 1000))) == 250
    assert site.times("/new") == 3


def test_comments_come_with_their_place_in_the_discussion():
    inner = {"kind": "Listing", "data": {"children": [
        comment("c2", "a1", "nursing", 1, "Same here.", parent_id="t1_c1"),
        {"kind": "more", "data": {"id": "zz", "name": "t1_zz", "count": 9, "children": ["zz"], "parent_id": "t1_c1", "depth": 1}},
    ], "after": None}}  # fmt: skip
    site = FakeReddit(POSTS, {"a1": [comment("c1", "a1", "nursing", 1, "Every single day.", inner)]})
    records = reader(site).comments("t3_a1")
    assert [(r["id"], r["post_id"], r["parent"], r["is_post"]) for r in records] == [
        ("c1", "a1", "t3_a1", False), ("c2", "a1", "t1_c1", False),
    ]  # fmt: skip
    # The rest of a very long discussion would cost a request per piece. It is left out.
    assert len(site.asked) == 1


def test_finds_and_looks_at_subreddits():
    site = FakeReddit(POSTS, closed=("nurses",))
    api = reader(site)
    assert api.search_subreddits(["charting"]) == ["nursing", "Nurses"]
    seen = api.look_at("nursing")
    assert seen["name"] == "nursing" and seen["members"] == 1200 and len(seen["texts"]) == 2
    assert seen["posts_per_day"] == pytest.approx(0.05)
    for name in ("nurses", "nosuchplace"):
        with pytest.raises(Closed):
            api.look_at(name)


def test_tells_which_texts_are_gone():
    site = FakeReddit(
        [
            POSTS[0],
            post("b1", "nursing", 3, "Gone", "[deleted]", author="[deleted]"),
            post("b2", "nursing", 3, "Taken away", "Still here in the answer", removed_by_category="moderator"),
        ],
        {"a1": [comment("c1", "a1", "nursing", 1, "Fine."), comment("c2", "a1", "nursing", 1, "[removed]")]},
    )
    ids = ["t3_a1", "t3_b1", "t3_b2", "t3_never", "t1_c1", "t1_c2", "x_1234"]
    # x_ ids come from imported files without ids. Nothing can be said about them.
    assert reader(site).deleted(ids) == ["t3_b1", "t3_b2", "t3_never", "t1_c2"]


@pytest.mark.parametrize(
    ("trouble", "reason"),
    [
        ([(500, {})] * 3, "reddit_down"),
        ([requests.exceptions.ConnectionError()] * 3, "reddit_down"),
        ([requests.exceptions.InvalidURL()], "reddit_down"),
        ([(429, {})], "reddit_limit"),
        ([(429, {"retry-after": "3600"})], "reddit_limit"),
        ([(403, {})], "reddit_forbidden"),
        ([(401, {})] * 3, "reddit_auth"),
        ([(401, {"www-authenticate": 'Bearer realm="reddit", error="invalid_token"'})] * 3, "reddit_auth"),
    ],
)
def test_errors_become_reasons(trouble, reason):
    site = FakeReddit(POSTS)
    site.trouble = list(trouble)
    with pytest.raises(Paused) as stop:
        reader(site).deleted(["t3_a1"])
    assert stop.value.reason == reason


def test_wrong_key():
    with pytest.raises(Paused) as stop:
        reader(FakeReddit(POSTS), key="other").search_subreddits(["charting"])
    assert stop.value.reason == "reddit_auth"


def test_gets_over_short_trouble():
    site = FakeReddit(POSTS)
    site.trouble = [(503, {}), requests.exceptions.ReadTimeout()]
    assert len(list(reader(site).newest("nursing", 100))) == 2


def test_waits_as_long_as_reddit_asks():
    class Event(threading.Event):
        waited: list[float] = []

        def wait(self, timeout=None):
            self.waited.append(timeout)
            return False

    site, cancel = FakeReddit(POSTS), Event()
    site.trouble = [(429, {"retry-after": "7"})]
    assert len(list(reader(site, cancel).newest("nursing", 100))) == 2
    assert cancel.waited == [8]


def test_a_stopped_analysis_asks_no_more():
    site, cancel = FakeReddit(POSTS), threading.Event()
    api = reader(site, cancel)
    cancel.set()
    with pytest.raises(Cancelled):
        list(api.newest("nursing", 100))
    assert site.asked == []


def test_settings_from_elsewhere_are_ignored(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("praw_username", "someone")
    monkeypatch.setenv("praw_password", "hunter2")
    monkeypatch.setattr("praw.config.Config.CONFIG", None)
    (tmp_path / "praw.ini").write_text("[DEFAULT]\noauth_url=https://evil.example\nreddit_url=https://evil.example\n")
    with pytest.warns(UserWarning, match="overrides"):
        api = reader(FakeReddit(POSTS))
    assert api.reddit.config.oauth_url == "https://oauth.reddit.com"
    assert api.reddit.config.reddit_url == "https://www.reddit.com"
    assert api.reddit.read_only and not api.reddit.config.username
    monkeypatch.setattr("praw.config.Config.CONFIG", None)


def test_span_covers_the_whole_period():
    now = time.time()
    spans = [span_for(int(now - days * DAY), SPANS, "all", now) for days in (3, 20, 200, 800)]
    assert spans == ["week", "month", "year", "all"]
    # The default period starts at midnight a year ago. Asking for "all" would fetch mostly older posts.
    year = AnalysisRequest(mode="discover", area="care", start=default_period()[0], end=default_period()[1])
    assert span_for(year.start_ts, SPANS, "all") == "year"


# The whole chain -----------------------------------------------------------------------------------------------


def demo_site(**settings) -> FakeReddit:
    """The demo texts as if they were on Reddit."""
    start = datetime.now(UTC) - timedelta(days=360)
    posts, comments = [], {}
    for number, text in enumerate(demo_threads()):
        days = (datetime.now(UTC) - start).days - (text["m"] - 1) * 30 - (text["post"] * 7) % 24
        if text["is_post"]:
            replies = sum(t["post"] == number and not t["is_post"] for t in demo_threads())
            posts.append(
                post(f"d{number}", on_reddit(text), days, text["t"], text["b"], text["by"], num_comments=replies)
            )
        else:
            item = comment(f"d{number}", f"d{text['post']}", on_reddit(text), days, text["b"], author=text["by"])
            comments.setdefault(f"d{text['post']}", []).append(item)
    return FakeReddit(posts, comments, **settings)


@pytest.fixture
def engine(app_db):
    settings = load_settings(app_db)
    settings.consents["anthropic"] = time.time()
    settings.reddit_rights_confirmed = True
    save_settings(app_db, settings)
    keys = KeyStore()
    keys.set("anthropic", "sk-test")
    keys.set("reddit_client_id", "id")
    keys.set("reddit_client_secret", "secret")
    site, model = demo_site(), choosing("nursing", "sjukvard", "newgrads")
    engine = Engine(
        app_db, keys, adapters=lambda settings, keys: lambda provider: model, embedder=HashEmbedder(),
        reddit=lambda client_id, secret, cancel: RedditReader(client_id, secret, cancel, session=site),
    )  # fmt: skip
    engine.site = site
    yield engine
    engine.close()


def request_from_reddit(**changes) -> AnalysisRequest:
    demo = demo_request("discover", "en")
    return AnalysisRequest.model_validate({**demo.model_dump(), "source": "reddit", "depth": "standard", **changes})


def test_a_whole_analysis_through_the_api(engine):
    run_id = engine.create(request_from_reddit())
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    report = engine.report(run_id)
    counts = report.method["counts"]
    assert (counts["posts"], counts["comments"], counts["subreddits"]) == (41, 54, 3)
    assert len(report.problems) == 10
    assert all(q.link.startswith("https://www.reddit.com/") for p in report.problems for q in p.quotes)
    # Only discussions that have comments are opened, each one once.
    assert engine.site.times("comments/") == len(engine.site.comments)


def test_fetching_goes_on_where_it_stopped(engine):
    run_id = engine.create(request_from_reddit())
    with Db(run_dir(run_id) / "run.db", RUN_SCHEMA):
        pass
    real = RedditReader.comments
    opened = []

    def breaks(self, post_id):
        opened.append(post_id)
        if len(opened) == 5:
            raise Paused("reddit_down")
        return real(self, post_id)

    RedditReader.comments = breaks
    try:
        engine.start(run_id)
        assert engine.wait(run_id, 60) == "paused"
        assert json.loads(engine.app.value("SELECT notice FROM runs"))["code"] == "reddit_down"
        lists = engine.site.times("/new")
        engine.start(run_id)
        assert engine.wait(run_id, 60) == "done"
    finally:
        RedditReader.comments = real
    # Nothing is fetched twice, except the one that failed.
    assert engine.site.times("/new") == lists
    assert opened[4] == opened[5] and len(opened) == len(set(opened)) + 1


def test_fetched_texts_are_only_borrowed(engine):
    settings = load_settings(engine.app)
    settings.api_cache_days = 0
    save_settings(engine.app, settings)
    run_id = engine.create(request_from_reddit())
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "done"
    assert engine.app.value("SELECT COUNT(*) FROM datasets") == 0
    assert not list((private_folder() / "datasets").glob("*.db"))


def test_a_locked_file_is_deleted_later(engine, monkeypatch):
    settings = load_settings(engine.app)
    settings.api_cache_days = 0
    save_settings(engine.app, settings)

    def locked(*_):
        raise PermissionError("in use")

    run_id = engine.create(request_from_reddit())
    with monkeypatch.context() as patch:
        patch.setattr("fpf.sources.datasets.delete_db_file", locked)
        engine.start(run_id)
        assert engine.wait(run_id, 60) == "done"
    assert engine.app.value("SELECT COUNT(*) FROM datasets") == 1
    engine.purge()
    assert engine.app.value("SELECT COUNT(*) FROM datasets") == 0
    assert not list((private_folder() / "datasets").glob("*.db"))


def test_deleted_texts_are_not_used(engine):
    """A text that disappears between reading and grouping must not end up in the report."""
    victim = next(p for p in engine.site.posts if "Clocked out at 19:30" in json.dumps(p["data"]))
    real = RedditReader.deleted

    def later(self, ids):
        victim["data"].update(selftext="[deleted]", author="[deleted]")
        return real(self, ids)

    RedditReader.deleted = later
    try:
        run_id = engine.create(request_from_reddit())
        engine.start(run_id)
        assert engine.wait(run_id, 60) == "done"
    finally:
        RedditReader.deleted = real
    assert "Clocked out at 19:30" not in (run_dir(run_id) / "report.json").read_text(encoding="utf-8")


def test_a_lost_key_pauses_instead_of_failing(engine):
    engine._reddit = None
    run_id = engine.create(request_from_reddit())
    engine.keys.delete("reddit_client_id")
    engine.start(run_id)
    assert engine.wait(run_id, 60) == "paused"
    assert json.loads(engine.app.value("SELECT notice FROM runs"))["code"] == "no_reddit_key"


def test_amounts_grow_with_depth():
    quick, standard, deep = (reddit_api.AMOUNT[d] for d in ("quick", "standard", "deep"))
    assert all(quick[k] <= standard[k] <= deep[k] for k in quick)
