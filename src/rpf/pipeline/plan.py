"""Steps 1 and 2: turn the user's words into a plan and choose where to look."""

from __future__ import annotations

import random
from typing import Any

import numpy as np

from rpf.llm.gateway import BadOutput, Paused
from rpf.models import Plan, PlannedSubreddit, clean_sub
from rpf.pipeline import prompts
from rpf.pipeline.job import Job
from rpf.text.clean import tidy
from rpf.text.signals import features, topic_score

# How many subreddits the planning model is shown, and how many sample titles for each.
SHOWN_SUBS, SAMPLE_TITLES = 80, 3
# Texts per subreddit that its content is judged on. With many subreddits there are fewer from each.
SAMPLE_TEXTS, SAMPLE_TEXTS_MIN, SAMPLE_TOTAL = 40, 10, 800
API_SUBS = {"quick": 6, "standard": 12, "deep": 20}


def period_filter(job: Job) -> tuple[str, tuple[int, int]]:
    """Texts without a date are kept. The report says how many there are."""
    return "(created BETWEEN ? AND ? OR created=0)", (job.request.start_ts, job.request.end_ts)


def survey(job: Job) -> list[dict[str, Any]]:
    """What the imported data holds within the period, per subreddit."""
    where, params = period_filter(job)
    found: dict[str, dict[str, Any]] = {}
    for dataset_id in job.request.datasets:
        rows = job.dataset(dataset_id).query(
            f"SELECT sub, COUNT(*) docs, SUM(kind=0) posts, COUNT(DISTINCT author) authors, "
            f"MIN(NULLIF(created,0)) first, MAX(created) last FROM docs WHERE {where} GROUP BY sub",
            params,
        )
        for row in rows:
            sub = found.setdefault(
                row["sub"].lower(),
                {"name": row["sub"], "docs": 0, "posts": 0, "authors": 0, "first": None, "last": 0, "titles": []},
            )
            sub["docs"] += row["docs"]
            sub["posts"] += row["posts"]
            sub["authors"] += row["authors"]
            sub["first"] = min(filter(None, (sub["first"], row["first"])), default=None)
            sub["last"] = max(sub["last"], row["last"])
    return sorted(found.values(), key=lambda s: -s["docs"])


def _samples(job: Job, name: str, wanted: int, seed: int = 0) -> list[dict[str, Any]]:
    """Evenly spread texts from one subreddit. The same data always gives the same sample."""
    where, params = period_filter(job)
    out: list[dict[str, Any]] = []
    for dataset_id in job.dataset_ids():
        db = job.dataset(dataset_id)
        ids = [r[0] for r in db.query(f"SELECT rowid FROM docs WHERE sub=? AND {where} LIMIT 20000", (name, *params))]
        random.Random(f"{name}{seed}").shuffle(ids)
        for start in range(0, min(len(ids), wanted), 200):
            part = ids[start : min(start + 200, wanted)]
            marks = ",".join("?" * len(part))
            out += [dict(r) for r in db.query(f"SELECT kind, title, body FROM docs WHERE rowid IN ({marks})", part)]
    return out[:wanted]


def _titles(job: Job, name: str) -> list[str]:
    texts = _samples(job, name, 24, seed=1)
    titles = [tidy(t["title"]) for t in texts if t["title"]] or [tidy(t["body"])[:80] for t in texts]
    return [t[:90].replace("\n", " ") for t in titles if t][:SAMPLE_TITLES]


