"""The open sources one at a time: addresses, good manners on the web, permission, and texts from each interface."""

from __future__ import annotations

import threading
import time
from email.utils import formatdate

import httpx
import pytest

from fpf.db import Db
from fpf.i18n import LANGS
from fpf.llm.gateway import Cancelled
from fpf.sources import markup, permission, places
from fpf.sources import web as web_module
from fpf.sources.discourse import Discourse
from fpf.sources.github import GitHub
from fpf.sources.hacker_news import HackerNews
from fpf.sources.lemmy import Lemmy
from fpf.sources.reader import Need, per_day, seconds, span_for
from fpf.sources.web import Closed, Down
from tests import fake_forums as fake
from tests.fake_forums import DAY, Internet, Text

HN = places.HACKER_NEWS


def need(days: float = 365, queries=(), depth: str = "quick", **more) -> Need:
    now = int(time.time())
    return Need(depth, int(now - days * DAY), now, list(queries), **more)


# Names and addresses -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "place", "source", "label"),
    [
        ("nursing", "nursing", "reddit", "r/nursing"),
        ("/r/nursing/", "nursing", "reddit", "r/nursing"),
        ("https://old.reddit.com/r/Nurses/comments/abc/x/", "Nurses", "reddit", "r/Nurses"),
        ("autism@lemmy.world", "autism@lemmy.world", "lemmy", "autism@lemmy.world"),
        ("!autism@Lemmy.World", "autism@lemmy.world", "lemmy", "autism@lemmy.world"),
        ("https://lemmy.world/c/autism", "autism@lemmy.world", "lemmy", "autism@lemmy.world"),
        ("lemmy.world/c/autism@lemmy.ca/", "autism@lemmy.ca", "lemmy", "autism@lemmy.ca"),
        ("Hacker News", HN, "hackernews", "Hacker News"),
        ("https://news.ycombinator.com/item?id=1", HN, "hackernews", "Hacker News"),
        ("github.com", "github.com", "github", "GitHub"),
        ("owner/name", "github.com/owner/name", "github", "github.com/owner/name"),
        ("https://github.com/owner/name/issues/3", "github.com/owner/name", "github", "github.com/owner/name"),
        ("https://forum.manager.io/t/slug/123", "forum.manager.io", "discourse", "forum.manager.io"),
        ("https://forum.manager.io/c/config/5", "forum.manager.io", "discourse", "forum.manager.io"),
        ("forum.manager.io/latest", "forum.manager.io", "discourse", "forum.manager.io"),
        ("www.ketogenicforums.com", "www.ketogenicforums.com", "discourse", "www.ketogenicforums.com"),
        ("https://example.org/forum/t/slug/3", "example.org/forum", "discourse", "example.org/forum"),
    ],
)
def test_a_place_can_be_written_in_many_ways(written, place, source, label):
    assert places.parse(written) == place
    assert places.source_of(place) == source and places.label(place) == label
    # The short name can be pasted back into the form.
    assert places.parse(places.label(place)) == place


@pytest.mark.parametrize(
    "written",
    ["", "a", "with space", "localhost:3000", "192.168.1.4", "nas.local", "http://10.0.0.1/x", "x@nas.local",
     "github.com/owner", "https://www.reddit.com/user/someone"],
)  # fmt: skip
def test_what_is_not_an_open_place_is_refused(written):
    assert places.parse(written) == ""


def test_several_places_in_one_field():
    text = "nursing, Hacker  News; autism@lemmy.world\nforum.manager.io"
    assert places.split(text) == ["nursing", HN, "autism@lemmy.world", "forum.manager.io"]


@pytest.mark.parametrize(
    ("written", "name"),
    [("nursing", "nursing"), ("r/nursing", "nursing"), ("https://www.reddit.com/r/nursing/new", "nursing"),
     # A name alone is a subreddit, also when a whole source is called the same.
     ("github", "github"), ("nursing@lemmy.world", "nursing@lemmy.world"),
     ("https://forum.manager.io/t/12", "forum.manager.io"), ("???", "")],
)  # fmt: skip
def test_names_of_forums_in_own_files(written, name):
    assert places.in_file(written) == name


