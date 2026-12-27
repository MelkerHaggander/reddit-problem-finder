"""How likely is a text to describe a problem? Free and local. Decides the reading order, never what is thrown away.

Two parts: word signals (English and Swedish) and, when a sentence model is available, the meaning of the text.
They are combined by a small ridge regression fitted at start on labelled example sentences written for this
project. No Reddit content is used to fit it.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import yaml

from rpf.embed import Embedder
from rpf.paths import resource

GROUPS = ("obstacle", "burden", "workaround", "absence", "self", "calm", "distant")
# Long texts are judged on their best passage of about this many words. 30 and 70 gave a worse order.
PASSAGE_WORDS = 45
# When a text is too long to send whole, its most problem-like parts of about this many words are sent.
PART_WORDS = 20
LEFT_OUT = "\n[...]\n"
# Longer than any post on Reddit can be.
MAX_CHARS = 40_000
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*\n?")
# Words of four letters or more that say nothing about the topic.
COMMON = frozenset(resource("common_words.txt").read_text(encoding="utf-8").split())


@dataclass(frozen=True)
class Case:
    domain: str
    split: str
    area: str
    audience: str
    label: str
    key: str
    text: str

    @property
    def problem(self) -> bool:
        return self.label[0] == "P"


@lru_cache(maxsize=1)
def load_cases() -> tuple[Case, ...]:
    """The labelled example sentences in resources/benchmark/cases.txt."""
    out, head = [], ("", {})
    for line in resource("benchmark/cases.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            name, rest = line[1:].split("]", 1)
            head = (name, dict(part.strip().split(": ", 1) for part in rest.split("|")))
            continue
        tag, text = line.split(": ", 1)
        label, _, key = tag.partition(" ")
        domain, info = head
        out.append(Case(domain, info["split"], info["area"], info["audience"], label, key, text))
    return tuple(out)


@lru_cache(maxsize=1)
def _patterns() -> dict[str, re.Pattern[str]]:
    words = yaml.safe_load(resource("signals.yaml").read_text(encoding="utf-8"))
    return {g: re.compile(r"(?<!\w)(?:" + "|".join(words[g]) + r")(?!\w)") for g in GROUPS}


def features(text: str) -> list[float]:
    lower = text.lower()  # twice as fast as patterns that ignore case
    hits = [min(len(pattern.findall(lower)), 4) / 2 for pattern in _patterns().values()]
    length = min(math.log(max(len(text.split()), 1)) / 4, 1.5)
    return [*hits, float(text.rstrip().endswith("?")), length, float("[link]" in text)]


class Ridge:
    """Least squares with a penalty. Both classes weigh the same, whatever their size."""

    def __init__(self, x: np.ndarray, y: np.ndarray, penalty: np.ndarray):
        self.mean = x.mean(0)
        design = np.c_[x - self.mean, np.ones(len(x))]
        weight = np.where(y, 0.5 / y.sum(), 0.5 / (~y).sum()) * len(y)
        gram = (design * weight[:, None]).T @ design + np.diag(np.r_[penalty, 1e-6])
        self.beta = np.linalg.solve(gram, (design * weight[:, None]).T @ np.where(y, 1.0, -1.0))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) @ self.beta[:-1] + self.beta[-1]


class ProblemModel:
    """Scores above zero look like problems, below zero like something else."""

    def __init__(self, embedder: Embedder | None = None, cases: tuple[Case, ...] | None = None):
        cases = load_cases() if cases is None else cases
        texts = [c.text for c in cases]
        target = np.array([c.problem for c in cases])
        words = np.array([features(t) for t in texts])
        self.words = Ridge(words, target, np.full(words.shape[1], 1.0))
        self.embedder = embedder
        self.meaning: Ridge | None = None
        if embedder is not None:
            vectors = embedder.embed(texts)
            penalty = np.r_[np.full(vectors.shape[1], 2.0), np.full(words.shape[1], 3.0)]
            self.meaning = Ridge(np.c_[vectors, words], target, penalty)

    def by_words(self, feature_rows: np.ndarray) -> np.ndarray:
        return self.words(feature_rows)

    def by_meaning(self, vectors: np.ndarray, feature_rows: np.ndarray) -> np.ndarray:
        if self.meaning is None:
            return self.words(feature_rows)
        return self.meaning(np.c_[vectors, feature_rows])

    def best_passage(self, title: str, body: str) -> tuple[str, list[float], float]:
        """The part of a long text that looks most like a problem, with its features and score."""
        text = f"{title}\n{body}".strip() if title else body
        if len(text.split()) <= PASSAGE_WORDS * 1.3:
            row = features(text)
            return text, row, float(self.words(np.array([row]))[0])
        passages = [f"{title}\n{part}" if title else part for part in _passages(body, PASSAGE_WORDS, overlap=True)]
        rows = np.array([features(p) for p in passages])
        scores = self.words(rows)
        best = int(scores.argmax())
        return passages[best], rows[best].tolist(), float(scores[best])

    def shorten(self, text: str, room: int) -> str:
        """The beginning of a long text and the parts of the rest that look most like a problem, in their own order."""
        if len(text) <= room:
            return text
        head = text[: room // 2].rsplit(" ", 1)[0]
        parts = _passages(text[len(head) :], PART_WORDS)
        rows = np.array([features(p) for p in parts])
        scores = self.by_meaning(self.embedder.embed(parts), rows) if self.embedder else self.words(rows)
        chosen: list[int] = []
        left = room - len(head)
        for i in np.argsort(-scores, kind="stable").tolist():
            if len(parts[i]) + len(LEFT_OUT) <= left:
                chosen.append(i)
                left -= len(parts[i]) + len(LEFT_OUT)
        out, following = head, 0
        for i in sorted(chosen):
            out += (" " if i == following else LEFT_OUT) + parts[i]
            following = i + 1
        return out if following == len(parts) else out + LEFT_OUT.rstrip()


def _passages(text: str, words: int, overlap: bool = False) -> list[str]:
    """Passages of whole sentences, about `words` words each. Longer sentences are cut.

    With overlap, each passage starts about half a passage after the one before, so nothing is cut in all of them.
    """
    pieces: list[list[str]] = []
    for sentence in _SENTENCE.findall(text[:MAX_CHARS]):
        found = sentence.split()
        pieces += [found[i : i + words] for i in range(0, len(found), words)]
    out, start = [], 0
    while start < len(pieces):
        end, size = start, 0
        while end < len(pieces) and (end == start or size + len(pieces[end]) <= words):
            size += len(pieces[end])
            end += 1
        out.append(" ".join(word for piece in pieces[start:end] for word in piece))
        if end == len(pieces):
            break
        moved = 0
        while start < end and (not overlap or moved < words / 2):
            moved += len(pieces[start])
            start += 1
    return out or [text[:1000]]


class TopicWords:
    """Counts words from the plan in a text. Rare words weigh more. Used before the slower meaning comparison."""

    def __init__(self, phrases: list[str], sample: list[str]):
        stems = Counter(self.stem(w) for p in phrases for w in re.findall(r"[^\W\d_]{4,}", p.lower()))
        stems = {s for s in stems if s and s not in COMMON}
        self._pattern = re.compile(r"(?<!\w)(" + "|".join(sorted(map(re.escape, stems), key=len, reverse=True)) + ")")
        self.empty = not stems
        seen: Counter[str] = Counter()
        for text in sample:
            seen.update(self._find(text))
        self.weight = {s: math.log((len(sample) + 1) / (seen[s] + 1)) + 0.2 for s in stems}

    @staticmethod
    def stem(word: str) -> str:
        if word in COMMON:
            return ""
        return word[: max(4, len(word) - 3)] if len(word) > 6 else word

    def _find(self, text: str) -> set[str]:
        return set() if self.empty else set(self._pattern.findall(text.lower()))

    def __call__(self, text: str) -> float:
        return sum(self.weight.get(s, 0.0) for s in self._find(text))


def topic_score(vectors: np.ndarray, phrases: np.ndarray) -> np.ndarray:
    """Closeness to the topic: the mean of the two best matching phrases, which beat the single best in our test."""
    if not len(vectors) or not len(phrases):
        return np.zeros(len(vectors))
    sims = vectors @ phrases.T
    if sims.shape[1] == 1:
        return sims[:, 0]
    return np.sort(sims, axis=1)[:, -2:].mean(1)


class Standard:
    """Puts values on a common scale: how many standard deviations from what is normal in `usual`."""

    def __init__(self, usual: np.ndarray):
        self.mean = usual.mean(0)
        self.spread = np.where((spread := usual.std(0)) > 1e-9, spread, 1.0)

    def __call__(self, values: np.ndarray) -> np.ndarray:
        return (values - self.mean) / self.spread


class ReadingOrder:
    """One score from three signals: problem by meaning, topic by meaning and topic by words (the columns).

    `usual` holds the same signals for texts drawn at random. Texts that were already chosen for their words would
    give a wrong picture of what is normal, and the words too little weight.
    """

    def __init__(self, usual: np.ndarray, topic_weight: float):
        self.weight = topic_weight
        self.parts = Standard(usual)
        self.topic = Standard(self.parts(usual)[:, 1:].sum(1))

    def __call__(self, signals: np.ndarray) -> np.ndarray:
        parts = self.parts(signals)
        return (1 - self.weight) * parts[:, 0] + self.weight * self.topic(parts[:, 1:].sum(1))
