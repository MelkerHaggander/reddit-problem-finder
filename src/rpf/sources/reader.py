"""What every source must be able to do, so that the rest of the app need not know which one it is.

A source is read in two rounds. First its lists and searches, which give discussions. Then the discussions that fit the
assignment best are opened for their answers. forums.py decides which places and which discussions, and saves after
every call so that a stopped analysis can go on.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol


@dataclass
class Need:
    """What an analysis asks for."""

    depth: str
    start: int
    end: int
    queries: list[str] = field(default_factory=list)
    comments: bool = True
    # Things that the reader of the report must know, as codes for notices.
    notes: set[str] = field(default_factory=set)

    def covers(self, created: int) -> bool:
        return self.start <= created <= self.end


class Reader(Protocol):
    source: str

    def check(self) -> None:
        """One small call that tells whether the source answers. Raises Closed or Down with the reason."""

    def look_at(self, place: str, need: Need) -> dict[str, Any]:
        """A first look at one place: name, members, texts and posts_per_day. Raises Closed when it may not be read."""

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        """The lists and searches to go through, each with a kind and a query."""

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        """The texts in one of them. A discussion of which only the title is known has no body (None)."""

    def discussions(self, need: Need) -> int:
        """How many discussions to open."""

    def replies(self, place: str, post_id: str, need: Need) -> Iterable[dict[str, Any]]:
        """The answers in one discussion, and its first text when the list did not give it."""


def text(
    place: str,
    doc_id: str,
    created: int,
    author: str,
    site: str,
    title: str = "",
    body: str | None = "",
    post_id: str = "",
    parent: str = "",
    score: int | None = None,
    replies: int | None = None,
) -> dict[str, Any]:
    """One text in the shape that every source has in common. Without post_id it starts a discussion."""
    return {
        "is_post": not post_id, "id": doc_id, "sub": place, "author": author or "", "site": site, "created": created,
        "title": title or "", "body": body, "score": score, "comments": replies, "post_id": post_id or doc_id,
        "parent": parent or post_id, "xpost": "", "gone": False,
    }  # fmt: skip


def shown(record: dict[str, Any]) -> str:
    """Title and body as one text, for judging what a place is about."""
    return f"{record['title']}\n{record['body'] or ''}".strip()


def seconds(moment: str | None) -> int:
    """2026-05-01T10:20:30.123456Z as seconds since 1970. 0 when there is no date."""
    try:
        when = datetime.fromisoformat((moment or "").replace("Z", "+00:00"))
    except ValueError:
        return 0
    # A moment without a time zone is in UTC everywhere we have looked.
    return int((when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp())


def per_day(times: list[int]) -> float:
    """New discussions a day until now, from the times of the newest ones."""
    if not times:
        return 0.0
    return round(len(times) / max((time.time() - min(times)) / 86400, 0.04), 2)


def span_for(start: int, spans: Iterable[tuple[str, int]], longest: str, now: float | None = None) -> str:
    """The shortest of a site's fixed periods that covers everything since the start, give or take a day."""
    days = ((now or time.time()) - start) / 86400
    return next((name for name, length in spans if days <= length), longest)
