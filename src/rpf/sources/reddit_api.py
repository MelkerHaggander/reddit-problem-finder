"""Reddit's own API, for those whose access Reddit has already approved. One source among several.

The app asks only for what an approved client may read, keeps to the limits that Reddit sends with every answer
and stops when Reddit says no. It never tries another way in.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import praw
from praw.models import Comment, Submission
from prawcore import Requestor
from prawcore.exceptions import (
    Forbidden,
    NotFound,
    OAuthException,
    Redirect,
    RequestException,
    ResponseException,
    UnavailableForLegalReasons,
)

from rpf import __version__
from rpf.llm.gateway import Cancelled, Paused
from rpf.sources.files import normalise
from rpf.sources.reader import Need, per_day, shown, span_for
from rpf.sources.web import Closed
from rpf.text import clean

log = logging.getLogger("rpf")

USER_AGENT = f"python:reddit-problem-finder:v{__version__}"
# Reddit answers "too many requests" with the seconds to wait. Longer waits than this pause the analysis instead.
LONGEST_WAIT = 120
# Reddit's lists end after about a thousand posts, however far back the period goes.
LIST_END = 1000
SPANS = (("week", 8), ("month", 32), ("year", 367))

# How much to ask for: newest posts, popular posts and hits per search in each subreddit, searches, and the number of
# discussions whose comments are read. One request per second or so makes the last number the slow one.
AMOUNT = {
    "quick": {"new": 300, "top": 100, "hits": 100, "searches": 3, "discussions": 100},
    "standard": {"new": LIST_END, "top": 500, "hits": 200, "searches": 6, "discussions": 500},
    "deep": {"new": LIST_END, "top": LIST_END, "hits": 500, "searches": 10, "discussions": 1500},
}

_FIELDS = (
    "id", "created_utc", "title", "selftext", "body", "score", "num_comments", "link_id", "parent_id", "permalink",
    "crosspost_parent", "removed_by_category",
)  # fmt: skip


class _Requestor(Requestor):
    """Waits when Reddit asks for it and lets a stopped analysis stop before the next request."""

    def __init__(self, cancel: threading.Event, **settings: Any):
        self.cancel = cancel
        super().__init__(**settings)

    def request(self, *args: Any, **kwargs: Any) -> Any:
        for attempt in range(3):
            if self.cancel.is_set():
                raise Cancelled
            response = super().request(*args, **kwargs)
            try:
                wait = float(response.headers.get("retry-after", "inf"))
            except ValueError:
                wait = math.inf
            if response.status_code != 429 or attempt == 2 or wait > LONGEST_WAIT:
                return response
            if self.cancel.wait(wait + 1):
                raise Cancelled
        raise AssertionError("unreachable")


@contextmanager
def _asking(one_subreddit: bool = False) -> Iterator[None]:
    """Turn Reddit's refusals and errors into reasons that the interface can explain."""
    try:
        yield
    except (Forbidden, NotFound, Redirect, UnavailableForLegalReasons) as exc:
        if one_subreddit:
            raise Closed from exc
        raise Paused("reddit_forbidden") from exc
    except ResponseException as exc:
        status = exc.response.status_code
        log.warning("Reddit answered %s", status)
        if status == 400:
            raise
        raise Paused({401: "reddit_auth", 429: "reddit_limit"}.get(status, "reddit_down")) from exc
    except (OAuthException, KeyError) as exc:
        # prawcore looks up a name for some refusals and fails with a KeyError when it knows none.
        if isinstance(exc, KeyError) and exc.args[0] not in (401, "invalid_request", "invalid_client"):
            raise
        raise Paused("reddit_auth") from exc
    except RequestException as exc:
        log.warning("No contact with Reddit: %s", type(exc.original_exception).__name__)
        raise Paused("reddit_down") from exc


def _plain(query: str) -> str:
    """Without the signs that Reddit's search reads as commands."""
    return " ".join(re.sub(r"[^\w\s'-]", " ", query).split())


def _record(item: Submission | Comment) -> dict[str, Any]:
    """The few fields the analysis needs, in the same shape as a line in an imported file."""
    # vars() reads what has arrived. Attribute access would make PRAW send a request for anything missing.
    data = vars(item)
    record = {name: data.get(name) for name in _FIELDS}
    record["name"] = item.fullname
    record["subreddit"] = str(data.get("subreddit") or "")
    record["author"] = str(data.get("author") or "[deleted]")
    return normalise(record, "")


