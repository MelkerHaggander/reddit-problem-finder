"""Which sources there are, which of their forums could suit an analysis, and how the texts are fetched.

A site here is one address that is asked for texts: lemmy.world for all communities on Lemmy, reddit.com for all
subreddits, and each Discourse forum on its own. Sites are read side by side, each at its own pace. A site that stops
answering does not stop the others.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from itertools import zip_longest
from typing import Any, NoReturn

import numpy as np

from rpf.db import Db
from rpf.llm.gateway import Cancelled, Paused
from rpf.models import AnalysisRequest
from rpf.pipeline.job import Job
from rpf.settings import GITHUB_KEY, REDDIT_ID, REDDIT_SECRET, KeyStore, Settings
from rpf.sources import places
from rpf.sources.datasets import DatasetWriter, create_dataset, describe, update_dataset
from rpf.sources.discourse import Discourse
from rpf.sources.github import GitHub
from rpf.sources.hacker_news import HackerNews
from rpf.sources.lemmy import Lemmy
from rpf.sources.reader import Need, Reader
from rpf.sources.web import Closed, Down, Web
from rpf.text.signals import TopicWords, topic_score

log = logging.getLogger("rpf")

SIDE_BY_SIDE = 8
# How many forums to read in each source.
PLACES = {
    "quick": {"hackernews": 1, "github": 1, "lemmy": 4, "discourse": 3, "reddit": 6},
    "standard": {"hackernews": 1, "github": 1, "lemmy": 8, "discourse": 6, "reddit": 12},
    "deep": {"hackernews": 1, "github": 1, "lemmy": 14, "discourse": 10, "reddit": 20},
}
# Communities on Lemmy that the planning model may choose from: the closest to the assignment, and the most active.
NEAR, LARGE = 45, 15
# Discussions on one site that are compared with the plan by meaning, after a first order by words.
COMPARED = 800
TWICE = 2


def usable(settings: Settings, keys: KeyStore) -> list[str]:
    """Sources that are switched on and have what they need. Only Reddit needs anything."""
    ready = settings.reddit_rights_confirmed and keys.get(REDDIT_ID) and keys.get(REDDIT_SECRET)
    return [n for n in places.SOURCES if n not in settings.sources_off and (n != "reddit" or ready)]


def wanted(request: AnalysisRequest, settings: Settings, keys: KeyStore) -> list[str]:
    """The sources that this analysis is to read."""
    named = {places.source_of(place) for place in request.include_subs}
    return [n for n in usable(settings, keys) if n in named or request.may_choose(n)]


def out_of_reach(request: AnalysisRequest, settings: Settings, keys: KeyStore) -> list[str]:
    """Forums that the user has named although their source is switched off or not connected."""
    ready = usable(settings, keys)
    return [place for place in request.include_subs if places.source_of(place) not in ready]


class Sources:
    """The sources that one analysis may read."""

    def __init__(self, readers: dict[str, Reader], web: Web | None = None):
        self.readers, self.web = readers, web

    def __contains__(self, source: str) -> bool:
        return source in self.readers

    def reader(self, place: str) -> Reader:
        source = places.source_of(place)
        if source not in self.readers:
            raise Closed("no_reddit" if source == "reddit" else "source_off")
        return self.readers[source]

    def close(self) -> None:
        if self.web:
            self.web.close()


def open_sources(
    app: Db, names: Iterable[str], keys: KeyStore, web: Web, reddit: Callable[[], Reader] | None = None
) -> Sources:
    readers: dict[str, Reader] = {}
    for name in names:
        if name == "hackernews":
            readers[name] = HackerNews(web)
        elif name == "lemmy":
            readers[name] = Lemmy(web, app)
        elif name == "discourse":
            readers[name] = Discourse(web, app)
        elif name == "github":
            readers[name] = GitHub(web, keys.get(GITHUB_KEY))
        elif reddit:
            readers[name] = reddit()
    return Sources(readers, web)


def need_of(job: Job, queries: list[str]) -> Need:
    request = job.request
    return Need(request.depth, request.start_ts, request.end_ts, queries, request.content != "posts")


# Reddit's own reasons, for when Reddit is one source among several and its silence does not stop the analysis.
REASONS = {
    "reddit_auth": "key", "no_reddit_key": "key", "reddit_limit": "limit", "reddit_down": "down",
    "reddit_forbidden": "closed",
}  # fmt: skip


def failed(job: Job, name: str, reason: str) -> None:
    """Remember a site that could not be read, so that the report can say so."""
    with job.lock:
        known = {**job.run.get("api_failed", {}), name: REASONS.get(reason, reason)}
        job.run.set("api_failed", known)
        job.notice("sources_failed", sources=_listed(known))


def _try_again(job: Job, names: Iterable[str]) -> None:
    """Before another try: forget that these sites failed."""
    known = {n: r for n, r in job.run.get("api_failed", {}).items() if n not in set(names)}
    job.run.set("api_failed", known)
    if known:
        job.notice("sources_failed", sources=_listed(known))
    else:
        job.drop_notice("sources_failed")


def _listed(reasons: dict[str, str]) -> list[dict[str, str]]:
    """In the same order every time, whichever site answered first."""
    return [{"name": name, "reason": reason} for name, reason in sorted(reasons.items())]


def closed(job: Job, found: dict[str, str], ask_again: Iterable[str] = ()) -> None:
    """Remember forums that said no or do not exist, and forget what the ones that are asked again said last time."""
    with job.lock:
        known = {p["name"]: p["reason"] for p in job.run.get("closed", []) if p["name"] not in set(ask_again)}
        listed = _listed({**known, **found})
        job.run.set("closed", listed)
        if listed:
            job.notice("places_closed", places=listed)
        else:
            job.drop_notice("places_closed")


# Which forums there are ----------------------------------------------------------------------------------------


def free(job: Job, source: str) -> bool:
    """Is this source open, and may the app itself choose from it?"""
    return source in job.sources and job.request.may_choose(source)


def on_offer(job: Job, wish: str) -> list[dict[str, str]]:
    """The forums that the planning model may choose from, each with a few words about what is discussed there."""
    known = places.catalogue()
    out = []
    for source, place in (("hackernews", places.HACKER_NEWS), ("github", places.GITHUB)):
        if free(job, source):
            out.append({"name": place, "about": known["sources"][source]["about"]["en"]})
    if free(job, "discourse"):
        out += [{"name": place, "about": forum["about"]["en"]} for place, forum in known["forums"].items()]
    if free(job, "lemmy"):
        _try_again(job, [places.LEMMY])
        try:
            out += _communities(job, wish)
        except (Closed, Down) as exc:
            failed(job, places.LEMMY, exc.reason)
    return out


def _communities(job: Job, wish: str) -> list[dict[str, str]]:
    lemmy: Any = job.sources.readers["lemmy"]
    found = lemmy.communities()
    if not found:
        return []
    # The user's own words can be in another language than the forums.
    embedder = job.embedder("sentence-multi")
    closeness = (
        embedder.embed([f"{c['name'].partition('@')[0]}: {c['about']}" for c in found]) @ embedder.embed([wish])[0]
    )
    near = np.argsort(-closeness, kind="stable")[:NEAR].tolist()
    # The list comes with the most active first.
    chosen = [found[i] for i in dict.fromkeys([*near, *range(min(LARGE, len(found)))])]

    def refused(place: str) -> bool:
        try:
            return bool(lemmy.refusal(place))
        except Down:
            return True

    one_each = {c["name"].rpartition("@")[2]: c["name"] for c in chosen}
    with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
        shut = {host for host, no in zip(one_each, pool.map(refused, one_each.values()), strict=True) if no}
    return [{"name": c["name"], "about": c["about"]} for c in chosen if c["name"].rpartition("@")[2] not in shut]


def found_by_search(job: Job, queries: list[str]) -> list[str]:
    """Places that the planning model need not name. Hacker News is always asked, and what it answers decides. Reddit
    tells which of its subreddits write about this."""
    out = [places.HACKER_NEWS] if free(job, "hackernews") else []
    if free(job, "reddit"):
        reddit: Any = job.sources.readers["reddit"]
        try:
            out += reddit.search_subreddits(queries[:4])
        except Paused as exc:
            if len(job.sources.readers) == 1:
                raise
            failed(job, places.REDDIT, exc.reason)
    return out


def look_at_all(job: Job, names: list[str], need: Need) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """A first look at each forum. Returns what was seen, and the reason for each that could not be read."""
    seen: dict[str, dict[str, Any]] = {}
    refused: dict[str, str] = {}
    sites: dict[str, list[str]] = {}
    for name in names:
        sites.setdefault(places.site_of(name), []).append(name)
    _try_again(job, sites)
    closed(job, {}, ask_again=names)
    trouble: list[Any] = []

    def visit(site: str) -> None:
        for name in sites[site]:
            job.stop_if_cancelled()
            try:
                seen[name] = job.sources.reader(name).look_at(name, need)
            except Closed as exc:
                refused[name] = exc.reason
            except (Down, Paused) as exc:
                failed(job, site, exc.reason)
                trouble.append(exc)
                return
            except _STRANGE:
                log.exception("Could not read the answer from %s", site)
                refused[name] = "not_data"
            job.progress((len(seen) + len(refused)) / len(names))

    _side_by_side(visit, sites)
    if trouble and not seen:
        _give_up(sites, trouble)
    return seen, refused


def _give_up(sites: Iterable[str], trouble: list[Any]) -> NoReturn:
    """Nothing more can be had now. What has come in is kept, and the analysis can be resumed."""
    if len(list(sites)) == 1 and isinstance(trouble[0], Paused):
        raise trouble[0]
    raise Paused("sources_down")


# An answer in another shape than we know.
_STRANGE = (KeyError, TypeError, ValueError, AttributeError, IndexError)


def _side_by_side(work: Callable[[str], None], sites: Iterable[str]) -> None:
    """Run the work for all sites at once. Waits for all of them, then passes on the first error."""
    with ThreadPoolExecutor(SIDE_BY_SIDE) as pool:
        futures = [pool.submit(work, site) for site in sites]
    errors = [e for f in futures if (e := f.exception())]
    if errors:
        # A stop that the user asked for matters more than what else went wrong.
        raise next((e for e in errors if isinstance(e, Cancelled)), errors[0])


# Fetching ------------------------------------------------------------------------------------------------------


class _Meter:
    """How far all sites together have come."""

    def __init__(self, job: Job, db: Db, total: int):
        self.job, self.db, self.total, self.done = job, db, max(total, 1), 0
        self.lock = threading.Lock()

    def add(self, steps: int = 1) -> None:
        with self.lock:
            self.done += steps
            self.job.count(fetched=self.db.value("SELECT COUNT(*) FROM docs"))
            self.job.progress(self.done / self.total)


def fetch(job: Job) -> None:
    """Step 3 from open sources. Every finished call is saved, so a resumed analysis continues where it stopped."""
    run = job.run
    if not (dataset_id := run.get("api_dataset")):
        dataset_id = create_dataset(job.app, job.run_id, "api")
        run.set("api_dataset", dataset_id)
    db = job.dataset(dataset_id)
    need = need_of(job, job.plan.search_queries)
    sites: dict[str, list[str]] = {}
    for entry in run.get("subreddits"):
        if entry["chosen"]:
            sites.setdefault(places.site_of(entry["name"]), []).append(entry["name"])
    _try_again(job, sites)
    closed(job, {}, ask_again=[n for site, names in sites.items() if not run.get(f"api_site:{site}") for n in names])
    readers: dict[str, Reader] = {}
    for site, names in list(sites.items()):
        try:
            readers[site] = job.sources.reader(names[0])
        except Closed as exc:
            # The user has switched the source off since the forums were chosen.
            closed(job, dict.fromkeys(names, exc.reason))
            del sites[site]
    if not sites:
        raise Paused("no_sources")
    parts = {
        site: [(name, kind, query) for name in names for kind, query in readers[site].parts(name, need)]
        for site, names in sites.items()
    }
    meter = _Meter(job, db, sum(len(parts[site]) + readers[site].discussions(need) for site in sites))
    trouble: dict[str, Any] = {}

    def read(site: str) -> None:
        writer = DatasetWriter(db, (), need.start, need.end)
        try:
            _read_site(job, writer, readers[site], site, parts[site], need, meter)
        except (Down, Paused) as exc:
            log.warning("Stopped reading %s: %s", site, exc)
            trouble[site] = exc
        finally:
            writer.flush()

    _side_by_side(read, sites)
    for code in sorted(need.notes):
        job.notice(code)
    for site, exc in trouble.items():
        failed(job, site, exc.reason)
    if trouble and len(trouble) == len(sites):
        _give_up(sites, list(trouble.values()))
    db.execute("ANALYZE")
    update_dataset(job.app, dataset_id, "ready", describe(db))
    if not db.value("SELECT COUNT(*) FROM docs"):
        if run.get("closed"):
            raise Paused("reddit_forbidden" if list(sites) == [places.REDDIT] else "sources_closed")
        raise Paused("nothing_found")


def _read_site(
    job: Job,
    writer: DatasetWriter,
    reader: Reader,
    site: str,
    parts: list[tuple[str, str, str]],
    need: Need,
    meter: _Meter,
) -> None:
    key = f"api_site:{site}"
    state = job.run.get(key) or {"done": [], "refused": {}, "posts": None, "opened": 0}

    def guarded(read: Callable[[], Iterable[dict[str, Any]]]) -> str:
        """Take in the texts of one call. Returns the reason when it could not be read."""
        try:
            for record in read():
                # A discussion that began before the period is kept as a title only, for the answers in it.
                old = record["is_post"] and record["body"] is not None and not need.covers(record["created"])
                writer.add({**record, "body": None} if old else record)
        except Closed as exc:
            return exc.reason
        except _STRANGE:
            log.exception("Could not read an answer from %s", site)
            return "not_data"
        finally:
            writer.flush()
        return ""

    for place, kind, query in parts:
        name = f"{kind} {place} {query}".strip()
        if name not in state["done"]:
            job.stop_if_cancelled()
            refused = state["refused"].get(place, 0)
            if refused < TWICE and (reason := guarded(partial(reader.read, place, kind, query, need))):
                # It was open when the forums were chosen. One search may fail, but after two it is left alone.
                state["refused"][place] = refused + 1
                if refused + 1 == TWICE:
                    closed(job, {place: reason})
            state["done"].append(name)
            job.run.set(key, state)
        meter.add()

    wanted = reader.discussions(need)
    if not wanted:
        return
    if state["posts"] is None:
        names = list(dict.fromkeys(place for place, _, _ in parts))
        state["posts"] = best_discussions(job, writer.db, names, need, wanted)
        job.run.set(key, state)
    meter.add(wanted - len(state["posts"]))
    for number, (place, post_id) in enumerate(state["posts"]):
        if number >= state["opened"]:
            job.stop_if_cancelled()
            guarded(partial(reader.replies, place, post_id, need))
            state["opened"] = number + 1
            job.run.set(key, state)
        meter.add()


# The sentence model already uses every core. Two sites at once would only wait for each other.
_comparing = threading.Lock()


def best_discussions(job: Job, db: Db, names: list[str], need: Need, wanted: int) -> list[tuple[str, str]]:
    """Which discussions to open: the closest to the plan, with some weight on many answers, evenly over the forums."""
    marks = ",".join("?" * len(names))
    rows = db.query(
        f"SELECT id, sub, title, substr(body, 1, 2000) body, comments FROM docs "
        f"WHERE kind=0 AND comments>0 AND sub IN ({marks}) UNION ALL "
        f"SELECT id, sub, title, '', comments FROM heads WHERE sub IN ({marks}) AND created BETWEEN ? AND ? "
        f"AND id NOT IN (SELECT id FROM docs)",
        (*names, *names, need.start, need.end),
    )
    if not rows:
        return []
    plan = job.plan
    phrases = [*plan.topic_phrases, *plan.problem_phrases]
    texts = [f"{r['title']}\n{r['body']}".strip() for r in rows]
    words = TopicWords(phrases, texts[:1500])
    first = np.array([words(t) + 0.4 * math.log1p(r["comments"] or 0) for t, r in zip(texts, rows, strict=True)])
    order = np.argsort(-first, kind="stable")[:COMPARED].tolist()
    with _comparing:
        embedder = job.embedder()
        meaning = topic_score(embedder.embed([texts[i][:600] for i in order]), embedder.embed(phrases))
    scale = lambda values: (values - values.mean()) / max(float(values.std()), 1e-6)  # noqa: E731
    score = scale(first[order]) + 2 * scale(meaning)
    by_place: dict[str, list[tuple[str, str]]] = {}
    for at in np.argsort(-score, kind="stable").tolist():
        row = rows[order[at]]
        by_place.setdefault(row["sub"], []).append((row["sub"], row["id"]))
    turns = zip_longest(*by_place.values())
    return [item for turn in turns for item in turn if item][:wanted]