def _narrow(job: Job, subs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A dump with hundreds of subreddits does not fit in one question. Keep those closest to the assignment."""
    if len(subs) <= SHOWN_SUBS:
        return subs
    request = job.request
    pool = subs[:2000]
    embedder = job.embedder()
    wish = " ".join(filter(None, (request.subject(), request.audience, request.focus)))[:600]
    texts = [f"{s['name']}: " + "; ".join(_titles(job, s["name"])) for s in pool]
    closeness = embedder.embed(texts) @ embedder.embed([wish])[0]
    wanted = {s.lower() for s in request.include_subs}
    order = sorted(range(len(pool)), key=lambda i: (pool[i]["name"].lower() not in wanted, -closeness[i]))
    return [pool[i] for i in order[:SHOWN_SUBS]]


def _check(plan: Plan) -> str | None:
    if len(plan.problem_phrases) < 4 or len(plan.topic_phrases) < 3:
        return "problem_phrases needs at least 4 entries and topic_phrases at least 3"
    if not plan.title.strip() or not plan.interpretation.strip() or not plan.area.strip():
        return "interpretation and area must not be empty"
    return None


def make_plan(job: Job) -> None:
    subs = survey(job)
    job.run.set("survey", subs)
    if job.request.datasets and not subs:
        raise Paused("no_data_in_period")
    shown = _narrow(job, subs)
    for sub in shown:
        sub["titles"] = _titles(job, sub["name"])
    user = prompts.plan_user(job.request, shown)
    try:
        plan = job.gateway.call(
            "strong", "plan", prompts.PLAN_SYSTEM, user, Plan,
            max_tokens=6000, items=1, check=_check, context={"request": job.request, "available": shown},
        )  # fmt: skip
    except BadOutput as exc:
        raise Paused("plan_failed", message=str(exc)) from None
    limit = lambda items, n: [i.strip()[:300] for i in items if i.strip()][:n]  # noqa: E731
    plan.topic_phrases = limit(plan.topic_phrases, 12)
    plan.problem_phrases = limit(plan.problem_phrases, 20)
    plan.search_queries = limit(plan.search_queries, 12)
    plan.questions = limit(plan.questions, 8)
    plan.exclude = limit(plan.exclude, 12)
    plan.title = plan.title.strip(" .")[:120]
    job.run.set("plan", plan.model_dump())
    job.app.execute("UPDATE runs SET title=? WHERE id=?", (plan.title, job.run_id))
    # Shown while the analysis runs, so that the user can stop early if the words were misread.
    job.count(interpretation=plan.interpretation)


# Subreddits --------------------------------------------------------------------------------------------------


def choose_subreddits(job: Job) -> None:
    candidates = _from_reddit(job) if job.request.source == "reddit" else _from_data(job)
    chosen = [c for c in candidates if c["chosen"]]
    if not chosen:
        raise Paused("no_subreddits")
    job.run.set("subreddits", candidates)
    job.count(subreddits=len(chosen), subreddit_names=[c["name"] for c in chosen][:12])


def _from_data(job: Job) -> list[dict[str, Any]]:
    request, plan = job.request, job.plan
    available = {s["name"].lower(): s for s in job.run.get("survey")}
    planned = {p.name.lower().removeprefix("r/"): p for p in plan.subreddits}
    include = {s.lower() for s in request.include_subs}
    exclude = {s.lower() for s in request.exclude_subs}
    if missing := sorted(s for s in request.include_subs if s.lower() not in available):
        job.notice("subreddits_missing", names=missing)

    if request.sub_mode == "manual":
        wanted = include
    else:
        wanted = include | {name for name in planned if name in available}
        if not wanted:
            # The planning model found nothing suitable. Reading everything beats stopping, but it must be told.
            wanted = set(available)
            job.notice("subreddits_unsure")
    wanted = (wanted & set(available)) - exclude
    # The largest first. Beyond that number the content of a subreddit is not judged, only read.
    largest = sorted(wanted, key=lambda n: (-available[n]["docs"], n))[: SAMPLE_TOTAL // SAMPLE_TEXTS_MIN]
    measured = _measure(job, [available[name]["name"] for name in largest])
    out = []
    for name, sub in available.items():
        entry = {k: v for k, v in sub.items() if k != "titles"}
        by_plan = planned.get(name)
        entry["chosen"] = name in wanted
        entry["by_user"] = name in include
        entry["size"] = by_plan.size if by_plan else None
        entry["why"] = by_plan.why if by_plan else ""
        entry.update(measured.get(name, {}))
        out.append(entry)
    out.sort(key=lambda e: (not e["chosen"], -e.get("relevance", 0), -e["docs"]))
    # A dump can hold thousands of subreddits. The report needs the chosen ones and the largest of the others.
    chosen = [e for e in out if e["chosen"]]
    others = [e for e in out if not e["chosen"]]
    job.count(subreddits_available=len(available))
    return chosen + others[:40]


def _measure(job: Job, names: list[str]) -> dict[str, dict[str, Any]]:
    """Judge each subreddit on its content: how much is on topic, and how much is told in the first person."""
    embedder = job.embedder()
    plan = job.plan
    phrases = embedder.embed([*plan.topic_phrases, *plan.problem_phrases])
    # What the topic is compared with: unrelated everyday sentences give the zero level for this model.
    zero = float(topic_score(embedder.embed(_UNRELATED), phrases).mean())
    each = max(SAMPLE_TEXTS_MIN, min(SAMPLE_TEXTS, SAMPLE_TOTAL // max(len(names), 1)))
    out = {}
    for index, name in enumerate(names):
        job.stop_if_cancelled()
        texts = [tidy(f"{t['title']}\n{t['body']}")[:500] for t in _samples(job, name, each)]
        texts = [t for t in texts if t]
        if texts:
            closeness = topic_score(embedder.embed(texts), phrases)
            rows = np.array([features(t) for t in texts])
            out[name.lower()] = {
                "relevance": round(float(np.clip((closeness.mean() - zero) / max(1 - zero, 0.1), 0, 1)), 3),
                "first_person": round(float((rows[:, 4] > 0).mean()), 3),
                "sampled": len(texts),
            }
        job.progress((index + 1) / len(names))
    return out


_UNRELATED = [
    "The cat slept on the sofa all afternoon.",
    "We watched the football final and ordered pizza.",
    "My sister painted her kitchen blue.",
    "The train ride along the coast was beautiful.",
    "This recipe needs two eggs and some butter.",
    "He finally beat the last boss in the game.",
]


def _from_reddit(job: Job) -> list[dict[str, Any]]:
    """Check which suggested subreddits exist and are active. Needs the user's own approved API access."""
    request, plan = job.request, job.plan
    exclude = {s.lower() for s in request.exclude_subs}
    suggestions: dict[str, PlannedSubreddit | None] = {}
    if request.sub_mode == "auto":
        for item in plan.subreddits:
            if name := clean_sub(item.name):
                suggestions.setdefault(name.lower(), item)
        for name in job.reddit.search_subreddits(plan.search_queries[:4]):
            suggestions.setdefault(name.lower(), None)
    out: dict[str, dict[str, Any]] = {}
    include = {s.lower() for s in request.include_subs}
    names = [*sorted(include), *(n for n in suggestions if n not in include)]
    missing = []
    for index, name in enumerate(names):
        job.stop_if_cancelled()
        if name in exclude:
            continue
        info = job.reddit.look_at(name)
        job.progress((index + 1) / len(names))
        planned = suggestions.get(name)
        if info is None:
            if name in include:
                missing.append(name)
            continue
        out[name] = {
            "name": info["name"], "chosen": False, "by_user": name in include,
            "size": planned.size if planned else None, "why": planned.why if planned else "",
            "members": info["members"], "sample": info["texts"], "posts_per_day": info["posts_per_day"],
        }  # fmt: skip
    if missing:
        job.notice("subreddits_missing", names=missing)
    if out:
        embedder = job.embedder()
        phrases = embedder.embed([*plan.topic_phrases, *plan.problem_phrases])
        zero = float(topic_score(embedder.embed(_UNRELATED), phrases).mean())
        for entry in out.values():
            texts = [tidy(t)[:500] for t in entry.pop("sample") if t.strip()]
            entry["sampled"] = len(texts)
            if texts:
                closeness = float(topic_score(embedder.embed(texts), phrases).mean())
                entry["relevance"] = round(float(np.clip((closeness - zero) / max(1 - zero, 0.1), 0, 1)), 3)
                entry["first_person"] = round(float(np.mean([features(t)[4] > 0 for t in texts])), 3)
    room = max(API_SUBS[request.depth], len(include))
    # Closeness to the topic decides. Activity only separates equals, so a small specialised subreddit can win.
    ranked = sorted(
        out.values(),
        key=lambda e: (not e["by_user"], -e.get("relevance", 0) - 0.02 * min(e["posts_per_day"], 5)),
    )
    for entry in ranked[:room]:
        # The planning model knows what its suggestions are for. A search hit has only its texts to speak for it.
        entry["chosen"] = entry["by_user"] or entry.get("relevance", 0) > (0 if entry["why"] else 0.05)
    return ranked
