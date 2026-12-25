"""Pretend forums that answer the app's calls from memory, in the shape that the real ones had in December 2026.

No test talks to the real ones, and every person here is made up.
"""

from __future__ import annotations

import html
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from rpf.sources.web import Web

DAY = 86400
OPEN = "User-agent: *\nDisallow: /search\nDisallow: /admin\n"
TERMS = """<h1>Terms</h1>
<p>By opening an account you agree to these terms. You must be at least 13 years old, and you are responsible for what
happens with your account. Keep your password to yourself.</p>
<p>You keep the rights to what you write here, and you give everyone a licence to reuse it under CC BY-NC-SA 3.0. You
may only post what is yours to share. We can remove a post that breaks the rules, and we can close an account that
does so again and again.</p>
<p>The forum is run by volunteers and comes without any promise. If it is down for a day, there is nothing to pay back.
You can leave at any time by writing to us, and we will then close your account. If we change these terms we will say so
in a post, and they apply to you from that day.</p>"""


@dataclass
class Text:
    """One text. A discussion has a title and holds its answers. `above` is the number of the answer it answers."""

    number: int
    body: str
    by: str = "someone"
    days: float = 10
    title: str = ""
    above: int = 0
    answers: list[Text] = field(default_factory=list)
    more: dict[str, Any] = field(default_factory=dict)

    @property
    def at(self) -> int:
        return int(time.time() - self.days * DAY)

    @property
    def moment(self) -> str:
        return datetime.fromtimestamp(self.at, UTC).strftime("%Y-%m-%dT%H:%M:%S.123Z")


def _html(text: str) -> str:
    return "".join(f"<p>{html.escape(part)}</p>\n" for part in text.split("\n") if part)


def _hits(text: str, words: list[str]) -> int:
    return sum(word.lower() in text.lower() for word in words)


class Site:
    robots = OPEN

    def answer(self, path: str, ask: dict[str, str]) -> Any:
        raise NotImplementedError


class HackerNews(Site):
    host = "hn.algolia.com"

    def __init__(self, stories: list[Text]):
        self.stories = stories

    @staticmethod
    def _hit(story: Text, comment: Text | None) -> dict[str, Any]:
        text = comment or story
        hit = {
            "objectID": str(text.number), "author": text.by, "created_at_i": text.at, "story_id": story.number,
            "_tags": ["comment" if comment else "story", f"author_{text.by}", f"story_{story.number}"],
        }  # fmt: skip
        if comment:
            return {**hit, "comment_text": _html(text.body), "parent_id": text.above or story.number, **text.more}
        hit |= {"title": text.title, "num_comments": len(text.answers), "points": 5, "url": None}
        return {**hit, **({"story_text": _html(text.body)} if text.body else {}), **text.more}

    def answer(self, path: str, ask: dict[str, str]) -> Any:
        assert path == "/api/v1/search"
        # A comma between tags means "and", and inside brackets "or".
        tags = [part.strip("()").split(",") for part in re.findall(r"\([^)]*\)|[^,()]+", ask["tags"])]
        limits = re.findall(r"(\w+)(>=|<=|>|<)(\d+)", ask.get("numericFilters", ""))
        words = ask.get("query", "").split()
        found = []
        for story in self.stories:
            for text in [None, *story.answers]:
                hit = self._hit(story, text)
                if not all(any(tag in hit["_tags"] for tag in either) for either in tags):
                    continue
                test = {">=": int.__ge__, "<=": int.__le__, ">": int.__gt__, "<": int.__lt__}
                if not all(test[sign](hit.get(name, 0), int(value)) for name, sign, value in limits):
                    continue
                matched = _hits(f"{hit.get('title')} {(text or story).body}", words)
                # Every word must be there, unless the words are said to be optional.
                if matched == len(words) or (matched and ask.get("optionalWords")):
                    found.append({**hit, "_rankingInfo": {"words": matched}})
        found.sort(key=lambda hit: -hit["_rankingInfo"]["words"])
        return {"nbHits": len(found), "hits": found[: int(ask["hitsPerPage"])]}


class Lemmy(Site):
    host = "lemmy.world"
    robots = "User-Agent: *\nDisallow: /login\nDisallow: /search/\nCrawl-delay: 60\n"

    def __init__(self, communities: dict[str, list[Text]], about: dict[str, str] | None = None):
        self.communities, self.about = communities, about or {}

    @staticmethod
    def _person(text: Text) -> dict[str, Any]:
        return {"name": text.by, "actor_id": f"https://lemmy.world/u/{text.by}", "bot_account": False}

    def _community(self, place: str) -> dict[str, Any]:
        name, _, host = place.partition("@")
        return {
            "community": {
                "name": name, "title": name.title(), "description": self.about.get(place, ""), "nsfw": False,
                "actor_id": f"https://{host}/c/{name}", "removed": False, "posting_restricted_to_mods": False,
            },
            "counts": {"users_active_month": 100, "subscribers": 1000},
        }  # fmt: skip

    def answer(self, path: str, ask: dict[str, str]) -> Any:
        if path == "/api/v3/community/list":
            return {"communities": [self._community(c) for c in self.communities] if ask["page"] == "1" else []}
        if path == "/api/v3/post/list":
            place = ask["community_name"]
            place = place if "@" in place else f"{place}@{self.host}"
            if place not in self.communities:
                return httpx.Response(404, json={"error": "couldnt_find_community"})
            posts = sorted(self.communities[place], key=lambda t: t.days)
            first, size = int(ask.get("page_cursor") or 0), int(ask["limit"])
            page = [
                {
                    "post": {
                        "id": t.number, "name": t.title, "published": t.moment, "removed": False, "deleted": False,
                        **({"body": t.body} if t.body else {}), **t.more,
                    },
                    "creator": self._person(t), "counts": {"comments": len(t.answers), "score": 3},
                }
                for t in posts[first : first + size]
            ]  # fmt: skip
            more = {"next_page": str(first + size)} if first + size < len(posts) else {}
            return {"posts": page, **more}
        assert path == "/api/v3/comment/list"
        post = next(t for posts in self.communities.values() for t in posts if str(t.number) == ask["post_id"])
        return {"comments": [self._comment(post, t) for t in post.answers]}

    def _comment(self, post: Text, text: Text) -> dict[str, Any]:
        path, above = [str(text.number)], text.above
        while above:
            path.insert(0, str(above))
            above = next(t.above for t in post.answers if t.number == above)
        return {
            "comment": {
                "id": text.number, "content": text.body, "path": ".".join(["0", *path]), "published": text.moment,
                "removed": False, "deleted": False, **text.more,
            },
            "creator": self._person(text), "counts": {"score": 1},
        }  # fmt: skip


