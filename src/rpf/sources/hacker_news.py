"""Hacker News through its open search interface (hn.algolia.com/api). Needs no key.

The search is asked to rank texts by how many of the words they contain. It would otherwise want every word, and people
who describe a problem seldom use exactly the words that we think of.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from rpf.sources import markup
from rpf.sources.places import HACKER_NEWS
from rpf.sources.reader import Need, shown, text
from rpf.sources.web import Web
from rpf.text.signals import COMMON

API = "https://hn.algolia.com/api/v1/search"
# The interface allows 10,000 calls an hour from one address. This is at most 7,200.
DISTANCE = 0.5
AMOUNT = {
    "quick": {"queries": 5, "stories": 60, "comments": 200, "discussions": 30},
    "standard": {"queries": 8, "stories": 150, "comments": 500, "discussions": 100},
    "deep": {"queries": 12, "stories": 400, "comments": 1000, "discussions": 300},
}
ANSWERS = 300
FIELDS = "objectID,author,title,story_text,comment_text,created_at_i,num_comments,points,parent_id,story_id"
# Threads with job advertisements, and people who offer their work.
_JOBS = re.compile(r"who is hiring|who wants to be hired|seeking freelancer", re.I)
_SHORT = frozenset((
    "a", "an", "and", "any", "are", "as", "at", "be", "but", "by", "can", "did", "do", "for", "get", "got", "had",
    "has", "how", "i", "if", "in", "is", "it", "its", "me", "my", "no", "not", "of", "off", "on", "or", "our", "out",
    "own", "so", "than", "the", "to", "too", "up", "us", "was", "we", "who", "why", "you",
))  # fmt: skip


def _id(number: Any) -> str:
    return f"{HACKER_NEWS}/item?id={number}"


def _telling(query: str) -> str:
    """Without the words that stand in every other text, since they would count as hits."""
    words = query.split()
    return " ".join(w for w in words if w.lower() not in _SHORT and w.lower() not in COMMON) or query


class HackerNews:
    source = "hackernews"

    def __init__(self, web: Web):
        self.web = web

    def _search(
        self, need: Need | None, tags: str, query: str = "", size: int = 100, least: str = ""
    ) -> dict[str, Any]:
        query = _telling(query)
        limits = [f"created_at_i>={need.start}", f"created_at_i<={need.end}"] if need else []
        ask = {
            "query": query, "tags": tags, "hitsPerPage": size, "attributesToRetrieve": FIELDS,
            "attributesToHighlight": "none", "numericFilters": ",".join([*limits, *([least] if least else [])]),
        }  # fmt: skip
        if query:
            ask |= {"optionalWords": query, "getRankingInfo": "true"}
        answer = self.web.json(API, {k: v for k, v in ask.items() if v != ""}, distance=DISTANCE)
        if len(query.split()) > 1:
            # One word out of several says little about what a text is about.
            answer["hits"] = [h for h in answer["hits"] if (h.get("_rankingInfo") or {}).get("words", 2) > 1]
        return answer

    def check(self) -> None:
        self._search(None, "story", size=1)

    def _record(self, hit: dict[str, Any]) -> dict[str, Any]:
        common = (int(hit.get("created_at_i") or 0), hit.get("author") or "", HACKER_NEWS)
        if hit.get("comment_text") is not None:
            return text(
                HACKER_NEWS, _id(hit["objectID"]), *common, body=markup.from_html(hit["comment_text"]),
                post_id=_id(hit.get("story_id")), parent=_id(hit.get("parent_id") or hit.get("story_id")),
            )  # fmt: skip
        # Most stories only link to an article. Their title is a headline and not what the writer has to say.
        own = hit.get("story_text")
        return text(
            HACKER_NEWS, _id(hit["objectID"]), *common, title=hit.get("title") or "",
            body=markup.from_html(own) if own else None, score=hit.get("points"), replies=hit.get("num_comments"),
        )  # fmt: skip

    def look_at(self, place: str, need: Need) -> dict[str, Any]:
        """Everything is discussed here. What counts is whether the search finds anything about this."""
        texts: list[str] = []
        for query in need.queries[:2] or [""]:
            texts += [shown(self._record(hit)) for hit in self._search(need, "comment", query, 20)["hits"]]
        return {"name": HACKER_NEWS, "members": None, "texts": texts, "posts_per_day": 0.0}

    def parts(self, place: str, need: Need) -> list[tuple[str, str]]:
        queries = need.queries[: AMOUNT[need.depth]["queries"]]
        kinds = ("stories", "comments") if need.comments else ("stories",)
        return [(kind, query) for query in queries for kind in kinds]

    def read(self, place: str, kind: str, query: str, need: Need) -> Iterator[dict[str, Any]]:
        amount = AMOUNT[need.depth][kind]
        if kind == "stories":
            for hit in self._search(need, "story", query, amount, "num_comments>2")["hits"]:
                if not _JOBS.search(hit.get("title") or ""):
                    yield self._record(hit)
            return
        hits = self._search(need, "comment", query, amount)["hits"]
        # A comment is hard to understand without the title of its discussion.
        wanted = list(dict.fromkeys(str(hit["story_id"]) for hit in hits if hit.get("story_id")))
        jobs = set()
        for start in range(0, len(wanted), 100):
            tags = f"(story,poll,job),({','.join(f'story_{i}' for i in wanted[start : start + 100])})"
            for story in self._search(None, tags)["hits"]:
                if _JOBS.search(story.get("title") or ""):
                    jobs.add(str(story["objectID"]))
                else:
                    yield self._record(story)
        for hit in hits:
            if str(hit.get("story_id")) not in jobs:
                yield self._record(hit)

    def discussions(self, need: Need) -> int:
        return AMOUNT[need.depth]["discussions"] if need.comments else 0

    def replies(self, place: str, post_id: str, need: Need) -> Iterator[dict[str, Any]]:
        number = post_id.rpartition("=")[2]
        for hit in self._search(need, f"comment,story_{number}", size=ANSWERS)["hits"]:
            yield self._record(hit)
