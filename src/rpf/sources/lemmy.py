"""Lemmy, a network of open servers with communities much like subreddits. Read through lemmy.world, without a key.

lemmy.world holds copies of the communities on most other servers, so one server is asked and the others are spared. If
a community's own server says no to AI tools, its texts are left alone here too.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from rpf.db import Db
from rpf.sources import markup, permission
from rpf.sources.reader import Need, per_day, seconds, shown, span_for, text
from rpf.sources.web import Closed, Web

HOME = "lemmy.world"
API = f"https://{HOME}/api/v3/"
PAGE = 50
AMOUNT = {
    "quick": {"pages": 2, "discussions": 40},
    "standard": {"pages": 4, "discussions": 150},
    "deep": {"pages": 10, "discussions": 400},
}
SPANS = (
    ("TopWeek", 8), ("TopMonth", 32), ("TopThreeMonths", 93), ("TopSixMonths", 186), ("TopNineMonths", 278),
    ("TopYear", 367),
)  # fmt: skip
PAGES = ("/c/x", "/post/1", "/api/v3/post/list")


class Lemmy:
    source = "lemmy"

    def __init__(self, web: Web, app: Db):
        self.web, self.app = web, app

    def check(self) -> None:
        self.web.json(API + "post/list", {"limit": 1})

    def refusal(self, place: str) -> str:
        """What lemmy.world or the community's own server has against AI tools, as a code. Empty when nothing."""
        servers = dict.fromkeys((HOME, place.rpartition("@")[2]))
        return next(filter(None, (permission.check(self.app, self.web, server, PAGES) for server in servers)), "")

    # Reading --------------------------------------------------------------------------------------------------

    def _posts(self, place: str, sort: str, pages: int) -> Iterator[list[dict[str, Any]]]:
        cursor = ""
        for _ in range(pages):
            ask = {"community_name": place, "sort": sort, "limit": PAGE, "type_": "All"}
            answer = self.web.json(API + "post/list", {**ask, **({"page_cursor": cursor} if cursor else {})})
            yield [view for view in answer["posts"] if not _gone(view, "post")]
            cursor = answer.get("next_page") or ""
            if not cursor or len(answer["posts"]) < PAGE:
                return

    @staticmethod
    def _record(place: str, view: dict[str, Any]) -> dict[str, Any]:
        post = view["post"]
        return text(
            place, f"{HOME}/post/{post['id']}", seconds(post["published"]), view["creator"].get("actor_id") or "",
            "lemmy", title=post["name"], body=markup.from_markdown(post.get("body") or ""),
            score=view["counts"].get("score"), replies=view["counts"].get("comments"),
        )  # fmt: skip

    def look_at(self, place: str, need: Need) -> dict[str, Any]:
        if reason := self.refusal(place):
            raise Closed(reason)
        views = next(self._posts(place, "New", 1))
        if not views:
            raise Closed("missing")
        # Pinned posts come first and can be years old. They are mostly rules and news from the moderators.
        usual = [view for view in views if not view["post"].get("featured_community")]
        records = [self._record(place, view) for view in usual or views]
        return {
            "name": place, "members": None, "texts": [shown(r) for r in records[:40]],
            "posts_per_day": per_day([r["created"] for r in records]),
        }  # fmt: skip

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        return [("top", ""), ("new", "")]

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        sort = "New" if kind == "new" else span_for(need.start, SPANS, "TopAll")
        for views in self._posts(place, sort, AMOUNT[need.depth]["pages"]):
            records = [self._record(place, view) for view in views]
            yield from (r for r in records if need.covers(r["created"]))
            # The first ones can be old and pinned. The last one tells how far back the list has come.
            if kind == "new" and records and records[-1]["created"] < need.start:
                return

    def discussions(self, need: Need) -> int:
        return AMOUNT[need.depth]["discussions"] if need.comments else 0

    def replies(self, place: str, post_id: str, need: Need) -> Iterator[dict[str, Any]]:
        number = post_id.rpartition("/")[2]
        ask = {"post_id": number, "sort": "Top", "type_": "All", "max_depth": 8}
        for view in self.web.json(API + "comment/list", ask)["comments"]:
            comment = view["comment"]
            if _gone(view, "comment"):
                continue
            # The path holds the ids of everything above it: 0.26161835.26162001
            above = str(comment.get("path") or "").split(".")[1:-1]
            yield text(
                place, f"{HOME}/comment/{comment['id']}", seconds(comment["published"]),
                view["creator"].get("actor_id") or "", "lemmy", body=markup.from_markdown(comment["content"]),
                post_id=post_id, parent=f"{HOME}/comment/{above[-1]}" if above else "",
                score=view["counts"].get("score"),
            )  # fmt: skip


def _gone(view: dict[str, Any], kind: str) -> bool:
    return bool(view[kind].get("removed") or view[kind].get("deleted") or view["creator"].get("bot_account"))
