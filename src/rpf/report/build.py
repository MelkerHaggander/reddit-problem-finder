"""Step 9: put the finished analysis together, and check it, in one object that every output is made from."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import chain
from typing import Any

from rpf import __version__
from rpf.llm.registry import builtin_registry
from rpf.models import Claim, ProblemReport, QaCheck, Quote, Report, SeverityPart
from rpf.pipeline.deepdive import evidence_for, excerpt, mentions_of, whole
from rpf.pipeline.detect import find_quote, plain
from rpf.pipeline.estimate import usage
from rpf.pipeline.job import Job
from rpf.pipeline.rank import PURPOSE_WEIGHTS, add_scores, counted, main_mentions, order, person_of, pods
from rpf.report.figures import in_reading_order
from rpf.sources import places

# Quotes shown for each problem when the claims cite fewer.
QUOTES, LINKS = 6, 40
# Rows in the lists of problems that are not described in full.
SHORT_ROWS = 40
BULK_STEPS = ("extract", "members", "support")


def day(created: int | None) -> str:
    return datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%d") if created else ""


def build(job: Job, complete: bool = True) -> Report:
    request, run = job.request, job.run
    language = request.report_language
    # Two of the values are only for the progress page.
    counts = {k: v for k, v in run.get("counts", {}).items() if k not in ("interpretation", "subreddit_names")}
    demo = request.source == "demo"
    rows = run.query("SELECT * FROM problems WHERE measures<>'{}' ORDER BY rank IS NULL, rank, id")
    ids: dict[str, str] = {}
    problems, adjacent, more, weak = [], [], [], []
    shown = request.top_n if request.mode == "discover" else 10
    for row in sorted(rows, key=lambda r: r["kind"] != "main"):
        measures = json.loads(row["measures"])
        name = f"p{row['id']}"
        if row["kind"] == "main":
            ids[name] = "M"
            problems.append(_problem(job, row, measures, "M", demo))
        elif row["rank"] is None:
            ids[name] = f"W{len(weak) + 1}"
            weak.append(_short(job, row, measures, ids[name], demo))
        else:
            ids[name] = f"{'P' if row['kind'] == 'core' else 'A'}{row['rank']}"
            if row["rank"] > shown:
                more.append(_short(job, row, measures, ids[name], demo))
            else:
                target = problems if row["kind"] == "core" else adjacent
                target.append(_problem(job, row, measures, ids[name], demo))

    overall = run.get("overall", {})
    sections = {
        name: [Claim(**{**c, "evidence": [ids[e] for e in c["evidence"] if e in ids]}) for c in claims]
        for name, claims in overall.get("claims", {}).items()
    }
    answers = [
        {**{k: a[k] for k in ("question", "answered", "text")}, "evidence": [ids[e] for e in a["evidence"] if e in ids]}
        for a in overall.get("answers", [])
    ]
    coverage = run.get("coverage", {})
    report = Report(
        id=job.run_id,
        created=datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        app_version=__version__,
        demo=demo,
        complete=complete,
        language=language,
        title=job.plan.title if run.get("plan") else " ".join(request.subject().split())[:120],
        request=request.model_dump(mode="json"),
        plan=job.plan if run.get("plan") else None,
        notices=run.get("notices", []),
        period={
            "start": request.start.isoformat(), "end": request.end.isoformat(),
            "first": day(coverage.get("first")), "last": day(coverage.get("last")),
            "undated": coverage.get("undated", 0), "months": coverage.get("months", {}),
        },
        summary=sections.pop("summary", []),
        verdict=_verdict(rows, counts, request.min_evidence),
        answers=answers,
        problems=problems,
        adjacent=adjacent,
        more=more[:SHORT_ROWS],
        weak=weak[:SHORT_ROWS],
        overall=sections,
        method=_method(job, counts),
        usage={**usage(job.app, job.run_id), "budget": request.budget_usd},
    )  # fmt: skip
    report.qa = _checks(job, report, overall)
    return report


def _verdict(rows: Iterable[Any], counts: dict[str, Any], minimum: int) -> dict[str, Any] | None:
    for row in rows:
        if row["kind"] == "main":
            m = json.loads(row["measures"])
            return {
                "code": m["verdict"], "people": m["authors"], "discussions": m["discussions"],
                "against": m["opposite"], "read": counts.get("read", 0), "minimum": minimum,
                "strong": max(10, 2 * minimum),
            }  # fmt: skip
    return None


def _quote(row: Any, number: int, demo: bool, person: int | None = None) -> Quote:
    link = "" if demo else places.link(row["sub"], row["post_id"], row["id_text"])
    return Quote(
        id=str(number), text=row["quote"], context=plain(excerpt(row["text"], row["quote"])),
        summary=row["statement"], sub=row["sub"], date=day(row["created"]),
        link=link, indirect=not row["explicit"], opposite=row["kind"] == "opposite", person=person,
    )  # fmt: skip


def _with_ids(job: Job, mentions: list[Any]) -> dict[str, dict[str, Any]]:
    """Mentions together with their text and the ids that a link needs."""
    out = {}
    for row in mentions:
        doc = job.run.one("SELECT id, post_id, title, body FROM docs WHERE n=?", (row["n"],))
        text = whole(doc["title"], doc["body"])
        out[f"m{row['id']}"] = {**dict(row), "id_text": doc["id"], "post_id": doc["post_id"], "text": text}
    return out


def _problem(job: Job, row: Any, measures: dict[str, Any], name: str, demo: bool) -> ProblemReport:
    deep = json.loads(row["deep"] or "{}")
    rows = mentions_of(job, row)
    mentions = _with_ids(job, rows)
    sections = deep.get("claims", {})
    cited = [e for claims in sections.values() for c in claims for e in c["evidence"] if e in mentions]
    shown = list(dict.fromkeys(cited))
    if len(shown) < QUOTES:
        shown += [e["id"] for e in evidence_for(job, rows, QUOTES) if e["id"] not in shown][: QUOTES - len(shown)]
    numbers = {mention: str(i) for i, mention in enumerate(shown, 1)}
    claims = {
        section: [Claim(**{**c, "evidence": [numbers[e] for e in c["evidence"] if e in numbers]}) for c in items]
        for section, items in sections.items()
    }
    used = {mentions[m]["thread"] for m in shown}
    links: dict[str, str] = {}
    for item in mentions.values():
        if item["thread"] not in used and not demo:
            links.setdefault(item["thread"], places.link(item["sub"], item["post_id"], item["post_id"]))
    groups = pods(rows)
    dots = {who: number for number, (who, _) in enumerate(chain.from_iterable(groups))}
    writer = {m: dots[person_of(mentions[m])] if counted(mentions[m]) else None for m in shown}
    fields = {k: v for k, v in measures.items() if k in ProblemReport.model_fields and k != "severity_parts"}
    problem = ProblemReport(
        **fields,
        id=name,
        rank=row["rank"],
        title=row["title"],
        definition=row["definition"],
        kind=row["kind"],
        description=claims.pop("description", []),
        pods=_levels(groups),
        severity_parts=[SeverityPart(**p) for p in measures["severity_parts"]],
        sections=claims,
        missing=deep.get("missing", []),
        quotes=[_quote(mentions[m], int(numbers[m]), demo, writer[m]) for m in shown],
        links=[link for link in links.values() if link][:LINKS],
        deep=bool(sections),
        deep_failed=deep.get("failed", False),
    )
    return in_reading_order(problem)


def _levels(groups: list[list[tuple[str, int]]]) -> list[list[int]]:
    """The people behind a problem without their codes. Only how hard each one is hit reaches the report."""
    return [[level for _, level in group] for group in groups]


def _short(job: Job, row: Any, measures: dict[str, Any], name: str, demo: bool) -> dict[str, Any]:
    rows = [r for r in mentions_of(job, row) if r["kind"] == "problem"]
    first = next(iter(_with_ids(job, rows[:1]).values()))
    return {
        "id": name, "rank": row["rank"], "title": row["title"], "definition": row["definition"], "kind": row["kind"],
        **{k: measures[k] for k in ("authors", "discussions", "frequency", "severity", "evidence_level", "score")},
        "pods": _levels(pods(rows)),
        "quote": _quote(first, 1, demo).model_dump(),
    }  # fmt: skip


def _method(job: Job, counts: dict[str, Any]) -> dict[str, Any]:
    run, request = job.run, job.request
    subs = run.get("subreddits", [])
    chosen = [s for s in subs if s["chosen"]]
    read = {name.lower(): n for name, n in run.get("material", {}).get("read_by_sub", {}).items()}
    fields = ("name", "source", "size", "why", "by_user", "docs", "relevance", "first_person", "members")
    kept = {r[0].lower(): r[1] for r in run.query("SELECT sub, COUNT(*) FROM docs GROUP BY sub")}
    models: dict[str, list[str]] = {"bulk": [], "strong": []}
    registry = job.settings.registry()
    for row in job.app.query(
        "SELECT DISTINCT step, provider, model FROM llm_usage WHERE run_id=? AND provider<>'demo'", (job.run_id,)
    ):
        provider = registry.providers.get(row["provider"]) or builtin_registry().providers.get(row["provider"])
        name = provider.models[row["model"]].name if provider and row["model"] in provider.models else row["model"]
        role = "bulk" if row["step"] in BULK_STEPS else "strong"
        if name not in models[role]:
            models[role].append(name)
    names = {r["id"]: r["name"] for r in job.app.query("SELECT id, name FROM datasets")}
    forums = [
        {
            "docs": kept.get(s["name"].lower(), 0), **{k: s[k] for k in fields if s.get(k) is not None},
            "read": read.get(s["name"].lower(), 0),
        }
        for s in chosen
    ]  # fmt: skip
    return {
        "source": request.source,
        "files": [names[d] for d in request.datasets if d in names] if request.source == "files" else [],
        "sources": _sources_read(job, forums) if request.source == "forums" else [],
        "counts": counts,
        "reading": run.get("reading", {}),
        "subreddits": forums,
        "not_chosen": [s["name"] for s in subs if not s["chosen"]][:12],
        "not_chosen_count": max(counts.get("subreddits_available", len(subs)) - len(chosen), 0),
        "models": models,
        "ranking": request.ranking,
        "purpose": job.plan.purpose_profile if run.get("plan") else "general",
        "weights": PURPOSE_WEIGHTS[job.plan.purpose_profile] if run.get("plan") else {},
        "min_evidence": request.min_evidence,
        "depth": request.depth,
    }  # fmt: skip


def _sources_read(job: Job, forums: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The open sources that gave texts, and how many people in each describe the problems."""
    people: dict[str, set[str]] = {}
    for mention in main_mentions(job.run):
        if counted(mention):
            people.setdefault(places.source_of(mention["sub"]), set()).add(person_of(mention))
    out = []
    for source in places.SOURCES:
        own = [f for f in forums if places.source_of(f["name"]) == source and f["docs"]]
        if own:
            out.append({
                "name": source, "forums": len(own), "docs": sum(f["docs"] for f in own),
                "read": sum(f["read"] for f in own), "people": len(people.get(source, ())),
                "sites": len({places.site_of(f["name"]) for f in own if f["read"]}),
            })  # fmt: skip
    return out


