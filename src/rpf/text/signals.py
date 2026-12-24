"""How likely is a text to describe a problem? Free and local. Decides the reading order, never what is thrown away.

Two parts: word signals (English and Swedish) and, when a sentence model is available, the meaning of the text.
They are combined by a small ridge regression fitted at start on labelled example sentences written for this
project. No Reddit content is used to fit it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import yaml

from rpf.embed import Embedder
from rpf.paths import resource

GROUPS = ("obstacle", "burden", "workaround", "absence", "self", "calm", "distant")
PASSAGE_WORDS = 70
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*\n?")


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
    return {g: re.compile(r"(?<!\w)(?:" + "|".join(words[g]) + r")(?!\w)", re.I) for g in GROUPS}


def features(text: str) -> list[float]:
    hits = [min(len(pattern.findall(text)), 4) / 2 for pattern in _patterns().values()]
    length = min(np.log(max(len(text.split()), 1)) / 4, 1.5)
    return [*hits, float(text.rstrip().endswith("?")), float(length), float("[link]" in text)]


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
        passages = [f"{title}\n{part}" if title else part for part in _windows(body)]
        rows = np.array([features(p) for p in passages])
        scores = self.words(rows)
        best = int(scores.argmax())
        return passages[best], rows[best].tolist(), float(scores[best])


def _windows(body: str) -> list[str]:
    """Overlapping passages of whole sentences, about PASSAGE_WORDS words each. At most 40."""
    sentences = [s.strip() for s in _SENTENCE.findall(body[:20000]) if s.strip()]
    counts = [len(s.split()) for s in sentences]
    out, start = [], 0
    while start < len(sentences) and len(out) < 40:
        end, words = start, 0
        while end < len(sentences) and (words == 0 or words + counts[end] <= PASSAGE_WORDS):
            words += counts[end]
            end += 1
        piece = " ".join(" ".join(sentences[start:end]).split()[: PASSAGE_WORDS * 2])
        out.append(piece)
        if end >= len(sentences):
            break
        # Step half a passage forward, so nothing is cut in the middle in every window.
        step, moved = start, 0
        while step < end and moved < PASSAGE_WORDS / 2:
            moved += counts[step]
            step += 1
        start = max(step, start + 1)
    return out or [body[:1000]]


def topic_score(vectors: np.ndarray, phrases: np.ndarray) -> np.ndarray:
    """Closeness to the topic: the mean of the two best matching phrases, which beat the single best in our test."""
    if not len(vectors) or not len(phrases):
        return np.zeros(len(vectors))
    sims = vectors @ phrases.T
    if sims.shape[1] == 1:
        return sims[:, 0]
    return np.sort(sims, axis=1)[:, -2:].mean(1)


def standard(values: np.ndarray) -> np.ndarray:
    spread = values.std()
    return (values - values.mean()) / (spread if spread > 1e-9 else 1.0)
