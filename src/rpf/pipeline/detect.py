"""Step 5: let the cheap model read the most promising texts and record the problems in them.

Reading order: a free local score. How far: until the user's depth or budget is reached, or until almost no new
problems turn up. When several sites are read, each gets a part of the reading, and more where problems are found.
A random sample of the unread texts shows what the order may have missed.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel

from rpf.llm.gateway import BadOutput, Paused
from rpf.llm.providers import rough_tokens
from rpf.pipeline import prompts
from rpf.pipeline.clean import TOPIC_WEIGHT
from rpf.pipeline.job import Job
from rpf.sources import places
from rpf.sources.datasets import title_of
from rpf.text import clean
from rpf.text.signals import ReadingOrder, topic_score

log = logging.getLogger("rpf")

# Texts the model reads at most, and the size of the random check.
DEPTH = {
    "quick": {"read": 400, "probe": 40},
    "standard": {"read": 2000, "probe": 80},
    "deep": {"read": 8000, "probe": 150},
}
# Texts compared by meaning for each one that can be read. More took longer without a better order.
SCORED_PER_READ = 4
# Texts drawn at random to learn what is normal in the material.
USUAL = 300
TEXTS_PER_CALL = 20
# Longer texts are sent as their beginning and their most problem-like parts.
TEXT_CHARS = 4000
CHUNK = 200
# Reading limits that keep one long discussion or one very active writer from filling the list.
PER_THREAD, PER_AUTHOR = 25, 5
# Stop reading when two chunks in a row give fewer than this share of texts with a problem that fits.
STOP_BELOW = 0.04
# This part of the reading is split evenly between the sites. The rest goes to where problems turn up.
EVENLY = 0.3

Label = Literal["P", "C", "Q", "J", "H", "T", "X"]
Dimension = Literal[
    "time", "money", "productivity", "harm", "goal", "frustration", "recurrence", "duration", "no_solution"
]
Emotion = Literal["frustration", "anger", "worry", "sadness", "resignation", "confusion", "relief", "neutral"]


class Severity(BaseModel):
    dim: Dimension
    level: Literal[1, 2, 3]


class TextLabel(BaseModel):
    i: int
    label: Label


class Mention(BaseModel):
    i: int
    kind: Literal["problem", "opposite"]
    fit: Literal["core", "adjacent", "off"]
    statement: str
    quote: str
    holder: Literal["self", "observed", "general"]
    direct: bool
    who: str | None
    situation: str | None
    consequence: str | None
    cause: str | None
    solution: str | None
    shortcoming: str | None
    emotion: Emotion
    severity: list[Severity]


class Extraction(BaseModel):
    labels: list[TextLabel]
    mentions: list[Mention]


# Scoring -----------------------------------------------------------------------------------------------------


def score_texts(job: Job) -> None:
    """Compare the most promising texts with the plan by meaning. Local and free."""
    limit = DEPTH[job.request.depth]["read"] * SCORED_PER_READ
    fields = "SELECT n, id, dataset, post_id, kind, topic FROM docs"
    rows = job.run.query(f"{fields} ORDER BY prior DESC, n LIMIT ?", (limit,))
    if not rows:
        return
    judge = Judge(job)
    drawn = draw(job, USUAL, seed=0)
    usual = job.run.query(f"{fields} WHERE n IN ({','.join('?' * len(drawn))})", drawn)
    order = ReadingOrder(judge(usual), TOPIC_WEIGHT[job.request.mode])
    step = 256
    for start in range(0, len(rows), step):
        job.stop_if_cancelled()
        part = rows[start : start + step]
        scores = order(judge(part))
        job.run.many(
            "UPDATE docs SET score=? WHERE n=?", [(float(s), r["n"]) for s, r in zip(scores, part, strict=True)]
        )
        job.progress(0.3 * (start + step) / len(rows))
    job.count(scored=len(rows))


def draw(job: Job, wanted: int, seed: int, unread: bool = False) -> list[int]:
    """Numbers of texts drawn at random. The same material and settings always give the same texts."""
    where = "picked=0 AND n > ?" if unread else "n > ?"
    pages = job.run.pages(f"SELECT n FROM docs WHERE {where} ORDER BY n", (), "n")

    def lot(n: int) -> bytes:
        return hashlib.blake2b(f"{seed}/{n}".encode(), digest_size=8).digest()

    return sorted(heapq.nsmallest(wanted, (row["n"] for page in pages for row in page), key=lot))


class Judge:
    """Three signals for each text: problem by meaning, topic by meaning, topic by words."""

    def __init__(self, job: Job):
        self.job, self.embedder, self.model = job, job.embedder(), job.problem_model()
        plan = job.plan
        phrases = [*plan.problem_phrases, job.request.subject()[:500]]
        # When one problem is investigated, only wordings of that problem count. Otherwise the whole area does.
        if job.request.mode == "discover":
            phrases += plan.topic_phrases
        self.phrases = self.embedder.embed(phrases)
        self.titles: dict[str, float] = {}

    def __call__(self, rows: list[Any]) -> np.ndarray:
        best = [
            self.model.best_passage(clean.tidy(doc["title"]), clean.tidy(doc["body"])) for doc in _load(self.job, rows)
        ]
        vectors = self.embedder.embed([passage for passage, _, _ in best])
        signal = self.model.by_meaning(vectors, np.array([words for _, words, _ in best]))
        about = topic_score(vectors, self.phrases)
        # The title of the discussion tells what a short comment is about.
        self._learn_titles(rows)
        for i, row in enumerate(rows):
            if row["kind"] == 1:
                about[i] = max(about[i], self.titles[row["post_id"]])
        return np.c_[signal, about, [row["topic"] for row in rows]]

    def _learn_titles(self, rows: list[Any]) -> None:
        """One vector per discussion, however many comments it has."""
        new: dict[str, str] = {}
        for row in rows:
            post = row["post_id"]
            if row["kind"] == 1 and post not in self.titles and post not in new:
                if title := clean.tidy(title_of(self.job.dataset(row["dataset"]), post)):
                    new[post] = title
                else:
                    self.titles[post] = -1.0
        if new:
            scores = topic_score(self.embedder.embed(list(new.values())), self.phrases)
            self.titles.update({post: float(s) for post, s in zip(new, scores, strict=True)})


def _load(job: Job, rows: list[Any]) -> list[Any]:
    """Fetch the texts of these rows from their data sets, in the same order."""
    found: dict[str, Any] = {}
    by_set: dict[str, list[str]] = {}
    for row in rows:
        by_set.setdefault(row["dataset"], []).append(row["id"])
    for dataset_id, ids in by_set.items():
        for start in range(0, len(ids), 500):
            part = ids[start : start + 500]
            marks = ",".join("?" * len(part))
            for doc in job.dataset(dataset_id).query(
                f"SELECT id, title, body, parent_id FROM docs WHERE id IN ({marks})", part
            ):
                found[doc["id"]] = doc
    return [found[row["id"]] for row in rows]


# Reading -----------------------------------------------------------------------------------------------------


@dataclass
class Room:
    """What fits in one call to a given model: tokens for the texts plus the space kept free for the answer."""

    texts: int
    tokens: int


ANSWER_BASE, ANSWER_PER_TEXT = 1500, 260


def room_for(limit: int, system_tokens: int) -> Room:
    return Room(texts=TEXTS_PER_CALL, tokens=max(min(limit, 24000) - system_tokens - 600 - ANSWER_BASE, 600))


def answer_tokens(texts: int) -> int:
    return ANSWER_BASE + ANSWER_PER_TEXT * texts


def pick(job: Job, wanted: int, chunk: int, probe: bool = False) -> list[int]:
    """Choose the next texts to read and copy them, with their context, into the analysis."""
    numbers = draw(job, wanted, seed=chunk, unread=True) if probe else _best(job, wanted)
    if not numbers:
        return []
    marks = ",".join("?" * len(numbers))
    rows = job.run.query(f"SELECT n, id, dataset, kind, post_id FROM docs WHERE n IN ({marks})", numbers)
    model = job.problem_model()
    updates = []
    for row, doc in zip(rows, _load(job, rows), strict=True):
        title, body = clean.tidy(doc["title"]), clean.tidy(doc["body"])
        context: dict[str, str] = {}
        if row["kind"] == 1:
            db = job.dataset(row["dataset"])
            if discussion := clean.tidy(title_of(db, row["post_id"])):
                context["discussion"] = discussion[:200]
            # What the comment answers, when that is another comment and not the first text.
            if doc["parent_id"] not in ("", row["post_id"]) and not doc["parent_id"].startswith("t3_"):
                parent = db.one("SELECT body FROM docs WHERE id=?", (doc["parent_id"],))
                if parent:
                    context["answers"] = clean.tidy(parent["body"])[:220].replace("\n", " ")
        body = model.shorten(body, TEXT_CHARS)
        updates.append((chunk, int(probe), title, body, json.dumps(context), row["n"]))
    job.run.many("UPDATE docs SET picked=?, probe=?, title=?, body=?, context=? WHERE n=?", updates)
    return numbers


def _best(job: Job, wanted: int) -> list[int]:
    """The next texts by score, but not too many from the same discussion, the same person or the same site.

    A long thread or a very active writer would otherwise fill the reading list without adding new people.
    """
    used: dict[str, Counter[str]] = {}
    for column in ("thread", "author"):
        counted = job.run.query(f"SELECT {column}, COUNT(*) FROM docs WHERE picked>0 AND {column}<>'' GROUP BY 1")
        used[column] = Counter(dict(tuple(r) for r in counted))
    first: dict[int, None] = {}
    later: dict[int, None] = {}

    def take(forums: list[str], room: int) -> None:
        """The best texts in these forums, or in all of them when none are named."""
        within = f"AND sub COLLATE NOCASE IN ({','.join('?' * len(forums))}) " if forums else ""
        rows = job.run.query(
            f"SELECT n, thread, author FROM docs WHERE picked=0 AND score IS NOT NULL {within}"
            "ORDER BY score DESC, n LIMIT ?",
            (*forums, wanted * 6),
        )
        for row in rows:
            if room <= 0:
                return
            if row["n"] in first:
                continue
            if used["thread"][row["thread"]] >= PER_THREAD or used["author"][row["author"]] >= PER_AUTHOR:
                later[row["n"]] = None
                continue
            first[row["n"]] = None
            room -= 1
            used["thread"][row["thread"]] += 1
            if row["author"]:
                used["author"][row["author"]] += 1

    for forums, room in _shares(job, wanted):
        take(forums, room)
    if len(first) < wanted:
        take([], wanted - len(first))
    return [*first, *(n for n in later if n not in first)][:wanted]


def _shares(job: Job, wanted: int) -> list[tuple[list[str], int]]:
    """How many of the next texts to take from each site, as forums and a number. Empty when there is only one site."""
    sites = job.sites()
    if len(sites) < 2:
        return []
    read, found = Counter(), Counter()
    for row in job.run.query(
        "SELECT d.sub, COUNT(DISTINCT d.n) texts, COUNT(DISTINCT m.n) hits FROM docs d LEFT JOIN mentions m ON m.n=d.n "
        "AND m.kind='problem' AND m.fit<>'off' AND m.dropped IS NULL WHERE d.label IS NOT NULL GROUP BY d.sub"
    ):
        site = places.site_of(row["sub"])
        read[site] += row["texts"]
        found[site] += row["hits"]
    # Before anything is read, all sites are thought to be equally good.
    rate = {site: (found[site] + 2) / (read[site] + 20) for site in sites}
    total = sum(rate.values())
    return [
        (forums, int(wanted * (EVENLY / len(sites) + (1 - EVENLY) * rate[site] / total)))
        for site, forums in sites.items()
    ]


def _batches(job: Job, room: Room) -> list[list[dict[str, Any]]]:
    """Texts that are picked but not read yet, packed into calls."""
    rows = job.run.query(
        "SELECT n, sub, kind, title, body, context FROM docs WHERE picked>0 AND label IS NULL ORDER BY picked, n"
    )
    out: list[list[dict[str, Any]]] = []
    size = 0
    for row in rows:
        text = f"{row['title']}\n{row['body']}".strip()
        item = {
            "n": row["n"], "sub": row["sub"], "kind": "post" if row["kind"] == 0 else "comment", "text": text,
            **json.loads(row["context"] or "{}"),
        }  # fmt: skip
        tokens = rough_tokens(prompts.extract_user([{**item, "i": 1}])) + ANSWER_PER_TEXT
        if not out or len(out[-1]) >= room.texts or size + tokens > room.tokens:
            out.append([])
            size = 0
        out[-1].append(item)
        size += tokens
    return out


def _read(job: Job, system: str, batch: list[dict[str, Any]]) -> list[tuple[int, str, list[Mention]]]:
    """Read one batch. An unusable answer is tried again in halves, down to single texts."""
    texts = [{**item, "i": i} for i, item in enumerate(batch, 1)]

    def check(answer: Extraction) -> str | None:
        got = {label.i for label in answer.labels}
        missing = [t["i"] for t in texts if t["i"] not in got]
        return f"labels are missing for texts {missing[:10]}" if missing else None

    try:
        answer = job.gateway.call(
            "bulk", "extract", system, prompts.extract_user(texts), Extraction,
            max_tokens=answer_tokens(len(texts)), items=len(texts), check=check, context={"texts": texts},
        )  # fmt: skip
    except BadOutput as exc:
        if len(batch) == 1:
            log.warning("One text could not be read by the model: %s", exc.kind)
            return [(batch[0]["n"], "!", [])]
        half = len(batch) // 2
        return _read(job, system, batch[:half]) + _read(job, system, batch[half:])
    labels = {label.i: label.label for label in answer.labels}
    mentions: dict[int, list[Mention]] = {}
    for mention in answer.mentions:
        mentions.setdefault(mention.i, []).append(mention)
    # Only texts labelled as a problem or its opposite can carry mentions.
    return [(t["n"], labels[t["i"]], mentions.get(t["i"], [])[:3] if labels[t["i"]] in "PC" else []) for t in texts]


_SPACE = re.compile(r"\s+")
_QUOTES = str.maketrans({"“": '"', "”": '"', "’": "'", "‘": "'", "–": "-", "—": "-", "…": "...", "\u00a0": " "})


def plain(text: str) -> str:
    """One line with simple quotation marks and dashes, so that a quote can be found whatever the keyboard."""
    return _SPACE.sub(" ", text.translate(_QUOTES)).strip()


def find_quote(quote: str, text: str) -> str:
    """Return the words exactly as they stand in the text, or an empty string if they are not there."""
    source, wanted = plain(text), plain(quote).strip(' "').rstrip(".… ")
    if len(wanted) < 8:
        return ""
    at = source.lower().find(wanted.lower())
    if at >= 0:
        found = source[at : at + len(wanted) + 1].rstrip()
        return found if found[-1:] in ".!?" else source[at : at + len(wanted)]
    # Models sometimes skip a word. Accept the longest unbroken part if it still carries most of the quote.
    words, best = wanted.lower().split(), ""
    low = source.lower()
    for i in range(len(words)):
        for j in range(len(words), i + max(5, int(len(words) * 0.6)) - 1, -1):
            piece = " ".join(words[i:j])
            if len(piece) <= len(best):
                break
            if (at := low.find(piece)) >= 0:
                best = source[at : at + len(piece)]
                break
    return best


def _save(job: Job, results: list[tuple[int, str, list[Mention]]], tally: Counter[str]) -> None:
    with job.run.tx() as con:
        for n, label, mentions in results:
            row = con.execute("SELECT title, body FROM docs WHERE n=?", (n,)).fetchone()
            text = f"{row['title']}\n{row['body']}".strip()
            for mention in mentions:
                quote = find_quote(mention.quote, text)
                dropped = None if quote else "quote_not_found"
                tally["mentions"] += 1
                tally["quote_not_found"] += not quote
                extra = mention.model_dump(
                    include={"who", "situation", "consequence", "cause", "solution", "shortcoming", "emotion"}
                )
                extra["severity"] = {s.dim: s.level for s in mention.severity}
                con.execute(
                    "INSERT INTO mentions(n,kind,fit,holder,explicit,statement,quote,data,dropped) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        n, mention.kind, mention.fit, mention.holder, int(mention.direct),
                        plain(mention.statement)[:300], quote[:400], json.dumps(extra, ensure_ascii=False), dropped,
                    ),
                )  # fmt: skip
            con.execute("UPDATE docs SET label=? WHERE n=?", (label, n))


def read_picked(job: Job, share: float) -> None:
    system = prompts.extract_system(job.request, job.plan)
    room = room_for(job.request_limit("bulk"), rough_tokens(system))
    tally: Counter[str] = Counter(job.run.get("mention_tally", {}))
    for _, results in job.in_parallel(lambda batch: _read(job, system, batch), _batches(job, room)):
        _save(job, results, tally)
        job.run.set("mention_tally", dict(tally))
        _show(job)
        job.progress(share, force=True)


def _show(job: Job) -> None:
    labels = dict(job.run.query("SELECT label, COUNT(*) FROM docs WHERE label IS NOT NULL GROUP BY label"))
    job.count(
        read=sum(labels.values()),
        labels=labels,
        found=job.run.value("SELECT COUNT(*) FROM mentions WHERE kind='problem' AND fit<>'off' AND dropped IS NULL"),
    )


def _yield_of(job: Job, chunk: int) -> float:
    """Share of the texts in a chunk with at least one problem that belongs to the assignment."""
    row = job.run.one(
        "SELECT COUNT(DISTINCT d.n), COUNT(DISTINCT m.n) FROM docs d LEFT JOIN mentions m ON m.n=d.n "
        "AND m.kind='problem' AND m.fit<>'off' AND m.dropped IS NULL WHERE d.picked=? AND d.label IS NOT NULL",
        (chunk,),
    )
    return row[1] / row[0] if row[0] else 0.0


def detect(job: Job) -> None:
    from rpf.pipeline.estimate import texts_within_budget

    if not job.run.get("scored"):
        score_texts(job)
        job.run.set("scored", True)
    depth = DEPTH[job.request.depth]
    planned = min(depth["read"], job.run.value("SELECT COUNT(*) FROM docs", default=0))
    affordable = texts_within_budget(job)
    if affordable < min(planned, 60):
        raise Paused("budget_too_small", texts=affordable, limit=job.request.budget_usd)
    if affordable < planned:
        job.notice("fewer_texts", texts=affordable, planned=planned)
    else:
        # The user may have raised the budget since an earlier attempt.
        job.drop_notice("fewer_texts")
    limit = min(depth["read"], affordable)
    probe_size = min(depth["probe"], max(20, limit // 10))
    limit -= probe_size

    # Finish what an earlier, interrupted round had picked before choosing more.
    read_picked(job, 0.3)
    state = job.run.get("reading", {"chunk": 0, "low": 0, "stopped": None, "probe": None})
    state = _read_in_order(job, state, limit, early_stop=True)
    if state["probe"] is None:
        state = _probe(job, state, probe_size)
        missed = state["probe"]
        # The order looked finished but the random check found plenty. Go on to the limit.
        if state["stopped"] == "few_new" and missed["found"] / max(missed["read"], 1) > 2 * STOP_BELOW:
            state = _read_in_order(job, {**state, "stopped": None}, limit, early_stop=False)
    _show(job)
    job.run.set("reading", state)


def _read_in_order(job: Job, state: dict[str, Any], limit: int, early_stop: bool) -> dict[str, Any]:
    while state["stopped"] is None:
        done = job.run.value("SELECT COUNT(*) FROM docs WHERE picked>0 AND probe=0", default=0)
        if done >= limit:
            state["stopped"] = "limit"
            break
        state["chunk"] += 1
        if not pick(job, min(CHUNK, limit - done), state["chunk"]):
            state["stopped"] = "all_read"
            break
        job.run.set("reading", state)
        read_picked(job, 0.3 + 0.6 * done / limit)
        state["low"] = state["low"] + 1 if _yield_of(job, state["chunk"]) < STOP_BELOW else 0
        if early_stop and state["low"] >= 2:
            state["stopped"] = "few_new"
        job.run.set("reading", state)
    return state


def _probe(job: Job, state: dict[str, Any], size: int) -> dict[str, Any]:
    """Read a random sample of the texts that the order put aside."""
    earlier = job.run.one("SELECT MAX(picked), COUNT(*) FROM docs WHERE probe=1")
    unread = job.run.value("SELECT COUNT(*) FROM docs WHERE picked=0 OR probe=1", default=0)
    if earlier[1]:
        # An interrupted check is finished, not drawn again.
        chunk, drawn = earlier
    else:
        state["chunk"] += 1
        chunk = state["chunk"]
        drawn = len(pick(job, size, chunk, probe=True)) if unread else 0
        job.run.set("reading", state)
    read_picked(job, 0.95)
    found = round(_yield_of(job, chunk) * drawn)
    low, high = wilson(found, drawn) if drawn else (0.0, 0.0)
    state["probe"] = {
        "read": drawn, "found": found, "unread": unread,
        "missed_low": round(low * unread), "missed_high": round(high * unread),
    }  # fmt: skip
    job.run.set("reading", state)
    return state


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 percent interval for a share. Also sensible when hits is 0."""
    if n == 0:
        return 0.0, 1.0
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(centre - half, 0.0), min(centre + half, 1.0)
