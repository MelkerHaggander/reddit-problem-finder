"""Forums that run on Discourse. Each is its own site with its own rules, but they all answer in the same way.

Their lists give titles only, and their search is closed to programs. So the lists are read, the titles that fit the
assignment best are chosen, and those discussions are opened one at a time.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import islice
from typing import Any

from rpf.db import Db
from rpf.sources import markup, permission, places
from rpf.sources.reader import Need, per_day, seconds, span_for, text
from rpf.sources.web import Closed, Down, Web

PAGE = 100
# Pages in each of the two lists, and discussions to open, in every chosen forum. The forums are read side by side.
AMOUNT = {
    "quick": {"pages": 3, "discussions": 25},
    "standard": {"pages": 6, "discussions": 80},
    "deep": {"pages": 15, "discussions": 250},
}
SPANS = (("weekly", 8), ("monthly", 32), ("quarterly", 93), ("yearly", 367))
PAGES = ("/latest.json", "/top.json", "/t/1.json")


class Discourse:
    source = "discourse"

    def __init__(self, web: Web, app: Db):
        self.web, self.app = web, app

    def check(self) -> None:
        """Every forum is a site of its own, so one that is down says little. The first three are tried."""
        trouble: Closed | Down | None = None
        for place in islice(places.catalogue()["forums"], 3):
            try:
                self.web.text(f"https://{place}/robots.txt")
            except (Closed, Down) as exc:
                trouble = exc
            else:
                return
        if trouble:
            raise trouble

    def refusal(self, place: str) -> str:
        """What the forum's own rules have against tools like this one, as a code. Empty when nothing."""
        return permission.check(self.app, self.web, place, PAGES, terms="/tos")

    def _topics(self, place: str, name: str, pages: int, **ask: Any) -> Iterator[list[dict[str, Any]]]:
        for page in range(pages):
            answer = self.web.json(f"https://{place}/{name}.json", {**ask, "per_page": PAGE, "page": page})
            topics = answer.get("topic_list", {}).get("topics") if isinstance(answer, dict) else None
            if topics is None:
                raise Closed("not_data")
            # Pinned ones are the forum's own notices, and stand first whatever their age.
            yield [t for t in topics if not t.get("pinned") and not t.get("pinned_globally") and t.get("visible", True)]
            if not topics or not answer["topic_list"].get("more_topics_url"):
                return

    @staticmethod
    def _head(place: str, topic: dict[str, Any]) -> dict[str, Any]:
        return text(
            place, f"{place}/t/{topic['id']}", seconds(topic["created_at"]), "", place, title=topic["title"], body=None,
            replies=max((topic.get("posts_count") or 1) - 1, 0),
        )  # fmt: skip

    def look_at(self, place: str, need: Need) -> dict[str, Any]:
        if reason := self.refusal(place):
            raise Closed(reason)
        topics = next(self._topics(place, "latest", 1, order="created"))
        if not topics:
            raise Closed("missing")
        return {
            "name": place, "members": None, "texts": [topic["title"] for topic in topics],
            "posts_per_day": per_day([seconds(topic["created_at"]) for topic in topics]),
        }  # fmt: skip

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        return [("top", ""), ("new", "")]

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        pages = AMOUNT[need.depth]["pages"]
        if kind == "top":
            lists = self._topics(place, "top", pages, period=span_for(need.start, SPANS, "all"))
        else:
            lists = self._topics(place, "latest", pages, order="created")
        for topics in lists:
            heads = [self._head(place, topic) for topic in topics]
            yield from (head for head in heads if need.covers(head["created"]))
            if kind == "new" and heads and heads[-1]["created"] < need.start:
                return

    def discussions(self, need: Need) -> int:
        # Also when only first posts are wanted, since the lists do not hold them.
        return AMOUNT[need.depth]["discussions"]

    def replies(self, place: str, post_id: str, need: Need) -> Iterator[dict[str, Any]]:
        """The first twenty posts, which is what one call gives. The first of them starts the discussion."""
        answer = self.web.json(f"https://{post_id}.json")
        for post in answer.get("post_stream", {}).get("posts", []):
            if (
                post.get("post_type", 1) != 1
                or post.get("hidden")
                or post.get("user_deleted")
                or post.get("deleted_at")
            ):
                continue
            number = post["post_number"]
            common = (seconds(post["created_at"]), post.get("username") or "", place)
            body = markup.from_html(post.get("cooked") or "")
            if number == 1:
                replies = max((answer.get("posts_count") or 1) - 1, 0)
                yield text(place, post_id, *common, title=answer["title"], body=body, replies=replies)
            else:
                above = post.get("reply_to_post_number") or 1
                parent = "" if above == 1 else f"{post_id}/{above}"
                yield text(place, f"{post_id}/{number}", *common, body=body, post_id=post_id, parent=parent)