def test_links_go_to_the_text_itself():
    assert places.link("nursing", "t3_a1", "t1_c1") == "https://www.reddit.com/r/nursing/comments/a1/_/c1/"
    assert places.link("nursing", "t3_a1", "t3_a1") == "https://www.reddit.com/r/nursing/comments/a1/"
    assert places.link(HN, f"{HN}/item?id=1", f"{HN}/item?id=2") == f"https://{HN}/item?id=2"
    assert places.link("nursing", "x_1", "x_1") == ""


def test_dates_and_periods():
    assert seconds("2026-05-01T10:20:30.123456Z") == seconds("2026-05-01T10:20:30") == 1777630830
    assert seconds(None) == seconds("yesterday") == 0
    now = int(time.time())
    assert per_day([now - DAY, now - 10 * DAY]) == pytest.approx(0.2) and per_day([]) == 0
    assert span_for(now - 30 * DAY, (("week", 8), ("month", 32)), "all") == "month"


# Good manners ------------------------------------------------------------------------------------------------

PAGE = "https://forum.manager.io/latest.json"


class Echo(fake.Site):
    def __init__(self, host: str, answer="{}"):
        self.host, self._answer = host, answer

    def answer(self, path, ask):
        return self._answer


def test_says_who_it_is_and_keeps_a_distance(monkeypatch):
    net = Internet(Echo("forum.manager.io"), Echo("lemmy.world"))
    web = net.web()
    web.json(PAGE)
    web.json("https://lemmy.world/api/v3/post/list")
    assert net.waited == []
    web.json(PAGE)
    assert net.waited == [pytest.approx(web_module.DISTANCE, abs=0.3)]
    web.json(PAGE, lane="search")
    assert len(net.waited) == 1
    assert {r.headers["user-agent"] for r in net.asked} == {web_module.AGENT}
    assert web_module.AGENT.startswith("forum-problem-finder/")
    monkeypatch.setenv("FPF_USER_AGENT", "something-else/1.0")
    net.web().json(PAGE)
    assert net.asked[-1].headers["user-agent"] == "something-else/1.0"


@pytest.mark.parametrize(
    ("trouble", "waited"),
    [
        ([(503, {})], 2),
        ([httpx.ReadTimeout("slow")], 2),
        ([(429, {"retry-after": "7"})], 7),
        ([(429, {"retry-after": formatdate(time.time() + 3600, usegmt=True)})], None),
        ([(403, {"x-github-request-id": "x"})], 60),
        ([(403, {"x-github-request-id": "x", "x-ratelimit-remaining": "0", "x-ratelimit-reset": "soon"})], 60),
    ],
)
def test_waits_as_long_as_a_site_asks_and_no_longer_than_that_makes_sense(trouble, waited):
    net = Internet(Echo("forum.manager.io"))
    net.trouble["forum.manager.io"] = trouble
    if waited is None:
        with pytest.raises(Down) as stop:
            net.web().json(PAGE)
        assert stop.value.reason == "limit" and len(net.asked) == 1
    else:
        assert net.web().json(PAGE) == {}
        assert net.waited[0] == waited and len(net.asked) == 2


def test_waits_until_the_count_starts_again_on_github():
    net = Internet(Echo("api.github.com"))
    headers = {"x-github-request-id": "x", "x-ratelimit-remaining": "0"}
    net.trouble["api.github.com"] = [(403, {**headers, "x-ratelimit-reset": str(int(time.time()) + 40)})]
    net.web().json("https://api.github.com/x")
    assert net.waited[0] == pytest.approx(41, abs=2)
    net.trouble["api.github.com"] = [(403, {**headers, "x-ratelimit-reset": str(int(time.time()) + 3000)})]
    with pytest.raises(Down):
        net.web().json("https://api.github.com/x")


def test_gives_up_after_four_tries():
    net = Internet()
    with pytest.raises(Down) as stop:
        net.web().json(PAGE)
    assert stop.value.reason == "down" and len(net.asked) == 4 and net.waited[::2] == [2, 6, 18]