class RedditReader:
    source = "reddit"

    def __init__(self, client_id: str, secret: str, cancel: threading.Event | None = None, session: Any = None):
        self.cancel = cancel or threading.Event()
        self.reddit = praw.Reddit(
            client_id=client_id,
            client_secret=secret,
            user_agent=USER_AGENT,
            # Everything is given here, so that a stray praw.ini or environment variable cannot send the key
            # somewhere else or sign in as a person.
            oauth_url="https://oauth.reddit.com",
            reddit_url="https://www.reddit.com",
            username=None,
            password=None,
            refresh_token=None,
            redirect_uri=None,
            check_for_updates=False,
            check_for_async=False,
            requestor_class=_Requestor,
            requestor_kwargs={"cancel": self.cancel, "session": session},
        )

    def check(self) -> None:
        """Sign in without reading anything. Raises Paused with the reason when Reddit says no."""
        with _asking():
            self.reddit.auth.scopes()

    def search_subreddits(self, queries: Iterable[str]) -> list[str]:
        """Where people write about these things, best first. Finds small subreddits through their posts."""
        hits: Counter[str] = Counter()
        for query in queries:
            with _asking():
                for post in self.reddit.subreddit("all").search(_plain(query), time_filter="year", limit=100):
                    hits[str(vars(post).get("subreddit"))] += 1
                for sub in self.reddit.subreddits.search(_plain(query), limit=10):
                    hits[str(sub)] += 3
        # Personal pages (u_name) are not discussions.
        return [name for name, _ in hits.most_common() if not name.lower().startswith("u_")][:25]

    def look_at(self, place: str, need: Need | None = None) -> dict[str, Any]:
        try:
            with _asking(one_subreddit=True):
                sub = self.reddit.subreddit(place)
                members = sub.subscribers or 0
                posts = [_record(p) for p in sub.new(limit=100)]
        except AttributeError:
            raise Closed("missing") from None
        for post in posts:
            if clean.is_removed(post["body"]):
                post["body"] = ""
        return {
            "name": str(vars(sub)["display_name"]), "members": members, "texts": [shown(p) for p in posts[:40]],
            "posts_per_day": per_day([p["created"] for p in posts]),
        }  # fmt: skip

    def deleted(self, ids: Iterable[str]) -> list[str]:
        """Which of these posts and comments are no longer on Reddit."""
        known = [i for i in ids if i.startswith(("t1_", "t3_"))]
        there = set()
        with _asking():
            for item in self.reddit.info(fullnames=known):
                record = _record(item)
                if not (record["gone"] or clean.is_removed(record["body"]) or clean.is_removed(record["title"])):
                    there.add(item.fullname)
        return [i for i in known if i not in there]

    # What an analysis reads ------------------------------------------------------------------------------------

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        return [("new", ""), ("top", ""), *(("search", q) for q in need.queries[: AMOUNT[need.depth]["searches"]])]

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        amount = AMOUNT[need.depth]
        # The end of the period is now or earlier, so Reddit's periods are counted from today.
        span = span_for(need.start, SPANS, "all")
        if kind == "top":
            yield from self.popular(place, span, amount["top"])
        elif kind == "search":
            yield from self.search(place, query, span, amount["hits"])
        else:
            # The newest posts, back to the start of the period or as far as Reddit's list goes.
            seen = 0
            for record in self.newest(place, amount["new"]):
                seen += 1
                if record["created"] < need.start:
                    return
                yield record
            if seen >= 0.9 * amount["new"]:
                need.notes.add("api_cap")

    def discussions(self, need: Need) -> int:
        return AMOUNT[need.depth]["discussions"] if need.comments else 0

    def replies(self, place: str, post_id: str, need: Need) -> list[dict[str, Any]]:
        return self.comments(post_id)

    def newest(self, sub: str, limit: int) -> Iterator[dict[str, Any]]:
        yield from self._posts(sub, lambda s: s.new(limit=limit))

    def popular(self, sub: str, span: str, limit: int) -> Iterator[dict[str, Any]]:
        yield from self._posts(sub, lambda s: s.top(time_filter=span, limit=limit))

    def search(self, sub: str, query: str, span: str, limit: int) -> Iterator[dict[str, Any]]:
        yield from self._posts(sub, lambda s: s.search(_plain(query), time_filter=span, limit=limit))

    def _posts(self, sub: str, ask: Any) -> Iterator[dict[str, Any]]:
        with _asking(one_subreddit=True):
            for post in ask(self.reddit.subreddit(sub)):
                yield _record(post)

    def comments(self, post_id: str) -> list[dict[str, Any]]:
        """The comments that come with one request. Very long discussions are cut by Reddit, best comments first."""
        try:
            with _asking(one_subreddit=True):
                post = self.reddit.submission(post_id.removeprefix("t3_"))
                post.comment_limit = 500
                post.comments.replace_more(limit=0)
                return [_record(c) for c in post.comments.list()]
        except Closed:
            return []
