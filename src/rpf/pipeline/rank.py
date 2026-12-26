"""Step 7: frequency, severity and rank. Plain arithmetic, no model. The same input always gives the same result.

docs/method.md explains the scales. Frequency and severity are computed separately and only then combined.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

import numpy as np

from rpf.db import Db
from rpf.pipeline.clean import month_of
from rpf.pipeline.job import Job

# What people lose, how lasting it is, and how it feels. The feeling weighs least: an angry tone is not severity.
IMPACT = ("time", "money", "productivity", "harm", "goal")
LASTING = ("recurrence", "duration", "no_solution")
DIMENSIONS = (*IMPACT, *LASTING, "frustration")
PART_WEIGHTS = {"impact": 0.70, "lasting": 0.22, "feeling": 0.08}
# Harm to people and giving up a goal weigh more than lost minutes at the same level.
IMPACT_WEIGHT = {"time": 1.0, "money": 1.1, "productivity": 0.9, "harm": 1.2, "goal": 1.2}
# Pull toward this level when few people have stated a dimension, as if one silent average person were added.
PRIOR_LEVEL, PRIOR_PEOPLE = 1.5, 1.0
# Sites are not alike. How sure the app must be of that before it adjusts for it, in people on each site.
PRIOR_ON_SITE = 1

SEVERITY_WORDS = ((66, "very_high"), (52, "high"), (27, "moderate"), (0, "low"))

PURPOSE_WEIGHTS = {
    "general": {"frequency": 0.35, "severity": 0.35, "consequences": 0.15, "spread": 0.15},
    "business": {"frequency": 0.30, "severity": 0.30, "consequences": 0.25, "spread": 0.15},
    "product": {"frequency": 0.40, "severity": 0.25, "consequences": 0.20, "spread": 0.15},
    "understanding": {"frequency": 0.40, "severity": 0.25, "consequences": 0.10, "spread": 0.25},
}


def level_to_score(level: float) -> float:
    """1, 2 and 3 become 17, 50 and 83."""
    return (level - 0.5) / 3 * 100


def severity(people: list[dict[str, int]]) -> dict[str, Any]:
    """`people` holds the dimensions each person states. Returns score, how much is known, and the parts."""
    stated: dict[str, list[int]] = defaultdict(list)
    for person in people:
        for dim, level in person.items():
            stated[dim].append(level)
    level = {
        dim: (sum(values) + PRIOR_LEVEL * PRIOR_PEOPLE) / (len(values) + PRIOR_PEOPLE) for dim, values in stated.items()
    }
    # A dimension that a single person out of many mentions says less about the problem as a whole.
    common = {dim: min(1.0, 2 * len(values) / max(len(people), 1)) for dim, values in stated.items()}

    impacts = sorted(
        (
            level_to_score(level[d]) * IMPACT_WEIGHT[d] * (0.5 + 0.5 * common[d])
            for d in IMPACT if d in level
        ),
        reverse=True,
    )  # fmt: skip
    neutral = level_to_score(PRIOR_LEVEL)
    # The worst loss decides most, the second worst adds to it.
    first = impacts[0] if impacts else neutral * 0.6
    second = impacts[1] if len(impacts) > 1 else neutral * 0.5
    impact = 0.75 * first + 0.25 * second
    lasting = np.mean([level_to_score(level[d]) if d in level else neutral for d in LASTING])
    feeling = level_to_score(level["frustration"]) if "frustration" in level else neutral
    total = (
        PART_WEIGHTS["impact"] * impact + PART_WEIGHTS["lasting"] * lasting + PART_WEIGHTS["feeling"] * feeling
    )  # fmt: skip
    # Stretch the used range (about 15 to 85) to 0 to 100.
    score = min(max((total - 15) / 70 * 100, 0.0), 100.0)
    return {
        "score": round(float(score), 1),
        "known": round(len(level) / len(DIMENSIONS), 2),
        "parts": [
            {
                "dim": d,
                "level": round(sum(stated[d]) / len(stated[d]), 1) if d in stated else None,
                "people": len(stated[d]),
                "levels": [stated[d].count(n) for n in (1, 2, 3)],
            }
            for d in DIMENSIONS
        ],
    }


def severity_word(score: float) -> str:
    """The word for a score. The limits fit the hand-judged examples in resources/benchmark/severity.yaml."""
    return next(word for limit, word in SEVERITY_WORDS if score >= limit)


def balanced(people: int, on_site: dict[str, int], read: dict[str, int]) -> float:
    """How many people there would be if the same number of texts had been read on every site.

    A large site would otherwise decide which problems are common. With a single site this is the number of people.
    Every site is given one more person, and the number of texts in which one person is usually found. So a lone voice
    on a small site never counts as more than one and a half.
    """
    read = {site: texts for site, texts in read.items() if texts}
    found, total = sum(on_site.values()), sum(read.values())
    if len(read) < 2 or not found:
        return people
    more = PRIOR_ON_SITE * total / found
    rates = [(on_site.get(site, 0) + PRIOR_ON_SITE) / (texts + more) for site, texts in read.items()]
    return round(total * sum(rates) / len(rates), 1)


def frequency(people: float, most: float) -> float:
    """Logarithmic: the step from 3 to 6 people matters as much as from 30 to 60. 30 people or more can give 100."""
    return round(100 * math.log1p(people) / math.log1p(max(30, most)), 1)


def spread(discussions: int, subs: int, most_discussions: int, read_subs: int) -> float:
    by_discussion = math.log1p(discussions) / math.log1p(max(20, most_discussions))
    by_sub = subs / max(read_subs, 1)
    return round(100 * (0.6 * by_discussion + 0.4 * by_sub), 1)


def evidence_level(people: int, discussions: int, minimum: int) -> str:
    if people < minimum:
        return "insufficient"
    if people >= max(10, 2 * minimum) and discussions >= 5:
        return "strong"
    if people >= max(5, minimum) and discussions >= 3:
        return "moderate"
    return "weak"


def evidence_factor(people: int, minimum: int) -> float:
    """0.5 for a single person, 1.0 from three times the user's minimum. Thin evidence can never top the list."""
    return round(0.5 + 0.5 * min(1.0, max(people - 1, 0) / max(3 * minimum - 1, 1)), 3)