@pytest.mark.parametrize(
    ("status", "reason"), [(401, "key"), (403, "closed"), (404, "missing"), (410, "missing"), (451, "closed")]
)
def test_a_no_is_a_no(status, reason):
    net = Internet(Echo("forum.manager.io"))
    net.trouble["forum.manager.io"] = [(status, {})]
    with pytest.raises(Closed) as stop:
        net.web().json(PAGE)
    assert stop.value.reason == reason and len(net.asked) == 1


def test_a_page_where_data_should_be_is_not_read(monkeypatch):
    net = Internet(Echo("forum.manager.io", "<html>Are you a robot?</html>"))
    with pytest.raises(Closed) as stop:
        net.web().json(PAGE)
    assert stop.value.reason == "not_data"
    monkeypatch.setattr(web_module, "LARGEST_ANSWER", 10)
    with pytest.raises(Closed) as stop:
        net.web().text(PAGE)
    assert stop.value.reason == "too_large"


@pytest.mark.parametrize("target", ["http://forum.manager.io/x", "https://localhost/x", "https://10.0.0.1/x"])
def test_never_leaves_the_open_web(target):
    net = Internet(Echo("forum.manager.io", httpx.Response(302, headers={"location": target})))
    for address in (target, PAGE):
        with pytest.raises(Closed) as stop:
            net.web().text(address)
        assert stop.value.reason == "address"
    assert [str(r.url) for r in net.asked] == [PAGE]


def test_a_stopped_analysis_asks_nothing_more():
    net, cancel = Internet(Echo("forum.manager.io")), threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        net.web(cancel).json(PAGE)
    assert net.asked == []
    with pytest.raises(Cancelled):
        web_module.Web(cancel)._really_wait(60)


# Permission --------------------------------------------------------------------------------------------------

PATHS = ("/latest.json", "/t/1.json")


@pytest.mark.parametrize(
    ("robots", "reason"),
    [
        ("", ""),
        (fake.OPEN, ""),
        ("User-agent: *\nDisallow: /", "robots"),
        ("User-agent: *\nDisallow: /t/*.json$", "robots"),
        # The longest rule decides.
        ("User-agent: *\nDisallow: /\nAllow: /latest\nAllow: /t/", ""),
        # Programs that collect texts to train models are something else.
        ("User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n\nUser-agent: *\nDisallow: /search", ""),
        ("User-agent: GPTBot\nUser-agent: ChatGPT-User\nDisallow: /", "no_ai"),
        ("User-agent: Forum-Problem-Finder\nDisallow: /\n\nUser-agent: *\nAllow: /", "robots"),
        ("User-agent: *\nContent-Signal: search=yes,ai-train=no\nAllow: /", ""),
        ("User-agent: *\nContent-Signal: search=yes, ai-input=no\nAllow: /", "no_ai"),
        ("User-agent: *\nContent-Signal: search=yes,ai-train=no,use=reference\nAllow: /", "no_ai"),
    ],
)
def test_robots_txt(robots, reason):
    assert permission.judge_robots(robots, PATHS) == reason


@pytest.mark.parametrize(
    ("terms", "reason"),
    [
        ("Be kind. Contributions are licensed under CC BY-NC-SA 3.0.", ""),
        ("You may not automate access to the forum, or monitor the forum, such as with a web crawler.", "terms"),
        ("You may not use the forum to break the law. We use automated means to review posts.", ""),
        ("The following is prohibited: spam; harassment; using robots, spiders or scrapers.", "terms"),
        ("You agree not to do any of this: post spam. Harvest data. Impersonate others.", "terms"),
        ("Use of AI agents in any form to reach any part of the site is expressly forbidden.", "terms"),
        ("Text and data mining is not allowed without our written permission.", "terms"),
        ("We love robots. Post pictures of yours in the workshop category!", ""),
    ],
)
def test_terms(terms, reason):
    assert permission.judge_terms(terms) == reason


@pytest.fixture
def app(app_db) -> Db:
    return app_db


