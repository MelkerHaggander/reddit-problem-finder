"""The places where people write, each with one short address that is the same everywhere in the app.

nursing                        a subreddit
selfhosted@lemmy.world         a community on Lemmy
community.home-assistant.io    a forum that runs on Discourse
news.ycombinator.com           Hacker News
github.com                     issues in all public repositories on GitHub
github.com/owner/name          issues in one of them

Texts from Reddit keep Reddit's own ids (t3_ and t1_). The id of every other text is its address without https://.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Any

import yaml

from fpf.paths import resource

# The open sources that the app can read. Each has its own module here.
SOURCES = ("hackernews", "lemmy", "discourse", "github", "reddit")
HACKER_NEWS, GITHUB, LEMMY, REDDIT = "news.ycombinator.com", "github.com", "lemmy.world", "reddit.com"
# The one address that a whole source is read through. Every Discourse forum has its own.
SITES = {"hackernews": HACKER_NEWS, "github": GITHUB, "lemmy": LEMMY, "reddit": REDDIT}

_HOST = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]"
_SUBREDDIT = re.compile(r"[A-Za-z0-9_]{2,40}")
_COMMUNITY = re.compile(rf"([A-Za-z0-9_.-]{{1,100}})@({_HOST})")
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
_FORUM = re.compile(rf"{_HOST}(?:/[A-Za-z0-9_-]{{1,60}}){{0,2}}")
# Names that belong to a computer or a local network. The app only reads what is open on the web.
_INTERNAL = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet", ".test")
# The first part of an address inside a Discourse forum. What stands before it is the forum itself.
_INSIDE = re.compile(
    r"/(?:t|c|u|g|tag|tags|latest|top|new|unread|categories|search|tos|guidelines|about|login)(?:[/.?#]|$)"
)


@cache
def catalogue() -> dict[str, Any]:
    """What we know about each source and its rules, and the forums that the app itself chooses from."""
    return yaml.safe_load(resource("sources.yaml").read_text(encoding="utf-8"))


def is_host(name: str) -> bool:
    """A full name on the public web, such as forum.example.org."""
    return bool(re.fullmatch(_HOST, name)) and not name.endswith(_INTERNAL)


def source_of(place: str) -> str:
    """Which source a place belongs to."""
    if "@" in place:
        return "lemmy"
    if place == HACKER_NEWS:
        return "hackernews"
    if place == GITHUB or place.startswith(GITHUB + "/"):
        return "github"
    return "discourse" if "." in place else "reddit"


def site_of(place: str) -> str:
    """The address that is asked for this place's texts."""
    return SITES.get(source_of(place), place)


def label(place: str) -> str:
    """The place as it is written for a reader."""
    if place == HACKER_NEWS:
        return "Hacker News"
    if place == GITHUB:
        return "GitHub"
    return f"r/{place}" if source_of(place) == "reddit" else place


def within(place: str) -> str:
    """The place as it is written under the name of its source. Empty when the source is one single place."""
    if place in (HACKER_NEWS, GITHUB):
        return ""
    # A community on lemmy.world needs no address, since that is where the app reads all of them.
    return label(place).removesuffix(f"@{LEMMY}").removeprefix(f"{GITHUB}/")


def home(place: str) -> str:
    """The web address of a place, for a link."""
    source = source_of(place)
    if source == "lemmy":
        return f"https://{LEMMY}/c/{place.removesuffix('@' + LEMMY)}"
    return f"https://www.reddit.com/r/{place}/" if source == "reddit" else f"https://{place}"


def parse(text: str) -> str:
    """The place that a user means by a name or a web address. Empty when it is none."""
    text = text.strip().strip("<>\"'")
    # The two that are called by name. A subreddit with the same name can be written as r/github.
    if re.fullmatch(r"hacker\s*news", text, re.I):
        return HACKER_NEWS
    if text.lower() == "github":
        return GITHUB
    if "@" in text and not re.search(r"/", text):
        return _community(text.lstrip("!@"))
    bare = re.sub(r"^https?://", "", text, flags=re.I)
    if match := re.match(r"/?r/([A-Za-z0-9_]{2,40})(?:[/?#]|$)", bare):
        return match.group(1)
    host, slash, rest = bare.partition("/")
    given = host.lower().split(":")[0]
    host = given.removeprefix("www.")
    path = slash + rest
    if "." not in host:
        if host not in ("r", "u") and _REPO.fullmatch(bare.rstrip("/")):
            return f"{GITHUB}/{bare.rstrip('/').removesuffix('.git')}"
        return bare if _SUBREDDIT.fullmatch(bare) else ""
    if host in (REDDIT, "redd.it") or host.endswith("." + REDDIT):
        match = re.search(r"/r/([A-Za-z0-9_]{2,40})(?:[/?#]|$)", path)
        return match.group(1) if match else ""
    if not is_host(host):
        return ""
    if host == HACKER_NEWS:
        return HACKER_NEWS
    if host == GITHUB:
        match = _REPO.match(rest)
        return f"{GITHUB}/{match.group(0).removesuffix('.git')}" if match else "" if rest.strip("/") else GITHUB
    if match := re.match(r"/c/([A-Za-z0-9_.@-]+)/?(?:[?#]|$)", path):
        # lemmy.world/c/music, or lemmy.world/c/music@lemmy.ca for a community that lives elsewhere. A category in
        # a Discourse forum has a number after its name.
        name = match.group(1)
        return _community(name if "@" in name else f"{name}@{host}")
    inside = _INSIDE.search(path)
    base = given + (path[: inside.start()] if inside else re.split(r"[?#]", path)[0]).rstrip("/")
    return base if _FORUM.fullmatch(base) else ""


def subreddit(text: str) -> str:
    """The subreddit that a user means by nursing, r/nursing or a full address. Empty when it is none."""
    place = parse(text if "/" in text else f"r/{text}")
    return place if place and source_of(place) == "reddit" else ""


def in_file(text: str) -> str:
    """The forum that a user means in files of their own. There, a name alone is always a subreddit."""
    return subreddit(text) or parse(text)


def _community(text: str) -> str:
    name, _, host = text.rpartition("@")
    text = f"{name}@{host.lower()}"
    return text if _COMMUNITY.fullmatch(text) and is_host(host.lower()) else ""


def split(text: str) -> list[str]:
    """The names in a field where the user may write several, with commas, spaces or line breaks between them."""
    text = re.sub(r"\bhacker\s+news\b", HACKER_NEWS, text, flags=re.I)
    return [part for part in re.split(r"[\s,;]+", text) if part]


def link(place: str, post_id: str, doc_id: str) -> str:
    """The address of one text. Empty when it is not known."""
    if "/" in doc_id:
        return f"https://{doc_id}"
    # Texts without a real id cannot be linked to. Their ids start with x_.
    if not post_id.startswith("t3_") or not doc_id.startswith(("t3_", "t1_")):
        return ""
    address = f"https://www.reddit.com/r/{place}/comments/{post_id[3:]}/"
    return address + (f"_/{doc_id[3:]}/" if doc_id.startswith("t1_") else "")
