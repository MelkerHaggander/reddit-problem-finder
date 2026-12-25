"""What an analysis will cost, before it starts and while it runs.

Token counts start from measured prompt sizes. Once an account has real calls behind it, the average of those
calls replaces the guess for each step and model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rpf.db import Db
from rpf.llm.gateway import ModelRef
from rpf.llm.providers import rough_tokens
from rpf.models import AnalysisRequest
from rpf.pipeline import prompts
from rpf.settings import Settings

if TYPE_CHECKING:
    from rpf.pipeline.job import Job

# Expected tokens per unit of work: (fixed input per call, input per item, output per item, items per call).
# Input follows benchmarks/scale.py. The output includes a guess for the hidden reasoning that providers bill as output.
TYPICAL = {
    "extract": (1900, 200, 95, 20),
    "members": (450, 28, 6, 150),
    "group": (900, 45, 40, 200),
    "deep": (1200, 4600, 3300, 1),
    "support": (450, 260, 25, 18),
    "plan": (1100, 2400, 2300, 1),
    "overall": (900, 6500, 3000, 1),
}
CLAIMS_PER_PROBLEM = 18
# Share of read texts with a problem that fits, for the first guess.
MENTIONS_PER_TEXT = 0.35


def _per_item(app: Db, ref: ModelRef, step: str) -> tuple[float, float, int]:
    """Average tokens in and out per item, and how many real calls that rests on."""
    fixed, inn, out, size = TYPICAL[step]
    row = app.one(
        "SELECT COUNT(*) c, SUM(input) i, SUM(output) o, SUM(items) n FROM llm_usage "
        "WHERE provider=? AND model=? AND step=? AND from_cache=0 AND items>0",
        (ref.provider_id, ref.model_id, step),
    )
    if row["c"] and row["c"] >= 5 and row["n"]:
        return row["i"] / row["n"], row["o"] / row["n"], row["c"]
    return inn + fixed / size, float(out), 0


def _cost(app: Db, ref: ModelRef, step: str, items: float) -> dict[str, float]:
    tokens_in, tokens_out, calls = _per_item(app, ref, step)
    per_call = TYPICAL[step][3]
    inn, out = tokens_in * items, tokens_out * items
    # Price per call, so that a price step for long prompts is not triggered by the sum.
    count = max(items / per_call, 1e-9)
    cost = ref.model.cost(round(inn / count), round(out / count)) * count if items else 0.0
    return {"in": inn, "out": out, "cost": cost, "calls": -(-items // per_call) if items else 0, "measured": calls}


def later_steps(
    app: Db, bulk: ModelRef, strong: ModelRef, request: AnalysisRequest, texts: int, deep_done: int = 0
) -> list[tuple[str, ModelRef, dict[str, float]]]:
    """Everything after the reading step."""
    mentions = texts * MENTIONS_PER_TEXT
    deep = (1 if request.mode == "validate" else min(request.top_n, max(int(mentions / 3), 1))) - deep_done
    return [
        ("group", strong, _cost(app, strong, "group", max(mentions * 0.45, 5))),
        ("members", bulk, _cost(app, bulk, "members", mentions)),
        ("deep", strong, _cost(app, strong, "deep", deep)),
        ("support", bulk, _cost(app, bulk, "support", CLAIMS_PER_PROBLEM * (deep + 1))),
        ("overall", strong, _cost(app, strong, "overall", 1)),
    ]


def available_texts(request: AnalysisRequest) -> int | None:
    """Texts in the chosen data sets within the period, counted no further than the analysis would read."""
    from rpf.pipeline.detect import DEPTH
    from rpf.sources.datasets import dataset_path, open_dataset

    if request.source == "reddit" or not request.datasets:
        return None
    most = DEPTH[request.depth]["read"]
    found = 0
    for dataset_id in request.datasets:
        if dataset_path(dataset_id).exists() and found < most:
            with open_dataset(dataset_id) as db:
                found += db.value(
                    "SELECT COUNT(*) FROM (SELECT 1 FROM docs WHERE created BETWEEN ? AND ? OR created=0 LIMIT ?)",
                    (request.start_ts, request.end_ts, most), 0,
                )  # fmt: skip
    return min(found, most)


def estimate(app: Db, settings: Settings, request: AnalysisRequest, available: int | None = None) -> dict[str, Any]:
    """Shown before the user starts. `available` is the number of texts in the period, when it is known."""
    from rpf.pipeline.detect import DEPTH

    bulk, strong = settings.model_ref("bulk"), settings.model_ref("strong")
    texts = DEPTH[request.depth]["read"]
    if available is not None:
        texts = min(texts, available)
    rows = [("plan", strong, _cost(app, strong, "plan", 1)), ("extract", bulk, _cost(app, bulk, "extract", texts))]
    rows += later_steps(app, bulk, strong, request, texts)
    total = sum(r[2]["cost"] for r in rows)
    steps = [
        {
            "step": step, "model": ref.model.name, "calls": int(part["calls"]), "tokens_in": round(part["in"]),
            "tokens_out": round(part["out"]), "cost": round(part["cost"], 4), "measured": part["measured"] > 0,
        }
        for step, ref, part in rows
    ]  # fmt: skip
    return {
        "texts": texts, "steps": steps, "cost": round(total, 3),
        # Text length, language and hidden reasoning vary. The range is a judgement, not a measurement.
        "low": round(total * 0.6, 2), "high": round(total * 1.8, 2),
        "budget": request.budget_usd, "fits": total * 1.1 <= request.budget_usd,
        "days": _days(settings, rows), "models": [bulk.model.name, strong.model.name],
    }  # fmt: skip


def _days(settings: Settings, rows: list[tuple[str, ModelRef, dict[str, float]]]) -> int:
    """Days needed when the provider has a daily limit, such as on a free tier."""
    use: dict[tuple[str, str], list[float]] = {}
    refs = {}
    for _, ref, part in rows:
        key = (ref.provider_id, ref.model_id)
        refs[key] = ref
        total = use.setdefault(key, [0, 0])
        total[0] += part["calls"]
        total[1] += part["in"] + part["out"]
    days = 1.0
    for key, (calls, tokens) in use.items():
        limits = refs[key].provider.limits
        if limits.rpd:
            days = max(days, calls / limits.rpd)
        if limits.tpd:
            days = max(days, tokens / limits.tpd)
    return -int(-days // 1)


def texts_within_budget(job: Job) -> int:
    """How many texts can be read when the later steps must also fit in the user's budget."""
    app, request = job.app, job.request
    bulk, strong = job.gateway.models["bulk"], job.gateway.models["strong"]
    left = job.gateway.budget.limit - job.gateway.budget.spent
    already = job.run.value("SELECT COUNT(*) FROM docs WHERE label IS NOT NULL", default=0)
    # Real sizes for this material: the fixed part is known and the texts can be sampled.
    per_text = _extract_cost(job)
    if per_text <= 0:
        return 10**9
    low, high = 0, 100_000
    while high - low > 1:
        middle = (low + high) // 2
        later = sum(part["cost"] for _, _, part in later_steps(app, bulk, strong, request, middle))
        # A tenth is kept as a margin. The hard stop in the gateway remains whatever happens here.
        if middle * per_text + later <= left * 0.9:
            low = middle
        else:
            high = middle
    return low + already