def test_permission_is_asked_once_a_week(app, monkeypatch):
    site = fake.Discourse("forum.manager.io", [])
    net = Internet(site)
    assert permission.check(app, net.web(), site.host, PATHS, "/tos") == ""
    site.robots = "User-agent: *\nDisallow: /"
    assert permission.check(app, net.web(), site.host, PATHS, "/tos") == ""
    assert len(net.asked) == 2
    later = time.time() + 8 * DAY
    monkeypatch.setattr(permission.time, "time", lambda: later)
    assert permission.check(app, net.web(), site.host, PATHS, "/tos") == "robots"


def test_silence_is_not_a_yes(app):
    net = Internet()
    with pytest.raises(Down):
        permission.check(app, net.web(), "forum.manager.io", PATHS)
    # A page that says no to us is a no. A missing one forbids nothing.
    site = fake.Discourse("forum.manager.io", [])
    net = Internet(site)
    net.trouble[site.host] = [(403, {})]
    assert permission.check(app, net.web(), site.host, PATHS) == "closed"
    app.execute("DELETE FROM kv")
    net.trouble[site.host] = [(404, {}), (404, {})]
    assert permission.check(app, net.web(), site.host, PATHS, "/tos") == ""


SWEDISH = (
    """<p>När du öppnar ett konto godkänner du de här villkoren. Du ansvarar för det som händer med ditt konto, och
du får bara skriva sådant som du har rätt att dela med dig av.</p>"""
    * 6
)
A_LIST = "<p>Threads tagged tos. " + "Talks Blogs Jobs Events Portals Elixir News Resources Questions " * 20 + "</p>"


@pytest.mark.parametrize("terms", ["<p>Loading</p>", SWEDISH, A_LIST], ids=["nothing", "swedish", "a list"])
def test_terms_that_cannot_be_read_are_no_yes(app, terms):
    site = fake.Discourse("forum.manager.io", [], terms=terms)
    assert permission.check(app, Internet(site).web(), site.host, PATHS, "/tos") == "terms_unread"


def test_a_forum_in_a_folder_is_judged_by_its_own_paths(app):
    site = Echo("example.org")
    site.robots = "User-agent: *\nDisallow: /forum/t/"
    assert permission.check(app, Internet(site).web(), "example.org/forum", PATHS) == "robots"


def test_the_catalogue_is_complete():
    known = places.catalogue()
    assert tuple(known["sources"]) == places.SOURCES
    for source in known["sources"].values():
        assert source["name"] and source["link"].startswith("https://")
        assert set(source["allows"]) == {"collect", "store", "ai", "commercial"}
        assert set(source["allows"].values()) <= {"yes", "limits", "unclear", "no"}
        assert all(source["about"][lang] and source["note"][lang] for lang in LANGS)
    assert len(known["forums"]) >= 40
    for place, forum in known["forums"].items():
        assert places.parse(place) == place and places.source_of(place) == "discourse"
        assert forum["licence"].startswith("CC BY") and all(forum["about"][lang] for lang in LANGS)
    assert len(known["communities"]) >= 80
    for place, community in known["communities"].items():
        assert places.parse(place) == place and places.source_of(place) == "lemmy"
        assert all(community["about"][lang] for lang in LANGS)


# From markup to words ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("<p>I can&#x27;t <i>log in</i>.</p><p>Again.</p>", "I can't log in.\nAgain."),
        ("<aside class='quote'><blockquote>Yours</blockquote></aside><p>Mine</p>", "Mine"),
        ("<p>Try this:</p><pre><code>rm x</code></pre><p>It fails</p>", "Try this:\nIt fails"),
        ("<p>Ask <a class='mention' href='/u/ann'>@ann</a> or @bob_1.</p>", "Ask [user] or [user]."),
        ("<p>See <a href='https://x.org/u/ann'>https://x.org/u/ann</a></p>", "See [user]"),
        ("<p>Mail me@x.org or use @types/node</p>", "Mail me@x.org or use @types/node"),
        ("<p>One<br>two</p><img src=x><p>three", "One\ntwo\nthree"),
        ("<div class='lightbox-wrapper'><span class='filename'>a.png</span></div><p>Broken</p>", "Broken"),
        ("a < b and <script>alert(1)</script>c", "a < b and c"),
    ],
)
def test_html_becomes_the_writers_own_words(source, words):
    assert markup.from_html(source) == words


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("It fails.\n\n```\nTraceback\n```\nAlways.", "It fails.\n\nAlways."),
        ("<!-- Fill in the form -->\nIt fails", "It fails"),
        ("- [x] I have searched\n- [ ] Other\nIt fails", "It fails"),
        ("<details><summary>Log</summary>long</details>It fails", "It fails"),
        ("![shot](https://x.org/a.png) Look, [@ann](https://x.org/u/ann)", "Look, [user]"),
        ("The `save` button. Thanks @ann@lemmy.world!", "The save button. Thanks [user]!"),
        ("::: spoiler Why\nBecause\n:::", "Because"),
    ],
)
def test_markdown_becomes_the_writers_own_words(source, words):
    assert markup.from_markdown(source) == words


