"""Step 6: put mentions of the same underlying problem together.

Local clustering first, set to split rather than merge, then the strong model joins groups that mean the same
thing, and last the cheap model checks that every mention really belongs where it ended up.
"""

from __future__ import annotations

import logging
from collections import deque
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel
from scipy.cluster.hierarchy import fcluster, linkage

from rpf.db import Db
from rpf.embed import Embedder, unit
from rpf.llm.gateway import BadOutput
from rpf.llm.providers import rough_tokens
from rpf.pipeline import prompts
from rpf.pipeline.job import Job

log = logging.getLogger("rpf")

# Cosine distance. Chosen on held-out samples of Banking77, see docs/results.md. Slightly strict on purpose.
THRESHOLD = 0.225
# Word overlap instead of meaning needs a wider net.
THRESHOLD_WORDS = 0.6
MAX_LINKAGE = 5000
SHARE_WRONG_MAX = 0.5


class GroupedProblem(BaseModel):
    existing: str | None
    title: str
    definition: str
    kind: Literal["core", "adjacent"]
    groups: list[str]


class Grouping(BaseModel):
    problems: list[GroupedProblem]
    unrelated: list[str]


class WrongMembers(BaseModel):
    problem: str
    wrong: list[int]


class Membership(BaseModel):
    checks: list[WrongMembers]


def cluster(vectors: np.ndarray, threshold: float = THRESHOLD) -> np.ndarray:
    """Average linkage on cosine distance. Returns one group number per row, starting at 0."""
    n = len(vectors)
    if n < 2:
        return np.zeros(n, dtype=int)
    if n <= MAX_LINKAGE:
        return _linked(vectors, threshold)
    # The table of distances grows with the square of n. Group one part at a time and then join the groups.
    numbers = np.zeros(n, dtype=int)
    centres: list[np.ndarray] = []
    for start in range(0, n, MAX_LINKAGE):
        part = vectors[start : start + MAX_LINKAGE]
        own = cluster(part, threshold)
        numbers[start : start + MAX_LINKAGE] = own + len(centres)
        centres += [part[own == k].mean(0) for k in range(own.max() + 1)]
    return _linked(np.array(centres), threshold)[numbers] if len(centres) <= MAX_LINKAGE else numbers


def _linked(vectors: np.ndarray, threshold: float) -> np.ndarray:
    """The product of two group centres is the mean likeness of their members, so centres keep their length."""
    likeness = vectors.astype(np.float32) @ vectors.T.astype(np.float32)
    distances = np.clip(1 - likeness[np.triu_indices(len(vectors), 1)], 0, None)
    del likeness
    return fcluster(linkage(distances, "average"), threshold, "distance") - 1


def representatives(vectors: np.ndarray, wanted: int = 3) -> list[int]:
    """The most typical row, then the rows least like those already chosen, to show how wide a group is."""
    centre = unit(vectors.mean(0, keepdims=True))[0]
    chosen = [int((vectors @ centre).argmax())]
    while len(chosen) < min(wanted, len(vectors)):
        closest = (vectors @ vectors[chosen].T).max(1)
        candidate = int(closest.argmin())
        if closest[candidate] > 0.97:
            break
        chosen.append(candidate)
    return chosen


def _start(job: Job) -> tuple[list[Any], np.ndarray, list[dict[str, Any]]]:
    """Read all mentions that count and put near copies together, locally.

    Opposite experiences take part too: their statement names the same obstacle, so they land in the problem
    they speak against.
    """
    run = job.run
    run.execute("DELETE FROM problems")
    run.execute("UPDATE mentions SET problem=NULL")
    _number_mentions(run)
    rows = run.query(
        "SELECT m.id, m.kind, m.statement, m.fit, d.author, d.thread FROM mentions m JOIN docs d ON d.n=m.n "
        "WHERE m.fit<>'off' AND m.dropped IS NULL ORDER BY m.id"
    )
    job.count(mentions=sum(r["kind"] == "problem" for r in rows))
    embedder = job.embedder("sentence")
    vectors = embedder.embed([r["statement"] for r in rows])
    return rows, vectors, _local_groups(embedder, rows, vectors)