# Checks ------------------------------------------------------------------------------------------------------


def _checks(job: Job, report: Report, overall: dict[str, Any]) -> list[QaCheck]:
    """Look at the finished report once more with fresh counts. Nothing here trusts an earlier step."""
    run = job.run
    tally = run.get("mention_tally", {})
    out = []

    # Every quote stands word for word in its source.
    bad = 0
    for row in run.query(
        "SELECT m.quote, d.title, d.body FROM mentions m JOIN docs d ON d.n=m.n WHERE m.dropped IS NULL"
    ):
        source = f"{row['title'] or ''}\n{row['body'] or ''}"
        bad += not row["quote"] or find_quote(row["quote"], source) == ""
    dropped = tally.get("quote_not_found", 0)
    total = tally.get("mentions", 0)
    out.append(
        QaCheck(id="quotes", ok=bad == 0, values={"ok": total - dropped - bad, "total": total, "dropped": dropped})
    )

    # Each person once per problem.
    wrong = 0
    for row in run.query("SELECT * FROM problems WHERE measures<>'{}'"):
        rows = mentions_of(job, row)
        people = {person_of(m) for m in rows if counted(m)}
        wrong += not len(people) == json.loads(row["measures"])["authors"] == sum(map(len, pods(rows)))
    removed = run.get("counts", {}).get("filtered", {}).get("duplicates", 0)
    out.append(QaCheck(id="counting", ok=wrong == 0, values={"duplicates": removed, "wrong": wrong}))

    grouping = run.get("grouping")
    if grouping:
        out.append(QaCheck(id="members", ok=True, values={k: grouping[k] for k in ("checked", "moved")}))

    claims: Counter[str] = Counter(overall.get("tally", {}))
    for row in run.query("SELECT deep FROM problems WHERE deep IS NOT NULL"):
        claims.update(json.loads(row["deep"])["tally"])
    if claims["claims"]:
        gone = claims["no_source"] + claims["unknown_number"] + claims["unsupported"]
        out.append(QaCheck(id="claims", ok=claims["not_checked"] == 0, values={
            "total": claims["claims"] - claims["ideas"], "ideas": claims["ideas"],
            "supported": claims["supported"], "partly": claims["partly"], "dropped": gone,
            "unchecked": claims["not_checked"],
        }))  # fmt: skip

    count, missing = _sources(report)
    out.append(QaCheck(id="sources", ok=missing == 0, values={"count": missing or count}))
    if report.problems or report.adjacent:
        out.append(QaCheck(id="order", ok=_order_holds(job)))
    probe = (run.get("reading") or {}).get("probe") or {}
    if probe.get("read"):
        out.append(QaCheck(id="missed", values=probe))
    return out