# Each source -------------------------------------------------------------------------------------------------


def ids(records) -> list[str]:
    return [r["id"].rpartition("/")[2] for r in records]


STORIES = [
    Text(1, "", "ann", 5, "A new record system for hospitals", answers=[
        Text(11, "Our record system logs me out every hour.\nI write it twice.", "bob", 4),
        Text(12, "Same here with the record system.", "cid", 3, above=11),
        Text(13, "Nice weather.", "dan", 3),
    ]),
    Text(2, "I'm a nurse & the record system is slow.", "eve", 9, "Ask HN: Slow record system?", answers=[
        Text(21, "Buy a faster system with a record warranty.", "fay", 8)]),
    Text(3, "", "gus", 5, "Ask HN: Who is hiring?", answers=[Text(31, "We build a record system.", "hal", 4)] * 3),
    Text(4, "", "ida", 900, "An old record system", answers=[Text(41, "The record system is old.", "jon", 4)] * 3),
]  # fmt: skip


def test_hacker_news():
    net = Internet(fake.HackerNews(STORIES))
    hn, wish = HackerNews(net.web()), need(queries=["the record system"])
    assert hn.look_at(HN, wish)["texts"][0].startswith("Our record system logs me out every hour.\nI write it twice.")
    # The common word is not searched for, and a text must hold two of the others.
    assert net.asked[0].url.params["query"] == net.asked[0].url.params["optionalWords"] == "record system"

    stories = list(hn.read(HN, "stories", "record system", wish))
    # The one with job ads, the old one and the one that nobody answered are left out.
    assert [r["id"] for r in stories] == [f"{HN}/item?id=1"]
    # Only a headline for somebody else's article, so it is not a text of its own.
    assert stories[0]["body"] is None and stories[0]["title"] == "A new record system for hospitals"

    found = {r["id"].partition("=")[2]: r for r in hn.read(HN, "comments", "record system", wish)}
    assert sorted(found) == ["1", "11", "12", "2", "21", "4", "41"]
    assert found["2"]["body"] == "I'm a nurse & the record system is slow."
    assert found["12"] | {"created": 0} == {
        "is_post": False, "id": f"{HN}/item?id=12", "sub": HN, "site": HN, "author": "cid", "created": 0, "title": "",
        "body": "Same here with the record system.", "score": None, "comments": None, "post_id": f"{HN}/item?id=1",
        "parent": f"{HN}/item?id=11", "xpost": "", "gone": False,
    }  # fmt: skip

    assert ids(hn.replies(HN, f"{HN}/item?id=1", wish)) == ["item?id=11", "item?id=12", "item?id=13"]
    assert hn.parts(HN, need(queries=["a", "b"], comments=False)) == [("stories", "a"), ("stories", "b")]
    assert hn.discussions(need(comments=False)) == 0


POSTS = [
    Text(1, "Every form is **long**. Thanks @ann@lemmy.world", "bob", 2, "Forms again", answers=[
        Text(11, "Same here.", "cid", 1), Text(12, "Me too.", "dan", 1, above=11),
        Text(13, "Gone", "eve", 1, more={"removed": True}),
    ]),
    Text(2, "", "fay", 30, "A link"),
    Text(3, "Taken away", "gus", 1, "Deleted", more={"deleted": True}),
    Text(4, "Old", "hal", 500, "Old"),
]  # fmt: skip


