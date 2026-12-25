"""A pretend Reddit that answers PRAW's requests from memory. No test talks to the real one."""

from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import urlparse

import requests

DAY = 86400


def post(post_id: str, sub: str, days: float, title: str, body: str = "", author: str = "", **more: Any) -> dict:
    return {"kind": "t3", "data": {
        "id": post_id, "name": f"t3_{post_id}", "subreddit": sub, "title": title, "selftext": body,
        "author": author or f"writer_{post_id}", "created_utc": time.time() - days * DAY,
        "score": 3, "num_comments": 0, "permalink": f"/r/{sub}/comments/{post_id}/x/", **more,
    }}  # fmt: skip


def comment(comment_id: str, post_id: str, sub: str, days: float, body: str, replies: Any = "", **more: Any) -> dict:
    return {"kind": "t1", "data": {
        "id": comment_id, "name": f"t1_{comment_id}", "subreddit": sub, "body": body, "author": f"reader_{comment_id}",
        "created_utc": time.time() - days * DAY, "score": 1, "link_id": f"t3_{post_id}",
        "parent_id": f"t3_{post_id}", "replies": replies, **more,
    }}  # fmt: skip


def listing(children: list[dict], after: str | None = None) -> dict:
    return {"kind": "Listing", "data": {"children": children, "after": after, "before": None}}


class FakeReddit:
    """Stands in for requests.Session."""

    def __init__(self, posts: list[dict], comments: dict[str, list[dict]] | None = None, closed: tuple[str, ...] = ()):
        self.posts, self.comments, self.closed = posts, comments or {}, {c.lower() for c in closed}
        self.headers: dict[str, str] = {}
        self.asked: list[tuple[str, dict[str, Any]]] = []
        # Answers to give instead of the next real ones: (status, headers) or an exception.
        self.trouble: list[Any] = []

    def close(self) -> None:
        pass

    def request(self, method: str, url: str, **sent: Any) -> requests.Response:
        path, params = urlparse(url).path, sent.get("params") or {}
        if path.endswith("access_token"):
            if sent["auth"] != ("id", "secret"):
                return answer(401, {"message": "Unauthorized", "error": 401})
            return answer(200, {"access_token": "token", "token_type": "bearer", "expires_in": 86400, "scope": "*"})
        self.asked.append((path, dict(params)))
        if self.trouble:
            trouble = self.trouble.pop(0)
            if isinstance(trouble, Exception):
                raise trouble
            if trouble:
                return answer(trouble[0], {"message": "no"}, trouble[1])
        return self._answer(path.strip("/").split("/"), params)

    def _answer(self, path: list[str], params: dict[str, Any]) -> requests.Response:
        if path[0] == "comments":
            found = [p for p in self.posts if p["data"]["id"] == path[1]]
            return answer(200, [listing(found), listing(self.comments.get(path[1], []))])
        if path[:2] == ["api", "info"]:
            wanted = str(params["id"]).split(",")
            every = [*self.posts, *(c for tree in self.comments.values() for c in tree)]
            return answer(200, listing([t for t in every if t["data"]["name"] in wanted]))
        if path[:2] == ["subreddits", "search"]:
            return answer(200, listing([self._about("nursing")]))
        sub = path[1].lower()
        if sub in self.closed:
            return answer(403, {"message": "Forbidden", "reason": "private"})
        mine = [p for p in self.posts if sub == "all" or p["data"]["subreddit"].lower() == sub]
        if path[2] == "about":
            if not mine:
                return answer(404, {"message": "Not Found"})
            return answer(200, self._about(mine[0]["data"]["subreddit"]))
        if path[2] == "search":
            words = str(params["q"]).lower().split()
            mine = [p for p in mine if any(w in json.dumps(p["data"]).lower() for w in words)]
        mine = sorted(mine, key=lambda p: -p["data"]["created_utc"])
        first = next((n + 1 for n, p in enumerate(mine) if p["data"]["name"] == params.get("after")), 0)
        size = min(int(params.get("limit") or 25), 100)
        page = mine[first : first + size]
        more = page[-1]["data"]["name"] if first + size < len(mine) else None
        return answer(200, listing(page, more))

    @staticmethod
    def _about(name: str) -> dict:
        return {"kind": "t5", "data": {"display_name": name, "subscribers": 1200, "id": "x1", "name": "t5_x1"}}

    def times(self, part: str) -> int:
        return sum(part in path for path, _ in self.asked)


def answer(status: int, body: Any, headers: dict[str, str] | None = None) -> requests.Response:
    out = requests.Response()
    out.status_code = status
    out._content = json.dumps(body).encode()
    out.headers.update({"content-type": "application/json", **(headers or {})})
    return out
