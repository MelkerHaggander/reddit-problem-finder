"""Steps 3 and 4: collect the material, then leave out noise and give every text a first, free score."""

from __future__ import annotations

import math
import random
import re
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import numpy as np

from rpf.paths import resource
from rpf.pipeline.job import Job
from rpf.pipeline.plan import period_filter
from rpf.text import clean
from rpf.text.lang import guess_language
from rpf.text.signals import ProblemModel

PAGE = 5000
# Weight of the topic against the problem signals. Measured on the labelled cases, see docs/results.md.
TOPIC_WEIGHT = {"discover": 0.5, "validate": 0.85}
# Words of four letters or more that say nothing about the topic.
_COMMON = frozenset(resource("common_words.txt").read_text(encoding="utf-8").split())


def month_of(created: int) -> str:
    return datetime.fromtimestamp(created, UTC).strftime("%Y-%m") if created else ""


def collect(job: Job) -> None:
    """Fetch through Reddit's API when that is the source, then record what the material covers."""
    if job.request.source == "reddit":
        from rpf.sources.reddit_api import fetch

        fetch(job)
    where, params = period_filter(job)
    months: Counter[str] = Counter()
    totals = Counter()
    first = last = 0
    for dataset_id in job.dataset_ids():
        for sub in _chosen(job):
            rows = job.dataset(dataset_id).query(
                f"SELECT CASE WHEN created=0 THEN '' ELSE strftime('%Y-%m', created, 'unixepoch') END month, kind, "
                f"COUNT(*) docs, MIN(NULLIF(created,0)) first, MAX(created) last FROM docs "
                f"WHERE sub=? AND {where} GROUP BY month, kind",
                (sub, *params),
            )
            for row in rows:
                months[row["month"]] += row["docs"]
                totals["posts" if row["kind"] == 0 else "comments"] += row["docs"]
                if row["last"]:
                    first = min(first or row["first"], row["first"])
                    last = max(last, row["last"])
    undated = months.pop("", 0)
    request = job.request
    wanted = _months(request.start_ts, request.end_ts)
    job.run.set(
        "coverage", {"first": first, "last": last, "undated": undated, "months": {m: months[m] for m in wanted}}
    )
    job.count(posts=totals["posts"], comments=totals["comments"])
    if undated:
        job.notice("undated", texts=undated)
    empty = [m for m in wanted if not months[m]]
    if first and empty:
        job.notice("period_gaps", missing=len(empty), months=len(wanted), first=_day(first), last=_day(last))


def _day(created: int) -> str:
    return datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%d")


def _months(start: int, end: int) -> list[str]:
    a, b = datetime.fromtimestamp(start, UTC), datetime.fromtimestamp(end, UTC)
    out, year, month = [], a.year, a.month
    while (year, month) <= (b.year, b.month):
        out.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def _chosen(job: Job) -> list[str]:
    return [s["name"] for s in job.run.get("subreddits") if s["chosen"]]


class TopicWords:
    """Counts words from the plan in a text. Rare words weigh more. Used before the slower meaning comparison."""

    def __init__(self, phrases: list[str], sample: list[str]):
        stems = Counter(self.stem(w) for p in phrases for w in re.findall(r"[^\W\d_]{4,}", p.lower()))
        stems = {s for s in stems if s and s not in _COMMON}
        self._pattern = re.compile(
            r"(?<!\w)(" + "|".join(sorted(map(re.escape, stems), key=len, reverse=True)) + ")", re.I
        )
        self.empty = not stems
        seen: Counter[str] = Counter()
        for text in sample:
            seen.update(self._find(text))
        self.weight = {s: math.log((len(sample) + 1) / (seen[s] + 1)) + 0.2 for s in stems}

    @staticmethod
    def stem(word: str) -> str:
        if word in _COMMON:
            return ""
        return word[: max(4, len(word) - 3)] if len(word) > 6 else word

    def _find(self, text: str) -> set[str]:
        return set() if self.empty else {m.lower() for m in self._pattern.findall(text)}

    def __call__(self, text: str) -> float:
        return sum(self.weight.get(s, 0.0) for s in self._find(text))


