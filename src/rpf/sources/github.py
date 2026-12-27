"""Issues in public projects on GitHub, through GitHub's own interface.

It works without a key but then allows few calls: 10 searches a minute and 60 other calls an hour. With the user's own
free key it is 30 and 5,000. Only public projects are read, also when the key could open private ones.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from rpf.sources import markup
from rpf.sources.places import GITHUB
from rpf.sources.reader import Need, per_day, seconds, shown, text
from rpf.sources.web import Closed, Web

API = "https://api.github.com"
PAGE = 100
AMOUNT = {
    "quick": {"queries": 3, "discussions": 40},
    "standard": {"queries": 6, "discussions": 150},
    "deep": {"queries": 12, "discussions": 400},
}
# Without a key, leaving something of the hour's 60 calls for the next analysis.
WITHOUT_KEY = {"quick": 15, "standard": 30, "deep": 45}


def _plain(query: str) -> str:
    """Without the signs that the search reads as commands."""
    words = re.sub(r"[^\w\s'-]", " ", query).split()
    return " ".join(word.lstrip("-") for word in words if word.upper() not in ("AND", "OR", "NOT"))


def _day(moment: int) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%d")


class GitHub:
    source = "github"

    def __init__(self, web: Web, key: str | None = None):
        self.web, self.key = web, key
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if key:
            self.headers["Authorization"] = f"Bearer {key}"

    def check(self) -> None:
        """Also tells whether the key is accepted. GitHub does not count this call."""
        self.web.json(f"{API}/rate_limit", headers=self.headers)

    def _search(self, place: str, query: str, need: Need, sort: str = "", size: int = PAGE) -> list[dict[str, Any]]:
        where = f"repo:{place.partition('/')[2]}" if "/" in place else "in:title,body"
        words = f"{_plain(query)} {where} is:issue is:public created:{_day(need.start)}..{_day(need.end)}".strip()
        ask = {"q": words, "per_page": size, **({"sort": sort, "order": "desc"} if sort else {})}
        answer = self.web.json(
            f"{API}/search/issues", ask, headers=self.headers, distance=2.1 if self.key else 6.2, lane="search"
        )
        return [item for item in answer["items"] if "pull_request" not in item and not _bot(item)]

    @staticmethod
    def _record(place: str, item: dict[str, Any]) -> dict[str, Any]:
        return text(
            place, item["html_url"].removeprefix("https://"), seconds(item["created_at"]), _writer(item), GITHUB,
            title=item["title"], body=markup.from_markdown(item.get("body") or ""),
            score=(item.get("reactions") or {}).get("total_count"), replies=item.get("comments"),
        )  # fmt: skip

    def look_at(self, place: str, need: Need) -> dict[str, Any]:
        """For all of GitHub: does the search find anything about this? For one project: what do people write?"""
        whole = place == GITHUB
        items = self._search(place, need.queries[0] if whole and need.queries else "", need, "" if whole else "created")
        if not items and not whole:
            raise Closed("missing")
        records = [self._record(place, item) for item in items]
        return {
            "name": place, "members": None, "texts": [shown(r) for r in records[:40]],
            "posts_per_day": 0.0 if whole else per_day([r["created"] for r in records]),
        }  # fmt: skip

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        queries = [("search", q) for q in need.queries[: AMOUNT[need.depth]["queries"]] if _plain(q)]
        return queries if place == GITHUB else [("top", ""), ("new", ""), *queries]

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        sort = {"top": "comments", "new": "created"}.get(kind, "")
        for item in self._search(place, query, need, sort):
            yield self._record(place, item)

    def discussions(self, need: Need) -> int:
        if not need.comments:
            return 0
        return AMOUNT[need.depth]["discussions"] if self.key else WITHOUT_KEY[need.depth]

    def replies(self, place: str, post_id: str, need: Need) -> Iterator[dict[str, Any]]:
        _, owner, name, _, number = post_id.split("/")
        address = f"{API}/repos/{owner}/{name}/issues/{number}/comments"
        since = datetime.fromtimestamp(need.start, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        for item in self.web.json(address, {"per_page": PAGE, "since": since}, headers=self.headers):
            if not _bot(item):
                yield text(
                    place, item["html_url"].removeprefix("https://"), seconds(item["created_at"]), _writer(item),
                    GITHUB, body=markup.from_markdown(item.get("body") or ""), post_id=post_id,
                    score=(item.get("reactions") or {}).get("total_count"),
                )  # fmt: skip


def _writer(item: dict[str, Any]) -> str:
    return (item.get("user") or {}).get("login") or ""


def _bot(item: dict[str, Any]) -> bool:
    user = item.get("user") or {}
    return user.get("type") == "Bot" or str(user.get("login") or "").endswith("[bot]")
