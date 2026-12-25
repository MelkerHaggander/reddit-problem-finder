"""From a forum's own markup to plain text with only the writer's own words.

Quoted posts, code and logs are left out: they are somebody else's words, or no words at all. Names of other members
are hidden before anything is stored.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

HIDDEN = "[user]"

# What these hold is not the writer's own words.
_SKIP = frozenset(("aside", "blockquote", "pre", "script", "style", "svg", "template", "noscript", "iframe", "video"))
_BREAK = frozenset(
    ("p", "br", "li", "ul", "ol", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "table", "hr", "section", "details")
)
_VOID = frozenset(("br", "img", "hr", "input", "source", "wbr", "link", "meta", "col", "area", "embed", "track"))
# Parts of a Discourse post that the forum adds: the size line under a picture and the number of clicks on a link.
_ADDED = frozenset(("meta", "informations", "filename", "badge", "cooked-selection-barrier", "lightbox-wrapper"))


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._open: list[tuple[str, bool]] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if tag in _BREAK:
            self.out.append("\n")
        if tag in _VOID:
            return
        mention = tag in ("a", "span") and bool(classes & {"mention", "mention-group"})
        skip = tag in _SKIP or mention or bool(classes & _ADDED)
        if mention and not self._skipping:
            self.out.append(HIDDEN)
        self._open.append((tag, skip))
        self._skipping += skip

    def handle_endtag(self, tag: str) -> None:
        if tag in _BREAK:
            self.out.append("\n")
        if any(name == tag for name, _ in self._open):
            while self._open:
                name, skip = self._open.pop()
                self._skipping -= skip
                if name == tag:
                    break

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.out.append(data)


_SPACES = re.compile(r"[ \t\r\f\v\u00a0]+")
_LINES = re.compile(r"\s*\n\s*")
# @name, but not the middle of a mail address or a package name such as @types/node.
_MENTION = re.compile(r"(?<![\w@/.`])@[A-Za-z0-9](?:[\w.-]*\w)?(?:@[\w-]+(?:\.[\w-]+)+)?(?![\w/])")
_MENTION_LINK = re.compile(r"\[@[^\]]{1,80}\]\([^)\s]*\)")
_PROFILE = re.compile(r"(?:https?://[\w.-]+/|(?<!\w)/?)u/[\w.-]+(?:@[\w.-]+\w)?")


def hide_names(text: str) -> str:
    text = _MENTION_LINK.sub(HIDDEN, text)
    text = _PROFILE.sub(HIDDEN, text)
    return _MENTION.sub(HIDDEN, text)


def from_html(source: str) -> str:
    """For Hacker News and Discourse."""
    reader = _Reader()
    reader.feed(source or "")
    reader.close()
    text = _LINES.sub("\n", _SPACES.sub(" ", "".join(reader.out))).strip()
    return hide_names(text)


_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)
_DETAILS = re.compile(r"<details\b.*?(?:</details\s*>|\Z)", re.S | re.I)
_FENCE = re.compile(r"(?ms)^[ ]{0,3}(`{3,}|~{3,}).*?(?:^[ ]{0,3}\1[`~]*[ \t]*$|\Z)")
_PICTURE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>", re.I)
_TAG = re.compile(r"</?[a-z][a-z0-9-]*(?:\s[^<>]*)?/?>", re.I)
_SPOILER = re.compile(r"(?m)^\s*:::.*$")
# Lines in a form for error reports that only list versions and settings, and boxes to tick.
_BOX = re.compile(r"(?m)^\s*[-*]\s+\[[ xX]\]\s.*$")
_CODE_WORD = re.compile(r"`([^`\n]{1,60})`")


def from_markdown(source: str) -> str:
    """For Lemmy and GitHub. The common step that every text goes through takes care of the rest of the marks."""
    text = _COMMENT.sub("", source or "")
    text = _DETAILS.sub("\n", text)
    text = _FENCE.sub("\n", text)
    text = _PICTURE.sub("", text)
    text = _SPOILER.sub("", text)
    text = _BOX.sub("", text)
    text = _CODE_WORD.sub(r"\1", text)
    text = _TAG.sub(" ", text)
    return hide_names(re.sub(r"\n{3,}", "\n\n", text).strip())
