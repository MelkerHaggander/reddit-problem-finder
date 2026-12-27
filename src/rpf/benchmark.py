"""`rpf benchmark`: measure the chosen models on labelled texts, with the same prompts and steps as an analysis.

The texts and their labels are made up by the AI assistant that built the tool. The numbers show how models compare on
the same material. They do not say how often the models are right about forums at large.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from rpf import __version__, paths
from rpf.db import Db
from rpf.embed import Embedder
from rpf.llm.gateway import Gateway
from rpf.llm.providers import Adapter
from rpf.llm.simulated import SEVERITY, answers, demo_threads
from rpf.models import AnalysisRequest, Plan, default_period
from rpf.pipeline.detect import read_picked
from rpf.pipeline.estimate import _cost, usage
from rpf.pipeline.group import group
from rpf.pipeline.job import Job, run_dir
from rpf.settings import Settings
from rpf.text.signals import load_cases


@dataclass(frozen=True)
class Item:
    text: str
    # P problem, C opposite experience, Q question, J joke, H hypothetical, T hearsay, X other
    label: str
    indirect: bool = False
    # Which problem it is, for texts labelled P.
    key: str = ""
    severity: dict[str, int] = field(default_factory=dict)
    title: str = ""
    discussion: str = ""
    sub: str = "benchmark"


@dataclass(frozen=True)
class Domain:
    name: str
    area: str
    audience: str
    items: tuple[Item, ...]


def domains() -> list[Domain]:
    """The eight small sets of labelled sentences, and the demo discussions, which also have labelled severity."""
    out = []
    cases = load_cases()
    for name in dict.fromkeys(c.domain for c in cases):
        mine = [c for c in cases if c.domain == name]
        items = tuple(Item(c.text, c.label[0], c.label == "P1", c.key) for c in mine)
        out.append(Domain(name, mine[0].area, mine[0].audience, items))
    threads = demo_threads()
    items = tuple(
        Item(
            text=t["b"], label=t["l"], indirect=bool(t.get("i")), key=t.get("p", ""), sub=t["sub"],
            title=t.get("t", ""), discussion="" if t["is_post"] else threads[t["post"]]["t"],
            severity={SEVERITY[v[0]]: int(v[1]) for v in t.get("v", "").split()},
        )
        for t in threads
    )  # fmt: skip
    texts = answers()["request"]
    out.append(Domain("nursing", texts["area"][1], texts["audience"][1], items))
    return out


def expected_cost(app: Db, settings: Settings, chosen: list[Domain]) -> float:
    bulk, strong = settings.model_ref("bulk"), settings.model_ref("strong")
    texts = sum(len(d.items) for d in chosen)
    problems = sum(i.label == "P" for d in chosen for i in d.items)
    parts = [
        _cost(app, bulk, "extract", texts),
        _cost(app, bulk, "members", problems),
        # One call per domain, whose fixed part weighs more than in an analysis with hundreds of groups.
        _cost(app, strong, "group", problems * 0.5 + 25 * len(chosen)),
    ]
    return sum(p["cost"] for p in parts)


# Running -----------------------------------------------------------------------------------------------------


def run(
    app: Db,
    settings: Settings,
    adapters: Callable[[str], Adapter],
    budget_usd: float,
    chosen: list[Domain],
    embedder: Embedder | None = None,
    told: Callable[[Domain], None] = lambda domain: None,
) -> dict[str, Any]:
    """Read and group every domain. The result is saved next to earlier ones, so that they can be compared."""
    run_id = f"benchmark-{time.strftime('%Y%m%d-%H%M%S')}"
    models = {role: settings.model_ref(role) for role in ("bulk", "strong")}
    gateway = Gateway(app, run_id, models, adapters, budget_usd)  # type: ignore[arg-type]
    started = time.monotonic()
    marks = Marks()
    try:
        for domain in chosen:
            told(domain)
            _run_domain(app, settings, gateway, f"{run_id}-{domain.name}", domain, embedder, marks)
    finally:
        gateway.close()
        for domain in chosen:
            shutil.rmtree(run_dir(f"{run_id}-{domain.name}"), ignore_errors=True)
    used = usage(app, run_id)
    # The next measurement must ask the models again.
    app.execute("DELETE FROM llm_cache WHERE run_id=?", (run_id,))
    result = {
        "date": time.strftime("%Y-%m-%d %H:%M"), "app_version": __version__, "provider": models["bulk"].provider.name,
        "bulk": models["bulk"].model.name, "strong": models["strong"].model.name,
        "domains": [d.name for d in chosen], **marks.summary(),
        "cost": used["cost"], "cached_calls": used["cached_calls"], "tokens_in": used["tokens_in"],
        "tokens_out": used["tokens_out"], "seconds": round(time.monotonic() - started),
        "reading_cost": round(sum(s["cost"] for s in used["steps"] if s["step"] == "extract"), 5),
    }  # fmt: skip
    folder = paths.private_dir(paths.home() / "benchmarks")
    paths.write_private(folder / f"{run_id}.json", json.dumps(result, ensure_ascii=False, indent=1))
    return result


def earlier() -> list[dict[str, Any]]:
    folder = paths.home() / "benchmarks"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("benchmark-*.json"))]


def _run_domain(
    app: Db, settings: Settings, gateway: Gateway, name: str, domain: Domain, embedder: Embedder | None, marks: Marks
) -> None:
    start, end = default_period()
    request = AnalysisRequest(
        mode="discover", area=domain.area, audience=domain.audience, start=start, end=end, report_language="en"
    )  # fmt: skip
    job = Job(app, name, request, settings, gateway, embedder=embedder)
    try:
        plan = Plan(
            title=domain.area, interpretation="", area=domain.area, audience=domain.audience,
            purpose_profile="general", topic_phrases=[domain.area], problem_phrases=[domain.area], search_queries=[],
            subreddits=[], questions=[], exclude=[],
        )  # fmt: skip
        job.run.set("plan", plan.model_dump())
        # Every text counts as a post by a new person. They are marked as chosen, so all of them are read.
        job.run.many(
            "INSERT INTO docs(n,id,dataset,kind,sub,author,created,post_id,parent_id,thread,picked,title,body,context)"
            " VALUES(?,?,'',?,?,?,0,?,'',?,1,?,?,?)",
            [
                (
                    n, f"x_{n}", int(bool(i.discussion)), i.sub, f"a{n}", f"x_{n}", f"x_{n}", i.title, i.text,
                    json.dumps({"discussion": i.discussion} if i.discussion else {}),
                )
                for n, i in enumerate(domain.items, 1)
            ],
        )  # fmt: skip
        read_picked(job, 0.5)
        group(job)
        marks.add(domain, job.run)
    finally:
        job.close()


# Marking -----------------------------------------------------------------------------------------------------


class Marks:
    """Counts over all domains. Kept as counts, so that small domains do not weigh more than large ones."""

    def __init__(self) -> None:
        self.count: Counter[str] = Counter()
        self.mistaken: Counter[str] = Counter()

    def add(self, domain: Domain, run: Db) -> None:
        c = self.count
        labels = dict(tuple(r) for r in run.query("SELECT n, label FROM docs"))
        first: dict[int, Any] = {}
        for row in run.query("SELECT n, kind, problem, data FROM mentions WHERE dropped IS NULL ORDER BY id"):
            if row["kind"] == "problem":
                first.setdefault(row["n"], row)
        c["quotes"] += run.value("SELECT COUNT(*) FROM mentions", default=0)
        c["quotes_missing"] += run.value("SELECT COUNT(*) FROM mentions WHERE dropped='quote_not_found'", default=0)
        placed: list[tuple[str, int]] = []
        for n, item in enumerate(domain.items, 1):
            said = labels.get(n) == "P"
            c["texts"] += 1
            if item.label == "P":
                kind = "indirect" if item.indirect else "direct"
                c[kind] += 1
                c[f"{kind}_found"] += said
                if said and n in first and first[n]["problem"]:
                    placed.append((item.key, first[n]["problem"]))
                if said and n in first and item.severity:
                    self._severity(item.severity, json.loads(first[n]["data"])["severity"])
            else:
                c["false"] += said
                self.mistaken[item.label] += said
                if item.label == "C":
                    c["opposite"] += 1
                    c["opposite_found"] += labels.get(n) == "C"
        for name, value in pairs(placed).items():
            c[name] += value

    def _severity(self, right: dict[str, int], read: dict[str, int]) -> None:
        both = right.keys() & read.keys()
        self.count["dims"] += len(right)
        self.count["dims_read"] += len(read)
        self.count["dims_both"] += len(both)
        self.count["dims_same"] += sum(right[d] == read[d] for d in both)
        self.count["dims_near"] += sum(abs(right[d] - read[d]) <= 1 for d in both)

    def summary(self) -> dict[str, Any]:
        c = self.count
        found = c["direct_found"] + c["indirect_found"]
        precision, recall = share(found, found + c["false"]), share(found, c["direct"] + c["indirect"])
        together, right = share(c["pairs_right"], c["pairs_together"]), share(c["pairs_right"], c["pairs_same"])
        return {
            "texts": c["texts"],
            "problems": c["direct"] + c["indirect"],
            "precision": precision,
            "recall": recall,
            "recall_direct": share(c["direct_found"], c["direct"]),
            "recall_indirect": share(c["indirect_found"], c["indirect"]),
            "opposite_found": share(c["opposite_found"], c["opposite"]),
            "mistaken_for_problem": {k: v for k, v in sorted(self.mistaken.items()) if v},
            "quotes_verbatim": share(c["quotes"] - c["quotes_missing"], c["quotes"]),
            "grouping_precision": together,
            "grouping_recall": right,
            "grouping_f1": balance(together, right),
            "severity_found": share(c["dims_both"], c["dims"]),
            "severity_supported": share(c["dims_both"], c["dims_read"]),
            "severity_same_level": share(c["dims_same"], c["dims_both"]),
            "severity_within_one": share(c["dims_near"], c["dims_both"]),
        }


def share(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def balance(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    return round(2 * precision * recall / (precision + recall), 3) if precision + recall else 0.0


def pairs(placed: Iterable[tuple[Any, Any]]) -> dict[str, int]:
    """Compare a grouping with the right one, pair by pair: two texts together or not."""
    out = {"pairs_right": 0, "pairs_together": 0, "pairs_same": 0}
    for (key_a, group_a), (key_b, group_b) in combinations(list(placed), 2):
        same, together = key_a == key_b, group_a == group_b
        out["pairs_same"] += same
        out["pairs_together"] += together
        out["pairs_right"] += same and together
    return out


def pick_domains(names: list[str]) -> list[Domain]:
    """Raises KeyError with the first unknown name."""
    known = {d.name: d for d in domains()}
    wanted = [n for name in names for n in re.split(r"[,\s]+", name) if n]
    return [known[n] for n in wanted] if wanted else list(known.values())