def trend(hits: dict[str, int], read: dict[str, int]) -> dict[str, Any]:
    """Compare the share of texts with the problem in the first and second half of the period.

    Shares are used and not counts, since the material often has more texts from some months than from others.
    """
    months = sorted(m for m in read if m and read[m] >= 5)
    series = [{"month": m, "hits": hits.get(m, 0), "read": read[m]} for m in sorted(m for m in read if m)]
    total = sum(hits.get(m, 0) for m in months)
    if len(months) < 4 or total < 12:
        return {"status": "unknown", "series": series}
    half = len(months) // 2
    a, b = months[:half], months[len(months) - half :]
    x1, n1 = sum(hits.get(m, 0) for m in a), sum(read[m] for m in a)
    x2, n2 = sum(hits.get(m, 0) for m in b), sum(read[m] for m in b)
    pooled = (x1 + x2) / (n1 + n2)
    error = math.sqrt(max(pooled * (1 - pooled), 1e-9) * (1 / n1 + 1 / n2))
    z = (x2 / n2 - x1 / n1) / error
    status = "rising" if z > 1.96 else "falling" if z < -1.96 else "no_clear_change"
    return {
        "status": status, "series": series, "first": round(x1 / n1, 4), "second": round(x2 / n2, 4), "z": round(z, 2),
    }  # fmt: skip


def person_of(row: Any) -> str:
    """Texts without a known author count as one person per discussion."""
    return row["author"] or f"?{row['thread']}"


def counted(row: Any) -> bool:
    """General claims ("everybody knows that...") are shown but do not count as people with the problem."""
    return row["kind"] == "problem" and row["holder"] != "general"


def pods(rows: Iterable[Any]) -> list[list[tuple[str, int]]]:
    """Every counted person once, in one of the discussions they wrote in, with how hard they are hit.

    The pictures in the report draw this: a dot for each person, a capsule for each discussion. How hard someone is hit
    is the highest level among what they lose, and 0 when they say nothing about a loss.
    """
    hit: dict[str, int] = {}
    threads: dict[str, dict[str, None]] = defaultdict(dict)
    for row in rows:
        if counted(row):
            who, dims = person_of(row), json.loads(row["data"])["severity"]
            hit[who] = max(hit.get(who, 0), *(dims.get(d, 0) for d in IMPACT))
            threads[row["thread"]][who] = None
    # A person who wrote in several discussions is drawn in the one that would otherwise stand empty.
    placed: dict[str, list[str]] = {}
    left = set(hit)
    written_in = Counter(who for people in threads.values() for who in people)
    for thread, people in sorted(threads.items(), key=lambda item: len(item[1])):
        if free := [who for who in people if who in left]:
            placed[thread] = [min(free, key=lambda who: written_in[who])]
            left.discard(placed[thread][0])
    for thread, people in threads.items():
        rest = [who for who in people if who in left]
        placed.setdefault(thread, []).extend(rest)
        left.difference_update(rest)
    out = [sorted(((who, hit[who]) for who in people), key=lambda one: -one[1]) for people in placed.values() if people]
    return sorted(out, key=lambda pod: (-len(pod), [-level for _, level in pod]))


