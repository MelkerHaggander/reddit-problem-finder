"""Texts in Swedish and English, from resources/text.yaml."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

import yaml

from rpf.paths import resource

LANGS = ("sv", "en")


@lru_cache(maxsize=1)
def _texts() -> dict[str, list[str]]:
    texts = {}
    for name in ("text.yaml", "ui.yaml"):
        path = resource(name)
        if path.exists():
            texts.update(yaml.safe_load(path.read_text(encoding="utf-8")))
    return texts


def text(lang: str, key: str, **values: Any) -> str:
    """The text for a key. An unknown key is returned as it is, so a missing text is visible but never fatal."""
    pair = _texts().get(key)
    if pair is None:
        return key
    template = str(pair[LANGS.index(lang) if lang in LANGS else 1])
    return template.format(**values) if values else template


def has(key: str) -> bool:
    return key in _texts()


def translator(lang: str) -> Callable[..., str]:
    return lambda key, **values: text(lang, key, **values)


def number(lang: str, value: float, decimals: int = 0) -> str:
    """1234.5 becomes 1 234,5 in Swedish and 1,234.5 in English."""
    out = f"{value:,.{decimals}f}"
    return out.replace(",", "\u00a0").replace(".", ",") if lang == "sv" else out


def count(lang: str, unit: str, n: int) -> str:
    """A number with its noun in the right form: 1 person, 12 personer. A unit with a dot in it is a whole key."""
    one, many = text(lang, unit if "." in unit else f"unit.{unit}").split("|")
    # The number and what it counts stay on the same line.
    return (one if n == 1 else many.replace("{n}", number(lang, n))).replace(" ", "\u00a0", 1)


def listing(lang: str, items: list[str], word: str = "and") -> str:
    """a, b and c"""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {text(lang, f'word.{word}')} {items[-1]}"


def percent(lang: str, share: float) -> str:
    value = 100 * share
    shown = number(lang, value, 1 if 0 < value < 10 else 0)
    return f"{shown}\u00a0%" if lang == "sv" else f"{shown}%"