def _number_mentions(run: Db) -> None:
    """Number the mentions by text. They were stored in the order the model happened to answer, and an analysis
    that is run again must send the same questions and end in the same ranking."""
    with run.tx() as con:
        con.execute("CREATE TEMP TABLE places AS SELECT id, ROW_NUMBER() OVER (ORDER BY n, id) place FROM mentions")
        con.execute("CREATE UNIQUE INDEX temp.places_id ON places(id)")
        con.execute("UPDATE mentions SET id=-(SELECT place FROM places WHERE places.id=mentions.id)")
        con.execute("UPDATE mentions SET id=-id")
        con.execute("DROP TABLE places")


def _local_groups(embedder: Embedder, rows: list[Any], vectors: np.ndarray) -> list[dict[str, Any]]:
    threshold = THRESHOLD_WORDS if embedder.name == "word-overlap" else THRESHOLD
    return _describe(rows, vectors, cluster(vectors, threshold))


def group(job: Job) -> None:
    if job.sources and "reddit" in job.sources:
        _drop_deleted(job)
    rows, vectors, groups = _start(job)
    job.progress(0.3, force=True)
    _consolidate(job, groups, [], 0.3, 0.4)
    checked, wrong, unsure = _check_members(job)
    moved = _place_again(job, rows, vectors, wrong)
    _finish(job)
    job.run.set("grouping", {"groups": len(groups), "checked": checked, "moved": moved, "unsure": unsure})


def group_locally(job: Job) -> None:
    """For a report on an unfinished analysis: the local groups as they are, without any model call."""
    for item in _start(job)[2]:
        _alone(job, item)
    _finish(job)


def _finish(job: Job) -> None:
    """A problem that nobody has is no problem, even if somebody says that they do not have it."""
    run = job.run
    run.execute(
        "DELETE FROM problems WHERE id NOT IN (SELECT problem FROM mentions WHERE kind='problem' AND problem>0)"
    )
    run.execute("UPDATE mentions SET problem=NULL WHERE problem NOT IN (SELECT id FROM problems)")
    job.count(problems=run.value("SELECT COUNT(*) FROM problems", default=0))


def _drop_deleted(job: Job) -> None:
    """Respect deletions: texts that are gone from Reddit since they were fetched are not used.

    Reddit can be asked about a hundred texts at a time. Elsewhere every text would need a call of its own, so there
    the texts are as fresh as the last fetching. They are never kept longer than the user has set.
    """
    ids = [
        r[0]
        for r in job.run.query(
            "SELECT DISTINCT d.id FROM mentions m JOIN docs d ON d.n=m.n "
            "WHERE m.dropped IS NULL AND substr(d.id, 1, 3) IN ('t1_', 't3_')"
        )
    ]
    gone = job.sources.readers["reddit"].deleted(ids)
    for doc_id in gone:
        job.run.execute(
            "UPDATE mentions SET dropped='deleted', quote='' WHERE n=(SELECT n FROM docs WHERE id=?)", (doc_id,)
        )
        job.run.execute("UPDATE docs SET title=NULL, body=NULL, context=NULL WHERE id=?", (doc_id,))
    job.count(deleted=len(gone))


def _describe(rows: list[Any], vectors: np.ndarray, numbers: np.ndarray) -> list[dict[str, Any]]:
    """Groups with their members, largest first, and a few sentences that show what they contain."""
    out = []
    for number in np.unique(numbers):
        members = np.flatnonzero(numbers == number)
        people = {rows[i]["author"] or f"?{rows[i]['thread']}" for i in members}
        shown = [rows[members[i]]["statement"] for i in representatives(vectors[members])]
        adjacent = sum(rows[i]["fit"] == "adjacent" for i in members) > len(members) / 2
        out.append({
            "members": [rows[i]["id"] for i in members], "people": len(people), "statements": shown,
            "kind": "adjacent" if adjacent else "core",
        })  # fmt: skip
    out.sort(key=lambda g: (-g["people"], g["members"][0]))
    for i, item in enumerate(out, 1):
        item["id"] = f"g{i}"
    return out