def _extract_cost(job: Job) -> float:
    ref = job.gateway.models["bulk"]
    tokens_in, tokens_out, calls = _per_item(job.app, ref, "extract")
    if not calls:
        fixed = rough_tokens(prompts.extract_system(job.request, job.plan)) + 600
        tokens_in = _mean_text_tokens(job) + 40 + fixed / TYPICAL["extract"][3]
    return (ref.model.price_in * tokens_in + ref.model.price_out * tokens_out) / 1e6


def _mean_text_tokens(job: Job) -> float:
    from rpf.pipeline.detect import TEXT_CHARS

    rows = job.run.query("SELECT dataset, id FROM docs WHERE score IS NOT NULL ORDER BY score DESC LIMIT 300")
    sizes = []
    for row in rows:
        size = job.dataset(row["dataset"]).value(
            "SELECT LENGTH(title)+LENGTH(body) FROM docs WHERE id=?", (row["id"],), 0
        )
        sizes.append(min(size, TEXT_CHARS + 300) / 3.6)
    return sum(sizes) / len(sizes) if sizes else 150.0


def usage(app: Db, run_id: str) -> dict[str, Any]:
    """What the analysis has really used."""
    rows = app.query(
        "SELECT step, provider, model, COUNT(*) calls, SUM(from_cache) cached_calls, SUM(CASE WHEN from_cache THEN 0 "
        "ELSE input END) tokens_in, SUM(CASE WHEN from_cache THEN 0 ELSE output END) tokens_out, SUM(cost) cost, "
        "SUM(seconds) seconds, MAX(estimated AND NOT from_cache) estimated FROM llm_usage WHERE run_id=? "
        "GROUP BY step, provider, model ORDER BY MIN(at)",
        (run_id,),
    )
    steps = [dict(r) for r in rows]
    return {
        "steps": steps,
        "calls": sum(s["calls"] - s["cached_calls"] for s in steps),
        "cached_calls": sum(s["cached_calls"] for s in steps),
        "tokens_in": sum(s["tokens_in"] for s in steps),
        "tokens_out": sum(s["tokens_out"] for s in steps),
        "cost": round(sum(s["cost"] for s in steps), 4),
        "estimated": any(s["estimated"] for s in steps),
    }