def _sample(job: Job, wanted: int = 1500) -> list[str]:
    where, params = period_filter(job)
    out: list[str] = []
    for dataset_id in job.dataset_ids():
        for sub in _chosen(job):
            rows = job.dataset(dataset_id).query(
                f"SELECT title, body FROM docs WHERE sub=? AND {where} LIMIT 3000", (sub, *params)
            )
            out += [f"{r['title']}\n{r['body']}"[:3000] for r in rows]
            if len(out) > wanted * 20:
                break
    random.Random(1).shuffle(out)
    return out[:wanted]


def filter_texts(job: Job) -> None:
    """Drop noise only. Whether a text describes a problem is never a reason to drop it here."""
    request, plan = job.request, job.plan
    sample = [clean.tidy(t) for t in _sample(job)]
    model = ProblemModel()
    topic = TopicWords([*plan.topic_phrases, *plan.problem_phrases, *plan.search_queries, request.subject()], sample)
    problem_scale = _scale([model.best_passage("", t)[2] for t in sample])
    topic_scale = _scale([topic(t) for t in sample])
    weight = TOPIC_WEIGHT[request.mode]

    counts: Counter[str] = Counter()
    languages: Counter[str] = Counter()
    total = max(sum(job.run.get("coverage")["months"].values()) + job.run.get("coverage")["undated"], 1)
    kinds = {"posts": (0,), "comments": (1,), "both": (0, 1)}[request.content]
    where, params = period_filter(job)
    thread_topic: dict[str, float] = {}
    job.run.execute("DELETE FROM docs")
    for dataset_id in job.dataset_ids():
        db = job.dataset(dataset_id)
        for sub in _chosen(job):
            created = rowid = -1
            while True:
                job.stop_if_cancelled()
                rows = db.query(
                    f"SELECT rowid, * FROM docs WHERE sub=? AND {where} AND (created, rowid) > (?, ?) "
                    f"ORDER BY created, rowid LIMIT {PAGE}",
                    (sub, *params, created, rowid),
                )
                if not rows:
                    break
                created, rowid = rows[-1]["created"], rows[-1]["rowid"]
                keep = []
                for row in rows:
                    counts["seen"] += 1
                    title, body = clean.tidy(row["title"]), clean.tidy(row["body"])
                    text = f"{title}\n{body}".strip()
                    if row["kind"] == 0:
                        about = topic(text[:4000])
                        thread_topic[row["id"]] = about
                    if row["kind"] not in kinds:
                        counts["other_kind"] += 1
                        continue
                    words = clean.word_count(text)
                    if words < 4:
                        counts["too_short"] += 1
                        continue
                    if clean.looks_like_ad(text):
                        counts["ads"] += 1
                        continue
                    language = guess_language(text)
                    languages[language or "unknown"] += 1
                    # An unsure guess never removes a text.
                    if request.language != "all" and language not in ("", request.language):
                        counts["other_language"] += 1
                        continue
                    if row["kind"] == 1:
                        about = max(topic(text[:4000]), 0.7 * thread_topic.get(row["post_id"], 0.0))
                    signal = model.best_passage(title, body)[2]
                    prior = (1 - weight) * _z(signal, problem_scale) + weight * _z(about, topic_scale)
                    keep.append((
                        row["id"], dataset_id, row["kind"], row["sub"], row["author"], row["created"], row["post_id"],
                        row["parent_id"], row["xpost"] or row["post_id"],
                        clean.content_hash(text) if words >= 8 else None, round(about, 4), round(prior, 4),
                    ))  # fmt: skip
                added = _insert(job, keep)
                counts["kept"] += added
                counts["duplicates"] += len(keep) - added
                job.count(filtered=dict(counts))
                job.progress(counts["seen"] / total)
    job.count(filtered=dict(counts), languages=dict(languages), kept=counts["kept"])


def _insert(job: Job, rows: list[tuple[Any, ...]]) -> int:
    with job.run.tx() as con:
        start = con.total_changes
        con.executemany(
            "INSERT OR IGNORE INTO docs(id,dataset,kind,sub,author,created,post_id,parent_id,thread,hash,topic,prior) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        return con.total_changes - start


def _scale(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 1.0
    array = np.array(values)
    return float(array.mean()), float(max(array.std(), 1e-6))


def _z(value: float, scale: tuple[float, float]) -> float:
    return (value - scale[0]) / scale[1]