def test_lemmy(app):
    net = Internet(fake.Lemmy({"autism@lemmy.world": POSTS}))
    lemmy, wish = Lemmy(net.web(), app), need(days=100)
    seen = lemmy.look_at("autism@lemmy.world", wish)
    assert seen["texts"][0] == "Forms again\nEvery form is **long**. Thanks [user]"
    assert [ids(lemmy.read("autism@lemmy.world", kind, "", wish)) for kind, _ in lemmy.parts("", wish)] == [
        ["1", "2"]
    ] * 2
    assert net.asked[-2].url.params["sort"] == "TopSixMonths"

    answers = list(lemmy.replies("autism@lemmy.world", "lemmy.world/post/1", wish))
    assert [(r["id"], r["parent"]) for r in answers] == [
        ("lemmy.world/comment/11", "lemmy.world/post/1"), ("lemmy.world/comment/12", "lemmy.world/comment/11"),
    ]  # fmt: skip
    assert answers[0]["author"] == "https://lemmy.world/u/cid" and answers[0]["post_id"] == "lemmy.world/post/1"
    with pytest.raises(Closed) as stop:
        lemmy.look_at("nothing@lemmy.world", wish)
    assert stop.value.reason == "missing"


def test_lemmy_reads_page_after_page(app):
    many = [Text(n, "Text", days=n / 10, title=f"Post {n}") for n in range(1, 171)]
    net = Internet(fake.Lemmy({"busy@lemmy.world": many}))
    lemmy = Lemmy(net.web(), app)
    # Two pages when it must go fast, and no further back than the period.
    assert len(list(lemmy.read("busy@lemmy.world", "new", "", need()))) == 100
    assert len(list(lemmy.read("busy@lemmy.world", "new", "", need(depth="standard")))) == 170
    before = len(net.asked)
    assert len(list(lemmy.read("busy@lemmy.world", "new", "", need(days=2.95, depth="standard")))) == 29
    assert len(net.asked) == before + 1


def test_pinned_posts_say_nothing_about_the_pace_of_a_community(app):
    posts = [Text(n, "Text", days=n, title=f"Post {n}") for n in range(1, 11)]
    rules = Text(99, "Be kind.", days=900, title="Rules", more={"featured_community": True})
    lemmy = Lemmy(Internet(fake.Lemmy({"busy@lemmy.world": [rules, *posts]})).web(), app)
    seen = lemmy.look_at("busy@lemmy.world", need())
    assert seen["posts_per_day"] == 1.0 and len(seen["texts"]) == 10


def test_a_community_follows_the_rules_of_its_own_server(app):
    away = Echo("sopuli.xyz")
    away.robots = "User-agent: Claude-User\nDisallow: /"
    lemmy = Lemmy(Internet(fake.Lemmy({"work@sopuli.xyz": POSTS}), away).web(), app)
    assert lemmy.refusal("work@sopuli.xyz") == "no_ai" and lemmy.refusal("autism@lemmy.world") == ""
    with pytest.raises(Closed) as stop:
        lemmy.look_at("work@sopuli.xyz", need())
    assert stop.value.reason == "no_ai"


TOPICS = [
    Text(7, "The export takes an hour.", "ann", 3, "Slow export", answers=[
        Text(71, "For me too, @ann.", "bob", 2), Text(72, "Hidden", "cid", 2, more={"hidden": True}),
        Text(73, "Closed by the system", "system", 2, more={"post_type": 3}), Text(74, "I gave up.", "dan", 1, above=2),
    ]),
    Text(8, "Welcome!", "eve", 1, "Read this first", more={"pinned": True}),
    Text(9, "Old", "fay", 500, "Old"),
]  # fmt: skip