def _consolidate(job: Job, groups: list[dict[str, Any]], known: list[dict[str, Any]], at: float, span: float) -> None:
    """Ask the strong model which groups mean the same. Large sets go in rounds that build on each other."""
    queue = deque(groups)
    tries: dict[str, int] = {}
    limit = job.request_limit("strong")
    most = 400
    while queue:
        job.stop_if_cancelled()
        system = prompts.group_system(job.request, job.plan, known)
        room = limit - rough_tokens(system) - 400 - 2500
        part: list[dict[str, Any]] = []
        used = 0
        while queue and len(part) < most:
            # The answer needs about 30 tokens for every group: its id and a share of title and definition.
            size = rough_tokens(prompts.group_user([queue[0]])) + 30
            if part and used + size > room:
                break
            used += size
            part.append(queue.popleft())
        ids = {g["id"] for g in part}
        known_ids = {p["id"] for p in known}

        def check(answer: Grouping, ids: set[str] = ids, known_ids: set[str] = known_ids) -> str | None:
            placed = {g for p in answer.problems for g in p.groups} | set(answer.unrelated)
            if wrong := placed - ids:
                return f"unknown group ids: {sorted(wrong)[:5]}"
            if len(ids - placed) > max(2, len(ids) // 10):
                return f"these groups were not placed: {sorted(ids - placed)[:20]}"
            if any(p.existing and p.existing not in known_ids for p in answer.problems):
                return "existing must be null or the id of a problem in the list"
            if any(not p.existing and not (p.title.strip() and p.definition.strip()) for p in answer.problems):
                return "a new problem needs title and definition"
            return None

        try:
            answer = job.gateway.call(
                "strong", "group", system, prompts.group_user(part), Grouping,
                max_tokens=min(2500 + 30 * len(part), 16000), items=len(part), check=check,
                context={"groups": part, "known": known},
            )  # fmt: skip
        except BadOutput as exc:
            log.warning("Grouping answer not usable (%s), %d groups", exc.kind, len(part))
            if len(part) > 8:
                most = len(part) // 2
                queue.extendleft(reversed(part))
                continue
            for item in part:
                _alone(job, item)
            job.notice("grouping_fallback")
            continue
        placed = _store(job, answer, {g["id"]: g for g in part}, known)
        for item in part:
            if item["id"] not in placed:
                tries[item["id"]] = tries.get(item["id"], 0) + 1
                if tries[item["id"]] < 2:
                    queue.append(item)
                else:
                    _alone(job, item)
        job.progress(at + span * (1 - len(queue) / max(len(groups), 1)))


def _store(job: Job, answer: Grouping, part: dict[str, dict[str, Any]], known: list[dict[str, Any]]) -> set[str]:
    placed: set[str] = set()
    with job.run.tx() as con:
        for problem in answer.problems:
            groups = [g for g in dict.fromkeys(problem.groups) if g in part and g not in placed]
            if not groups:
                continue
            placed.update(groups)
            if problem.existing:
                number = int(problem.existing[1:])
            else:
                number = con.execute(
                    "INSERT INTO problems(kind,title,definition) VALUES(?,?,?)",
                    (problem.kind, problem.title.strip()[:160], problem.definition.strip()[:600]),
                ).lastrowid
                known.append({"id": f"p{number}", "title": problem.title, "definition": problem.definition})
            for item in groups:
                con.executemany(
                    "UPDATE mentions SET problem=? WHERE id=?", [(number, m) for m in part[item]["members"]]
                )
        placed.update(g for g in answer.unrelated if g in part)
    return placed


def _alone(job: Job, item: dict[str, Any]) -> None:
    """Fallback without a model: the group becomes a problem of its own, named after its most typical sentence."""
    with job.run.tx() as con:
        number = con.execute(
            "INSERT INTO problems(kind,title,definition) VALUES(?,?,?)",
            (item["kind"], item["statements"][0][:160], item["statements"][0]),
        ).lastrowid
        con.executemany("UPDATE mentions SET problem=? WHERE id=?", [(number, m) for m in item["members"]])


def _check_members(job: Job) -> tuple[int, dict[int, int], int]:
    """Second opinion on every mention in problems with at least two mentions.

    Returns how many were checked, which ones are in the wrong place (mention -> problem), and how many problems
    got an answer that rejected most of the group. That says more about the check than about the group.
    """
    run = job.run
    room = min(job.request_limit("bulk") - rough_tokens(prompts.MEMBER_SYSTEM) - 1800, 12000)
    batches: list[list[dict[str, Any]]] = [[]]
    size = 0
    for row in run.query("SELECT id, title, definition FROM problems ORDER BY id"):
        members = run.query("SELECT id, statement FROM mentions WHERE problem=? ORDER BY id", (row["id"],))
        if len(members) < 2:
            continue
        for start in range(0, len(members), 100):
            piece = {
                "id": f"p{row['id']}", "title": row["title"], "definition": row["definition"],
                "statements": [(m["id"], m["statement"]) for m in members[start : start + 100]],
            }  # fmt: skip
            tokens = rough_tokens(prompts.member_user([piece]))
            if batches[-1] and size + tokens > room:
                batches.append([])
                size = 0
            batches[-1].append(piece)
            size += tokens

    def ask(batch: list[dict[str, Any]]) -> Membership | None:
        try:
            return job.gateway.call(
                "bulk", "members", prompts.MEMBER_SYSTEM, prompts.member_user(batch), Membership,
                max_tokens=1500 + 40 * len(batch), items=sum(len(p["statements"]) for p in batch),
                context={"problems": batch},
            )  # fmt: skip
        except BadOutput as exc:
            log.warning("Membership check not usable: %s", exc.kind)
            return None

    wrong: dict[int, int] = {}
    checked = unsure = 0
    for batch, answer in job.in_parallel(ask, [b for b in batches if b]):
        if answer is None:
            continue
        own = {p["id"]: {m for m, _ in p["statements"]} for p in batch}
        checked += sum(map(len, own.values()))
        for item in answer.checks:
            found = set(item.wrong) & own.get(item.problem, set())
            if found and len(found) > SHARE_WRONG_MAX * len(own[item.problem]):
                unsure += 1
                continue
            wrong.update(dict.fromkeys(found, int(item.problem[1:])))
    job.progress(0.85, force=True)
    return checked, wrong, unsure


def _place_again(job: Job, rows: list[Any], vectors: np.ndarray, wrong: dict[int, int]) -> int:
    """Let the strong model find the right place for mentions that ended up in the wrong problem."""
    if not wrong:
        return 0
    run = job.run
    known = [
        {"id": f"p{r['id']}", "title": r["title"], "definition": r["definition"]}
        for r in run.query("SELECT id, title, definition FROM problems ORDER BY id")
    ]
    run.many("UPDATE mentions SET problem=NULL WHERE id=?", [(m,) for m in wrong])
    picked = [i for i, r in enumerate(rows) if r["id"] in wrong]
    groups = _local_groups(job.embedder("sentence"), [rows[i] for i in picked], vectors[picked])
    _consolidate(job, groups, known, 0.85, 0.15)
    now = {r["id"]: r["problem"] for r in run.query("SELECT id, problem FROM mentions")}
    return sum(now[mention] != before for mention, before in wrong.items())
