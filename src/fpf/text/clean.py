"""Text cleaning and privacy: remove identities, markup and noise before anything is stored or analysed."""

from __future__ import annotations

import hashlib
import html
import re

_USER = re.compile(r"(?<![\w/])/?u/[A-Za-z0-9_-]{3,}", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(
    r"(?<![\w/.-])(?:\+\d[\d\s().-]{6,}\d|0\d{1,3}[-\s/]\d[\d\s-]{4,}\d|\(\d{3}\)\s?\d{3}[-.\s]\d{4}"
    r"|\d{3}[-.\s]\d{3}[-.\s]\d{4})(?![\w/-])"
)
_LINK = re.compile(r"\[([^\]]{1,300})\]\((?:https?://|/)[^)\s]*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+")
_CODE = re.compile(r"```.*?```|(?:^|\n)(?: {4}|\t)[^\n]*(?:\n(?: {4}|\t)[^\n]*)+", re.S)
_QUOTE = re.compile(r"(?m)^\s*(?:&gt;|>).*$")
_MARKS = re.compile(r"[\u200b-\u200f\u2028-\u202e\u2060\ufeff]|&#x200B;", re.I)
_EMPHASIS = re.compile(r"(\*{1,3}|_{2,3}|~~)(?=\S)(.+?)(?<=\S)\1", re.S)
_WORDS = re.compile(r"\w+", re.U)

REMOVED = {"[deleted]", "[removed]", "[deleted by user]", "[removed by reddit]", "[ removed by reddit ]",
           "[ removed by moderator ]", "[removed by moderator]", "[unavailable]"}  # fmt: skip

_BOT_NAMES = {
    "automoderator", "remindmebot", "sneakpeekbot", "haikusbot", "wikisummarizerbot", "gifreversingbot",
    "savevideobot", "repostsleuthbot", "commonmisspellingbot", "converter-bot", "timezone_bot", "autotldr",
    "imguralbumbot", "totesmessenger", "metric_units", "tweetposter", "video_descriptionbot", "vredditdownloader",
}  # fmt: skip
_BOT_NAME = re.compile(r"(?:[-_][Bb]ot\d*|[a-z0-9]Bot\d*|^bot[-_].*|[-_]auto(?:mod|poster)?)$")
_BOT_TEXT = re.compile(
    r"\bi am a bot\b|\bi'?m a bot\b|\bthis (?:action|comment) was (?:performed|posted) automatically\b"
    r"|\bbeep[, ]*boop\b|\bjag är en bot\b|\bcontact the moderators of this subreddit\b",
    re.I,
)
_AD_WORDS = re.compile(
    r"\b(?:promo ?code|discount code|use (?:my )?code|coupon|affiliate|referral link|limited[- ]time offer|"
    r"sign up (?:now|today|here)|order now|buy now|free trial|click (?:here|the link)|link in (?:bio|profile)|"
    r"check out (?:my|our)|we(?:'re| are) (?:launching|excited to)|rabattkod|värvningslänk|köp nu|kolla in vår|"
    r"klicka här|gratis provperiod)\b",
    re.I,
)


def author_code(name: str, salt: str, site: str = "") -> str:
    """One-way code for an author, so distinct people can be counted without storing who they are.

    The same name on two sites gives two codes, since they need not be the same person.
    """
    if not name or name.lower() in REMOVED or name.lower() == "none":
        return ""
    return hashlib.sha256((salt + (f"{site}:" if site else "") + name).encode()).hexdigest()[:16]


def scrub(text: str) -> str:
    """Remove usernames, e-mail addresses and phone numbers."""
    text = _USER.sub("[user]", text)
    text = _EMAIL.sub("[email]", text)
    return _PHONE.sub("[number]", text)


def tidy(text: str) -> str:
    """Plain readable text. Quoted lines are dropped since they are somebody else's words."""
    text = _MARKS.sub("", html.unescape(html.unescape(text)))
    text = _CODE.sub("\n", text)
    text = _QUOTE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("[link]", text)
    text = _EMPHASIS.sub(r"\2", text)
    text = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d{1,2}[.)]\s+)", "", text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\s*\n\s*", "\n", text).strip()


def is_removed(text: str) -> bool:
    return text.strip().lower() in REMOVED


def is_bot(name: str, text: str = "") -> bool:
    return name.lower() in _BOT_NAMES or bool(_BOT_NAME.search(name)) or bool(_BOT_TEXT.search(text[-600:]))


def looks_like_ad(text: str) -> bool:
    """Clear advertising only: sales phrases together with a link. When in doubt the text is kept."""
    hits = len(set(m.lower() for m in _AD_WORDS.findall(text)))
    links = text.count("[link]") + len(_URL.findall(text))
    return (hits >= 2 and links >= 1) or links >= 6


def word_count(text: str) -> int:
    return len(_WORDS.findall(text))


def content_hash(text: str) -> int:
    """Same value for texts that differ only in case, spacing and punctuation. Fits a SQLite integer."""
    words = " ".join(_WORDS.findall(text.lower()))
    return int.from_bytes(hashlib.blake2b(words.encode(), digest_size=8).digest(), "big") >> 1