class Discourse(Site):
    def __init__(self, host: str, topics: list[Text], robots: str = OPEN, terms: str = TERMS):
        self.host, self.topics, self.robots, self.terms = host, topics, robots, terms

    def answer(self, path: str, ask: dict[str, str]) -> Any:
        if path == "/tos":
            return self.terms
        if path in ("/latest.json", "/top.json"):
            topics = sorted(self.topics, key=lambda t: t.days)
            first, size = int(ask["page"]) * int(ask["per_page"]), int(ask["per_page"])
            page = [
                {
                    "id": t.number, "title": t.title, "created_at": t.moment, "posts_count": 1 + len(t.answers),
                    "pinned": False, "pinned_globally": False, "visible": True, **t.more,
                }
                for t in topics[first : first + size]
            ]  # fmt: skip
            more = {"more_topics_url": f"{path[:-5]}?page=1"} if first + size < len(topics) else {}
            return {"users": [], "topic_list": {"topics": page, **more}}
        topic = next(t for t in self.topics if f"/t/{t.number}.json" == path)
        posts = [
            {
                "id": 9000 + t.number, "username": t.by, "name": t.by.title(), "created_at": t.moment, "post_type": 1,
                "cooked": _html(t.body), "post_number": number, "reply_to_post_number": t.above or None,
                "hidden": False, "user_deleted": False, "deleted_at": None, **t.more,
            }
            for number, t in enumerate([topic, *topic.answers], 1)
        ]  # fmt: skip
        return {
            "id": topic.number, "title": topic.title, "posts_count": len(posts), "created_at": topic.moment,
            "post_stream": {"posts": posts[:20], "stream": [p["id"] for p in posts]},
        }  # fmt: skip


class GitHub(Site):
    host = "api.github.com"

    def __init__(self, projects: dict[str, list[Text]]):
        self.projects = projects

    @staticmethod
    def _item(project: str, text: Text, answer: Text | None = None) -> dict[str, Any]:
        said = answer or text
        address = f"https://github.com/{project}/issues/{text.number}"
        return {
            "html_url": address + (f"#issuecomment-{answer.number}" if answer else ""), "created_at": said.moment,
            "user": {"login": said.by, "type": "User"}, "body": said.body or None, "reactions": {"total_count": 2},
            **({} if answer else {"title": text.title, "number": text.number, "comments": len(text.answers)}),
            **said.more,
        }  # fmt: skip

    def answer(self, path: str, ask: dict[str, str]) -> Any:
        if path == "/rate_limit":
            return {"resources": {}}
        if path == "/search/issues":
            only = re.search(r"repo:(\S+)", ask["q"])
            assert "is:issue is:public" in ask["q"] and re.search(
                r"created:\d{4}-\d\d-\d\d\.\.\d{4}-\d\d-\d\d", ask["q"]
            )
            words = [word for word in ask["q"].split() if ":" not in word]
            items = [
                self._item(project, t)
                for project, issues in self.projects.items()
                if not only or only.group(1) == project
                for t in issues
                if not words or _hits(f"{t.title} {t.body}", words) == len(words)
            ]
            return {"total_count": len(items), "incomplete_results": False, "items": items[: int(ask["per_page"])]}
        _, _, owner, name, _, number, _ = path.split("/")
        project = f"{owner}/{name}"
        issue = next(t for t in self.projects[project] if str(t.number) == number)
        return httpx.Response(200, json=[self._item(project, issue, t) for t in issue.answers])


class Internet:
    """The pretend sites behind their addresses. Remembers every call."""

    def __init__(self, *sites: Site):
        self.sites = {site.host: site for site in sites}
        self.asked: list[httpx.Request] = []
        self.waited: list[float] = []
        # Answers to give instead of the next real ones, for each address: (status, headers) or an exception.
        self.trouble: dict[str, list[Any]] = {}
        self._lock = threading.Lock()

    def web(self, cancel: threading.Event | None = None) -> Web:
        return Web(cancel, transport=httpx.MockTransport(self._handle), wait=self.waited.append)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        with self._lock:
            self.asked.append(request)
            trouble = self.trouble.get(host)
            if trouble:
                item = trouble.pop(0)
                if isinstance(item, Exception):
                    raise item
                if item:
                    return httpx.Response(item[0], headers=item[1], json={"message": "no"})
        if host not in self.sites:
            raise httpx.ConnectError("no such address")
        site, path = self.sites[host], request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=site.robots)
        found = site.answer(path, dict(request.url.params))
        if isinstance(found, httpx.Response):
            return found
        return httpx.Response(200, text=found) if isinstance(found, str) else httpx.Response(200, json=found)

    def times(self, part: str) -> int:
        return sum(part in str(request.url) for request in self.asked)
