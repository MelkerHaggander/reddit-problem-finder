"""Step 8: analyse the top problems from their sources, then check every sentence against those sources."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel

from rpf.llm.gateway import BadOutput
from rpf.llm.providers import rough_tokens
from rpf.models import Claim
from rpf.pipeline import prompts
from rpf.pipeline.clean import month_of
from rpf.pipeline.job import Job
from rpf.pipeline.rank import MENTION_SQL, main_mentions, person_of
from rpf.sources import places

log = logging.getLogger("rpf")

SECTIONS = (
    "description", "arises", "who", "situations", "causes", "short_term", "long_term", "coping", "solutions",
    "shortcomings", "contradictions", "opportunities",
)  # fmt: skip
Section = Literal[
    "description", "arises", "who", "situations", "causes", "short_term", "long_term", "coping", "solutions",
    "shortcomings", "contradictions", "opportunities",
]  # fmt: skip
EVIDENCE = {"quick": 15, "standard": 25, "deep": 35}
EXCERPT = 420


class DeepClaim(BaseModel):
    section: Section
    text: str
    evidence: list[str]
    kind: Literal["observation", "interpretation", "hypothesis"]


class Deep(BaseModel):
    claims: list[DeepClaim]
    missing: list[str]


class Verdict(BaseModel):
    n: int
    verdict: Literal["supported", "partly", "unsupported"]


class Support(BaseModel):
    verdicts: list[Verdict]


OverallSection = Literal["summary", "themes", "links", "root_causes", "hard", "opportunities"]


class OverallClaim(BaseModel):
    section: OverallSection
    text: str
    evidence: list[str]
    kind: Literal["observation", "interpretation", "hypothesis"]


class Answer(BaseModel):
    n: int
    answered: Literal["yes", "partly", "no"]
    text: str
    evidence: list[str]


class Overall(BaseModel):
    claims: list[OverallClaim]
    answers: list[Answer]


# Evidence ----------------------------------------------------------------------------------------------------


def whole(title: str | None, body: str | None) -> str:
    """Title and text on one line. A full stop keeps them apart when the title has no end mark of its own."""
    title, body = (title or "").strip(), (body or "").strip()
    if title and body and title[-1] not in ".!?:":
        title += "."
    return f"{title} {body}".strip()


def excerpt(text: str, quote: str, size: int = EXCERPT) -> str:
    """The quote with the words around it."""
    plain = re.sub(r"\s+", " ", text)
    if len(plain) <= size:
        return plain
    at = max(plain.lower().find(re.sub(r"\s+", " ", quote).lower()[:60]), 0)
    start = max(0, at - (size - min(len(quote), size)) // 2)
    piece = plain[start : start + size]
    if start:
        piece = "... " + piece.split(" ", 1)[-1]
    if start + size < len(plain):
        piece = piece.rsplit(" ", 1)[0] + " ..."
    return piece


def evidence_for(job: Job, rows: list[Any], wanted: int) -> list[dict[str, Any]]:
    """A spread of sources: different people, discussions and months first, informative texts before thin ones."""

    def informative(row: Any) -> float:
        data = json.loads(row["data"])
        facts = sum(1 for k in ("situation", "consequence", "cause", "solution", "shortcoming") if data[k])
        return facts + 0.3 * len(data["severity"]) + (1.0 if row["holder"] == "self" else 0.0)

    problem = sorted((r for r in rows if r["kind"] == "problem"), key=lambda r: (-informative(r), r["id"]))
    against = sorted((r for r in rows if r["kind"] == "opposite"), key=lambda r: (-informative(r), r["id"]))
    chosen: list[Any] = []
    for group, room in ((against, max(wanted // 6, 2)), (problem, wanted)):
        people, threads, months, sites = Counter(), Counter(), Counter(), Counter()
        pool, picked = list(group), []
        while pool and len(picked) < room:
            best = min(
                pool,
                key=lambda r: (
                    people[person_of(r)], threads[r["thread"]] > 2, months[month_of(r["created"])] > wanted // 4,
                    sites[places.site_of(r["sub"])] > wanted // 2, -informative(r), r["id"],
                ),
            )  # fmt: skip
            pool.remove(best)
            picked.append(best)
            people[person_of(best)] += 1
            threads[best["thread"]] += 1
            months[month_of(best["created"])] += 1
            sites[places.site_of(best["sub"])] += 1
        chosen = picked + chosen if group is problem else picked
    writers: dict[str, int] = {}
    out = []
    for row in chosen[: wanted + 4]:
        doc = job.run.one("SELECT title, body FROM docs WHERE n=?", (row["n"],))
        data = json.loads(row["data"])
        out.append({
            "id": f"m{row['id']}", "sub": row["sub"], "month": month_of(row["created"]) or "?",
            "writer": writers.setdefault(person_of(row), len(writers) + 1), "opposite": row["kind"] == "opposite",
            "text": excerpt(whole(doc["title"], doc["body"]), row["quote"]), "quote": row["quote"],
            "statement": row["statement"], "who": data["who"],
            **{k: data[k] for k in ("situation", "consequence", "cause", "solution", "shortcoming")},
        })  # fmt: skip
    return out


# Checks ------------------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def numbers_missing(claim: str, sources: str) -> list[str]:
    """Numbers in a claim that stand in none of its sources."""
    known = {n.replace(",", ".") for n in _NUMBER.findall(sources)}
    return [n for n in _NUMBER.findall(claim) if n.replace(",", ".") not in known]


def check_claims(
    job: Job, claims: list[Any], evidence: dict[str, dict[str, Any]], tally: Counter[str]
) -> list[tuple[Any, Claim]]:
    """Keep only claims that hold: known sources, no invented numbers, and a second model that agrees."""
    kept: list[tuple[Any, Claim]] = []
    for claim in claims:
        tally["claims"] += 1
        ids = [i for i in dict.fromkeys(claim.evidence) if i in evidence]
        if not claim.text.strip() or not ids:
            tally["no_source"] += 1
            continue
        if numbers_missing(claim.text, " ".join(evidence[i]["text"] for i in ids)):
            tally["unknown_number"] += 1
            continue
        kind = "hypothesis" if claim.section == "opportunities" else claim.kind
        kept.append((claim, Claim(text=claim.text.strip()[:600], kind=kind, evidence=ids)))
    # Ideas are not in the sources by nature. They stay marked as hypotheses.
    to_check = [(i, c) for i, (raw, c) in enumerate(kept, 1) if raw.section != "opportunities"]
    verdicts = _support(job, [{"n": i, "text": c.text, "evidence": c.evidence} for i, c in to_check], evidence)
    out = []
    for number, (raw, claim) in enumerate(kept, 1):
        if raw.section == "opportunities":
            tally["ideas"] += 1
            out.append((raw, claim))
            continue
        verdict = verdicts.get(number)
        if verdict is None:
            tally["not_checked"] += 1
        elif verdict == "unsupported":
            tally["unsupported"] += 1
            continue
        elif verdict == "partly":
            tally["partly"] += 1
            claim.support = "partly"
            if claim.kind == "observation":
                claim.kind = "interpretation"
        else:
            tally["supported"] += 1
            claim.support = "supported"
        out.append((raw, claim))
    return out


def _support(job: Job, claims: list[dict[str, Any]], evidence: dict[str, dict[str, Any]]) -> dict[int, str]:
    if not claims:
        return {}
    cited = [evidence[i] for i in dict.fromkeys(i for c in claims for i in c["evidence"])]
    user = prompts.support_user(claims, cited)
    size = rough_tokens(user) + rough_tokens(prompts.SUPPORT_SYSTEM) + 1500 + 15 * len(claims)
    if size > job.request_limit("bulk") and len(claims) > 1:
        half = len(claims) // 2
        return {**_support(job, claims[:half], evidence), **_support(job, claims[half:], evidence)}
    try:
        answer = job.gateway.call(
            "bulk", "support", prompts.SUPPORT_SYSTEM.strip(), user, Support,
            max_tokens=1500 + 15 * len(claims), items=len(claims), context={"claims": claims, "evidence": cited},
        )  # fmt: skip
    except BadOutput as exc:
        log.warning("Support check not usable: %s", exc.kind)
        return {}
    return {v.n: v.verdict for v in answer.verdicts}


# Analysis ----------------------------------------------------------------------------------------------------


def _targets(job: Job) -> list[Any]:
    """The problems that get a deep analysis."""
    if job.request.mode == "validate":
        main = job.run.one("SELECT * FROM problems WHERE kind='main'")
        measures = json.loads(main["measures"])
        return [main] if measures["authors"] + measures["opposite"] >= 2 else []
    return job.run.query(
        "SELECT * FROM problems WHERE kind='core' AND rank IS NOT NULL ORDER BY rank LIMIT ?", (job.request.top_n,)
    )


def mentions_of(job: Job, problem: Any) -> list[Any]:
    if problem["kind"] == "main":
        return main_mentions(job.run)
    return job.run.query(MENTION_SQL + "AND m.problem=? ORDER BY m.id", (problem["id"],))


def analyse(job: Job, problem: Any) -> dict[str, Any]:
    wanted = EVIDENCE[job.request.depth] + (10 if problem["kind"] == "main" else 0)
    system = prompts.deep_system(job.request)
    max_tokens = 9000
    room = job.request_limit("strong")
    if room < 20000:
        max_tokens = min(max_tokens, room // 2)
    rows = mentions_of(job, problem)
    facts = {"id": f"p{problem['id']}", "title": problem["title"], "definition": problem["definition"]}
    while True:
        evidence = evidence_for(job, rows, wanted)
        user = prompts.deep_user(job.request, job.plan, facts, evidence)
        if wanted <= 5 or rough_tokens(system + user) + 700 + max_tokens <= room:
            break
        wanted = int(wanted * 0.7)
    by_id = {item["id"]: item for item in evidence}

    def check(answer: Deep) -> str | None:
        cited = [i for c in answer.claims for i in c.evidence]
        if not answer.claims:
            return "there must be at least one claim"
        if cited and sum(i not in by_id for i in cited) > 0.3 * len(cited):
            return f"evidence must use the ids in the input, for example {next(iter(by_id))}"
        return None

    tally: Counter[str] = Counter()
    try:
        answer = job.gateway.call(
            "strong", "deep", system, user, Deep, max_tokens=max_tokens, items=1, check=check,
            context={"problem": facts, "evidence": evidence, "language": job.request.report_language},
        )  # fmt: skip
    except BadOutput as exc:
        log.warning("Deep analysis not usable: %s", exc.kind)
        job.notice("deep_failed")
        return {"claims": {}, "missing": [], "evidence": [e["id"] for e in evidence], "tally": {}, "failed": True}
    sections: dict[str, list[dict[str, Any]]] = {}
    for raw, claim in check_claims(job, answer.claims, by_id, tally):
        sections.setdefault(raw.section, []).append(claim.model_dump())
    return {
        "claims": sections, "missing": [m.strip()[:300] for m in answer.missing if m.strip()][:5],
        "evidence": [e["id"] for e in evidence], "tally": dict(tally),
    }  # fmt: skip


def deepdive(job: Job) -> None:
    targets = _targets(job)
    todo = [t for t in targets if not t["deep"]]
    done = len(targets) - len(todo)
    job.count(deep_total=len(targets), deep_done=done)
    for problem, result in job.in_parallel(lambda t: analyse(job, t), todo):
        job.run.execute("UPDATE problems SET deep=? WHERE id=?", (json.dumps(result), problem["id"]))
        done += 1
        job.count(deep_done=done)
        job.progress(done / (len(targets) + 1), force=True)
    if not job.run.get("overall"):
        job.run.set("overall", overall(job))


def _numbers_line(job: Job, measures: dict[str, Any]) -> str:
    return (
        f"people: {measures['authors']}, discussions: {measures['discussions']}, "
        f"forums: {len(measures['subreddits'])}, opposite experiences: {measures['opposite']}, "
        f"severity: {round(measures['severity'])} of 100, evidence: {measures['evidence_level']}, "
        f"trend: {measures['trend']['status']}"
    )


def overall(job: Job) -> dict[str, Any]:
    """The conclusions across all problems. Built only on claims that passed the check."""
    request, run = job.request, job.run
    material = run.get("material")
    rows = run.query(
        "SELECT * FROM problems WHERE measures<>'{}' "
        "ORDER BY kind='main' DESC, kind='adjacent', rank IS NULL, rank LIMIT 40"
    )
    problems, blocks = [], {}
    for row in rows:
        measures = json.loads(row["measures"])
        deep = json.loads(row["deep"] or "{}")
        if not deep and len(problems) >= request.top_n + 8:
            continue
        claims = [{"section": s, "text": c["text"]} for s, cs in deep.get("claims", {}).items() for c in cs]
        item = {
            "id": f"p{row['id']}", "kind": row["kind"], "title": row["title"], "definition": row["definition"],
            "numbers": _numbers_line(job, measures), "claims": claims,
        }  # fmt: skip
        problems.append(item)
        blocks[item["id"]] = {
            "id": item["id"],
            "text": f"{item['title']}. {item['definition']} {item['numbers']} " + " ".join(c["text"] for c in claims),
        }
    questions = job.plan.questions
    if not problems:
        return {"claims": {}, "answers": [], "tally": {}}
    facts = [f"texts read by a model: {material['read']}", f"forums: {len(material['read_by_sub'])}"]
    system = prompts.overall_system(request, questions)
    user = prompts.overall_user(request, job.plan, facts, problems, questions)
    limit = job.request_limit("strong")
    max_tokens = min(7000, max(limit // 3, 2000))
    while rough_tokens(system + user) + 700 + max_tokens > limit and any(p["claims"] for p in problems):
        for problem in problems:
            problem["claims"] = problem["claims"][: max(len(problem["claims"]) // 2, 0)]
        user = prompts.overall_user(request, job.plan, facts, problems, questions)

    def check(answer: Overall) -> str | None:
        if not any(c.section == "summary" for c in answer.claims):
            return "the summary section is missing"
        return None

    try:
        answer = job.gateway.call(
            "strong", "overall", system, user, Overall, max_tokens=max_tokens, items=1, check=check,
            context={"problems": problems, "questions": questions, "language": request.report_language},
        )  # fmt: skip
    except BadOutput as exc:
        log.warning("Overall conclusions not usable: %s", exc.kind)
        job.notice("overall_failed")
        return {"claims": {}, "answers": [], "tally": {}}
    tally: Counter[str] = Counter()
    # Facts about the material may be used in any claim.
    for block in blocks.values():
        block["text"] += " " + " ".join(facts)
    sections: dict[str, list[dict[str, Any]]] = {}
    for raw, claim in check_claims(job, answer.claims, blocks, tally):
        sections.setdefault(raw.section, []).append(claim.model_dump())
    return {
        "claims": sections,
        "answers": _answers(job, answer.answers, questions, blocks, tally),
        "tally": dict(tally),
    }


def _answers(
    job: Job, answers: list[Answer], questions: list[str], blocks: dict[str, dict[str, Any]], tally: Counter[str]
) -> list[dict[str, Any]]:
    """Answers go through the same checks as claims. One that fails becomes "cannot be answered"."""
    rows = []
    for item in {a.n: a for a in answers if 1 <= a.n <= len(questions)}.values():
        ids = [i for i in dict.fromkeys(item.evidence) if i in blocks]
        rows.append({"n": item.n, "answered": item.answered, "text": item.text.strip()[:900], "evidence": ids})
    claimed = [r for r in rows if r["answered"] != "no" and r["evidence"]]
    verdicts = _support(job, claimed, blocks)
    out = []
    for row in rows:
        level = row["answered"]
        if level != "no":
            sources = " ".join(blocks[i]["text"] for i in row["evidence"])
            verdict = verdicts.get(row["n"], "partly")
            if not row["evidence"] or verdict == "unsupported" or numbers_missing(row["text"], sources):
                tally["answers_rejected"] += 1
                level, row["text"] = "no", ""
            elif verdict == "partly":
                level = "partly"
        out.append({**row, "question": questions[row["n"] - 1], "answered": level})
    answered = {r["n"] for r in rows}
    # A question the model skipped is shown as not answered instead of disappearing.
    out += [
        {"n": n, "question": q, "answered": "no", "text": "", "evidence": []}
        for n, q in enumerate(questions, 1) if n not in answered
    ]  # fmt: skip
    return sorted(out, key=lambda r: r["n"])
