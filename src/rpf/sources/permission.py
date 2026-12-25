"""May a tool like this one read this forum?

Asked before the first text is fetched from a forum and again when the answer is a week old, since rules change. The
answer comes from what the forum itself has published: robots.txt, its signals about AI, and its terms. When in doubt
the answer is no, and the user is told why.
"""

from __future__ import annotations

import re
import time

from rpf.db import Db
from rpf.sources import markup
from rpf.sources.web import AGENT, Closed, Web
from rpf.text.lang import guess_language

# AI tools that fetch a page because a person asked for it, which is what this app does. A forum that shuts them out has
# said no to this app too. Shutting out programs that collect texts to train models is another matter: nothing is
# trained here.
ON_REQUEST = ("ChatGPT-User", "Claude-User", "Perplexity-User", "MistralAI-User", "Google-NotebookLM")
MAX_AGE = 7 * 86400

_AUTOMATIC = (
    r"automate access|automat(?:ed|ic|ically)\W+(?:\w+\W+){0,3}?(?:means|access|collect\w*|extract\w*|quer\w+|"
    r"script\w*|program\w*|download\w*|cop(?:y|ies|ying)|requests?|agents?|robots?|retrieval)|web.?crawl\w*|"
    r"crawl(?:er|ers|ing|s)?|scrap(?:e|es|ed|er|ers|ing)|spiders?|(?:any|by|use|using|of)\W+robots?|"
    r"robots?\W+(?:spiders?|crawl\w*|scrap\w*|or)|harvest(?:s|ing|ed)?|data.?min(?:e|ing)|\bAI agents?|text and data"
)
_BAN = re.compile(rf"\b(?:{_AUTOMATIC})\b", re.I)
_NO = re.compile(
    r"\b(?:not|never|nor|without|prohibit\w*|forbid\w*|refrain|disallow\w*|unauthori[sz]ed|expressly reserve\w*)\b",
    re.I,
)
# What stands before a list of things that nobody may do.
_NO_LIST = re.compile(
    r"\b(?:may|must|shall|will|do|agree|undertake|are|is)\W+(?:\w+\W+){0,2}?not\b|\bprohibited\b|\bforbidden\b|\brefrain\b|"
    r"\brestrictions\b|\bunacceptable\b|\bnot (?:to|allowed|permitted)\b",
    re.I,
)
LIST_LENGTH = 2500
# Terms are longer than this and speak to "you". Otherwise they are somewhere else, or need a browser to be shown.
FEWEST_WORDS, FEWEST_YOU = 100, 5
# The forum speaks of its own tools, for example for moderation, or of something else that has nothing to do with this.
_OTHER = re.compile(
    r"\bwe (?:may |also )?use\b|\b(?:review\w*|moderat\w*|spam filter)\b[^.]{0,80}\bautomated\b|\bfacial\b|"
    r"\bautomated\b[^.]{0,80}\b(?:review\w*|moderat\w*)",
    re.I,
)


class Robots:
    """robots.txt read as the standard (RFC 9309) says: the longest rule wins, and a named group beats the general."""

    def __init__(self, text: str):
        self.groups: list[tuple[set[str], list[tuple[bool, str]], dict[str, str]]] = []
        naming = False
        for line in text.splitlines():
            key, colon, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not colon:
                continue
            if key == "user-agent":
                if not naming:
                    self.groups.append((set(), [], {}))
                self.groups[-1][0].add(value.lower())
                naming = True
                continue
            naming = False
            if not self.groups:
                self.groups.append(({"*"}, [], {}))
            _, rules, signals = self.groups[-1]
            if key in ("allow", "disallow") and value:
                rules.append((key == "allow", value))
            elif key == "content-signal":
                pairs = (part.partition("=") for part in re.split(r"[,;]", value))
                signals.update({k.strip().lower(): v.strip().lower() for k, _, v in pairs})

    def _for(self, agent: str) -> list[tuple[set[str], list[tuple[bool, str]], dict[str, str]]]:
        name = agent.split("/")[0].lower()
        return [g for g in self.groups if name in g[0]] or [g for g in self.groups if "*" in g[0]]

    def allows(self, agent: str, path: str) -> bool:
        best = (-1, True)
        for _, rules, _ in self._for(agent):
            for allow, rule in rules:
                pattern = re.escape(rule).replace(r"\*", ".*")
                pattern = pattern[:-2] + "$" if pattern.endswith(r"\$") else pattern
                if re.match(pattern, path):
                    best = max(best, (len(rule), allow))
        return best[1]

    def signals(self, agent: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for _, _, signals in self._for(agent):
            out.update(signals)
        return out


def judge_robots(text: str, paths: tuple[str, ...]) -> str:
    """Empty when nothing stands in the way, otherwise a short code for the first thing that does."""
    robots = Robots(text)
    if not all(robots.allows(AGENT, path) for path in paths):
        return "robots"
    if not all(robots.allows(agent, path) for agent in ON_REQUEST for path in paths):
        return "no_ai"
    signals = robots.signals(AGENT)
    if signals.get("ai-input") == "no" or signals.get("use") in ("immediate", "reference"):
        return "no_ai"
    return ""


def judge_terms(text: str) -> str:
    """Looks for a sentence, or a line in a list, that forbids automatic reading. Only English is understood here."""
    text = re.sub(r"\s+", " ", text)
    for match in re.finditer(r".+?(?:[.;!?\u2022](?=\s)|$)", text):
        sentence = match.group()
        if _BAN.search(sentence) and not _OTHER.search(sentence):
            before = text[max(0, match.start() - LIST_LENGTH) : match.start()]
            if _NO.search(sentence) or _NO_LIST.search(before):
                return "terms"
    return ""


def _readable(text: str) -> bool:
    """Whether these are terms at all, in the language that judge_terms understands."""
    words = text.split()
    text = " ".join(words)
    parts = [guess_language(text[at : at + 1500]) for at in range(0, len(text), 1500)]
    speaks_to_you = sum(word.lower().strip(".,;:") in ("you", "your") for word in words)
    return len(words) >= FEWEST_WORDS and speaks_to_you >= FEWEST_YOU and parts.count("en") >= len(parts) / 2


def _file(web: Web, url: str) -> str:
    """A page that may be missing. Then nothing is forbidden there."""
    try:
        return web.text(url)
    except Closed as exc:
        if exc.reason == "missing":
            return ""
        raise


def check(app: Db, web: Web, site: str, paths: tuple[str, ...], terms: str = "") -> str:
    """Empty when the site may be read, otherwise a code: robots, no_ai, terms, terms_unread, closed or address.

    Raises Down when the site does not answer, since that is no answer to the question.
    """
    key = f"permission:{site}"
    known = app.get(key)
    if known and time.time() - known["at"] < MAX_AGE:
        return known["reason"]
    host, slash, folder = site.partition("/")
    try:
        reason = judge_robots(_file(web, f"https://{host}/robots.txt"), tuple(f"{slash}{folder}{p}" for p in paths))
        if not reason and terms and (page := _file(web, f"https://{site}{terms}")):
            text = markup.from_html(page)
            reason = judge_terms(text) or ("" if _readable(text) else "terms_unread")
    except Closed as exc:
        reason = exc.reason if exc.reason == "address" else "closed"
    app.set(key, {"at": time.time(), "reason": reason})
    return reason