def measure(rows: Iterable[Any], base: dict[str, Any]) -> dict[str, Any]:
    """Count one problem. `rows` are its mentions joined with their texts."""
    rows = list(rows)
    problem = [r for r in rows if r["kind"] == "problem"]
    own = [r for r in problem if counted(r)]
    people: dict[str, dict[str, int]] = {}
    emotions: dict[str, str] = {}
    concrete: set[str] = set()
    for row in own:
        data = json.loads(row["data"])
        who = person_of(row)
        dims = people.setdefault(who, {})
        for dim, level in data["severity"].items():
            dims[dim] = max(dims.get(dim, 0), level)
        if data["emotion"] != "neutral":
            emotions.setdefault(who, data["emotion"])
        if data["consequence"] or any(data["severity"].get(d, 0) >= 2 for d in IMPACT):
            concrete.add(who)
    subs: dict[str, set[str]] = defaultdict(set)
    months: Counter[str] = Counter()
    for n in {r["n"]: r for r in own}.values():
        months[month_of(n["created"])] += 1
    for row in own:
        subs[row["sub"]].add(person_of(row))
    per_sub = [
        {
            "name": name, "people": len(who), "read": base["read_by_sub"].get(name, 0),
            "per_100": round(100 * len(who) / max(base["read_by_sub"].get(name, 0), 1), 1),
        }
        for name, who in subs.items()
    ]  # fmt: skip
    result = severity(list(people.values()))
    texts = {r["n"] for r in problem}
    site_of = base.get("sites", {})
    # Someone who writes in two communities on the same site is one person there.
    on_site: dict[str, set[str]] = defaultdict(set)
    read_on: Counter[str] = Counter()
    for name, who in subs.items():
        on_site[site_of.get(name, "")] |= who
    for name, count in base["read_by_sub"].items():
        read_on[site_of.get(name, "")] += count
    return {
        "mentions": len(texts),
        "authors": len(people),
        "balanced": balanced(len(people), {site: len(who) for site, who in on_site.items()}, read_on),
        "authors_known": all(r["author"] for r in own),
        "general": len({r["n"] for r in problem if r["holder"] == "general"} - {r["n"] for r in own}),
        "discussions": len({r["thread"] for r in own}),
        "subreddits": sorted(per_sub, key=lambda s: (-s["people"], s["name"])),
        "share_of_read": round(len(texts) / max(base["read"], 1), 4),
        "indirect_share": round(sum(not r["explicit"] for r in own) / max(len(own), 1), 2),
        "opposite": len({person_of(r) for r in rows if r["kind"] == "opposite"}),
        "consequences_score": round(100 * len(concrete) / max(len(people), 1), 1),
        "severity": result["score"],
        "severity_known": result["known"],
        "severity_parts": result["parts"],
        "emotions": [{"name": e, "people": c} for e, c in Counter(emotions.values()).most_common(4)],
        "trend": trend(months, base["read_by_month"]),
    }  # fmt: skip


def add_scores(items: list[dict[str, Any]], profile: str, ranking: str, minimum: int, read_subs: int) -> None:
    """Add the scores that compare problems with each other. All problems in an analysis share one scale."""
    # Analyses from before several sites could be read have no balanced number.
    people = [i.get("balanced", i["authors"]) for i in items]
    most = max(people, default=0)
    most_discussions = max((i["discussions"] for i in items), default=0)
    weights = PURPOSE_WEIGHTS[profile]
    for item, many in zip(items, people, strict=True):
        item["frequency"] = frequency(many, most)
        item["spread"] = spread(item["discussions"], len(item["subreddits"]), most_discussions, read_subs)
        item["evidence_level"] = evidence_level(item["authors"], item["discussions"], minimum)
        item["evidence_factor"] = evidence_factor(item["authors"], minimum)
        values = {
            "frequency": item["frequency"], "severity": item["severity"],
            "consequences": item["consequences_score"], "spread": item["spread"],
        }  # fmt: skip
        if ranking == "combined":
            item["parts"] = {k: round(w * values[k] * item["evidence_factor"], 1) for k, w in weights.items()}
        else:
            item["parts"] = {ranking: round(values[ranking] * item["evidence_factor"], 1)}
        item["score"] = round(sum(item["parts"].values()), 1)