def _sources(report: Report) -> tuple[int, int]:
    """Source references in the report, and how many of them point at nothing."""
    count = missing = 0
    for problem in [*report.problems, *report.adjacent]:
        known = {q.id for q in problem.quotes}
        for claim in [*problem.description, *(c for cs in problem.sections.values() for c in cs)]:
            count += len(claim.evidence)
            missing += sum(e not in known for e in claim.evidence) + (not claim.evidence)
    known = {p.id for p in [*report.problems, *report.adjacent]} | {s["id"] for s in [*report.more, *report.weak]}
    for claim in [*report.summary, *(c for cs in report.overall.values() for c in cs)]:
        count += len(claim.evidence)
        missing += sum(e not in known for e in claim.evidence) + (not claim.evidence)
    return count, missing


def _order_holds(job: Job) -> bool:
    """Compute scores and order again from the stored counts and compare."""
    request = job.request
    read_subs = len(job.run.get("material", {}).get("read_by_sub", {}))
    rows = job.run.query("SELECT id, kind, rank, measures FROM problems WHERE kind<>'main'")
    stored = {r["id"]: (r["rank"], r["kind"], json.loads(r["measures"])) for r in rows}
    items = [{**m, "id": number, "kind": kind} for number, (_, kind, m) in stored.items()]
    add_scores(items, job.plan.purpose_profile, request.ranking, request.min_evidence, read_subs)
    for kind in ("core", "adjacent"):
        for place, item in enumerate(sorted((i for i in items if i["kind"] == kind), key=order), 1):
            rank, _, before = stored[item["id"]]
            if abs(item["score"] - before["score"]) > 0.05 or rank not in (None, place):
                return False
    return True