def test_discourse(app):
    place = "forum.manager.io"
    net = Internet(fake.Discourse(place, TOPICS))
    forum, wish = Discourse(net.web(), app), need()
    assert forum.look_at(place, wish)["texts"] == ["Slow export", "Old"]
    heads = [list(forum.read(place, kind, "", wish)) for kind, _ in forum.parts(place, wish)]
    # The lists hold titles only, so nothing counts as read before the discussion is opened.
    assert [(r["id"], r["body"], r["comments"]) for r in heads[0]] == [(f"{place}/t/7", None, 4)] and heads[0] == heads[
        1
    ]
    first, *answers = forum.replies(place, f"{place}/t/7", wish)
    assert (first["title"], first["body"], first["is_post"]) == ("Slow export", "The export takes an hour.", True)
    assert [(r["id"], r["body"], r["parent"]) for r in answers] == [
        (f"{place}/t/7/2", "For me too, [user].", f"{place}/t/7"), (f"{place}/t/7/5", "I gave up.", f"{place}/t/7/2"),
    ]  # fmt: skip
    # Never the search, which forums close to programs.
    assert net.times("/search") == 0


def test_a_discourse_forum_can_say_no(app):
    closed = fake.Discourse("forum.manager.io", TOPICS, terms="<p>You may not automate access to the forum.</p>")
    net = Internet(closed)
    with pytest.raises(Closed) as stop:
        Discourse(net.web(), app).look_at(closed.host, need())
    assert stop.value.reason == "terms" and net.times("latest") == 0


ISSUES = {
    "owner/tool": [
        Text(5, "### What happened\nIt **crashes** on save.", "ann", 3, "Crash on save", answers=[
            Text(51, "Same for me.", "bob", 2), Text(52, "Stale", "stale[bot]", 1),
            Text(53, "Built", "ci", 1, more={"user": {"login": "ci", "type": "Bot"}}),
        ]),
        Text(6, "", "eve", 4, "Save is slow"),
    ],
    "other/app": [Text(7, "Crash when I save a file", "fay", 9, "Crash")],
}  # fmt: skip


def test_github():
    net = Internet(fake.GitHub(ISSUES))
    hub, wish = GitHub(net.web()), need(queries=['"crash" save: NOT -label:bug'])
    seen = hub.look_at("github.com", wish)
    # Signs that the search reads as commands are taken away.
    assert net.asked[0].url.params["q"].startswith("crash save label bug in:title,body is:issue is:public created:")
    assert seen["texts"] == []
    found = list(hub.read("github.com", "search", "crash save", wish))
    assert [r["id"] for r in found] == ["github.com/owner/tool/issues/5", "github.com/other/app/issues/7"]
    # All of GitHub is one place, or every small project would be a forum of its own.
    assert {r["sub"] for r in found} == {"github.com"} and found[0]["comments"] == 3
    answers = list(hub.replies("github.com", found[0]["id"], wish))
    assert [r["id"] for r in answers] == ["github.com/owner/tool/issues/5#issuecomment-51"]
    assert answers[0]["post_id"] == answers[0]["parent"] == found[0]["id"]

    one = "github.com/owner/tool"
    assert hub.look_at(one, need())["texts"][0].startswith("Crash on save\n### What happened")
    assert hub.parts(one, wish)[:2] == [("top", ""), ("new", "")] and hub.parts("github.com", need()) == []
    with pytest.raises(Closed) as stop:
        hub.look_at("github.com/no/project", need())
    assert stop.value.reason == "missing"


def test_the_key_for_github_goes_to_github_only():
    net = Internet(fake.GitHub(ISSUES), Echo("elsewhere.org", "[]"))
    hub = GitHub(net.web(), "secret")
    list(hub.read("github.com", "search", "crash", need()))
    assert net.asked[-1].headers["authorization"] == "Bearer secret"
    net.sites["api.github.com"].answer = lambda path, ask: httpx.Response(
        302, headers={"location": "https://elsewhere.org/"}
    )
    list(hub.replies("github.com", "github.com/owner/tool/issues/5", need()))
    assert net.asked[-1].url.host == "elsewhere.org" and "authorization" not in net.asked[-1].headers
    # With a key more discussions can be opened. Without one, something is left of the hour's 60 calls.
    assert hub.discussions(need(depth="deep")) == 400 > 60 > GitHub(net.web()).discussions(need(depth="deep"))