def order(item: dict[str, Any]) -> tuple[Any, ...]:
    """Sort key. Problems without enough evidence come last whatever their score is."""
    return (
        item["evidence_level"] == "insufficient", -item["score"], -item["authors"], -item["severity"], item["id"],
    )  # fmt: skip


def material(job: Job) -> dict[str, Any]:
    """How much was read, in total, per forum and per month, and which site each forum belongs to."""
    by_sub, by_month = Counter(), Counter()
    sites = {name.lower(): site for site, names in job.sites().items() for name in names}
    for row in job.run.query(
        "SELECT sub, CASE WHEN created=0 THEN '' ELSE strftime('%Y-%m', created, 'unixepoch') END month, COUNT(*) c "
        "FROM docs WHERE label IS NOT NULL AND label<>'!' GROUP BY sub, month"
    ):
        by_sub[row["sub"]] += row["c"]
        by_month[row["month"]] += row["c"]
    return {
        "read": sum(by_sub.values()), "read_by_sub": dict(by_sub), "read_by_month": dict(by_month),
        "sites": {name: sites.get(name.lower(), "") for name in by_sub},
    }  # fmt: skip


MENTION_SQL = (
    "SELECT m.id, m.n, m.kind, m.fit, m.holder, m.explicit, m.statement, m.quote, m.data, m.problem, d.author, "
    "d.thread, d.sub, d.created FROM mentions m JOIN docs d ON d.n=m.n WHERE m.dropped IS NULL "
)


def rank(job: Job) -> None:
    request, run = job.request, job.run
    base = material(job)
    run.set("material", base)
    items: dict[str, list[dict[str, Any]]] = {"core": [], "adjacent": []}
    for problem in run.query("SELECT id, kind FROM problems WHERE kind<>'main' ORDER BY id"):
        rows = run.query(MENTION_SQL + "AND m.problem=? ORDER BY m.id", (problem["id"],))
        items[problem["kind"]].append({"id": problem["id"], **measure(rows, base)})
    profile = job.plan.purpose_profile
    read_subs = len(base["read_by_sub"])
    add_scores(items["core"] + items["adjacent"], profile, request.ranking, request.min_evidence, read_subs)
    with run.tx() as con:
        con.execute("DELETE FROM problems WHERE kind='main'")
        for kind in ("core", "adjacent"):
            for place, item in enumerate(sorted(items[kind], key=order), 1):
                number = item.pop("id")
                ranked = place if item["evidence_level"] != "insufficient" else None
                con.execute("UPDATE problems SET measures=?, rank=? WHERE id=?", (json.dumps(item), ranked, number))
        if request.mode == "validate":
            _whole_problem(job, con, base, profile, read_subs)
    enough = sum(i["evidence_level"] != "insufficient" for i in items["core"])
    people = {person_of(m) for m in main_mentions(run) if counted(m)}
    job.count(ranked=enough, weak=len(items["core"]) - enough, people=len(people))


def main_mentions(run: Db) -> list[Any]:
    """Every mention of the core problems, for and against. In a validation this is the problem the user asked about."""
    inside = "(SELECT id FROM problems WHERE kind='core')"
    return run.query(
        MENTION_SQL + f"AND ((m.kind='problem' AND m.problem IN {inside}) OR (m.kind='opposite' AND "
        f"(m.fit='core' OR m.problem IN {inside}))) ORDER BY m.id"
    )


def _whole_problem(job: Job, con: Any, base: dict[str, Any], profile: str, read_subs: int) -> None:
    """In a validation, all core mentions together are the problem that the user asked about."""
    item = {"id": 0, **measure(main_mentions(job.run), base)}
    add_scores([item], profile, "combined", job.request.min_evidence, read_subs)
    item.pop("id")
    item["verdict"] = verdict(item, job.request.min_evidence)
    con.execute(
        "INSERT INTO problems(kind,title,definition,measures) VALUES('main',?,?,?)",
        (job.plan.title, job.plan.interpretation, json.dumps(item)),
    )


def verdict(item: dict[str, Any], minimum: int) -> str:
    """Fixed rules, so that the answer never depends on how a model feels about the question."""
    people, against = item["authors"], item["opposite"]
    if people < minimum:
        return "contradicted" if against >= max(minimum, 3) else "insufficient"
    if against >= people:
        return "mixed"
    if people >= max(10, 2 * minimum) and item["discussions"] >= 5:
        return "supported" if against <= 0.3 * people else "mixed"
    return "some_support"
