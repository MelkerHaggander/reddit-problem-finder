"""Gathers what the pages show. No decisions about the analysis are made here."""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from fpf import i18n
from fpf.db import Db
from fpf.engine import ACTIVE, Engine
from fpf.llm.registry import Provider
from fpf.models import AnalysisRequest, default_period
from fpf.pipeline.estimate import available_texts, estimate, usage
from fpf.pipeline.job import STEPS
from fpf.settings import GITHUB_KEY, REDDIT_ID, REDDIT_SECRET, KeyStore, Settings
from fpf.sources import forums, places

# What the user can do about each reason that an analysis stopped.
RAISE_BUDGET = ("budget", "budget_too_small")
FIX_SETTINGS = (
    "auth", "credit", "permission", "model", "no_key", "no_sources", "no_reddit_key", "reddit_auth", "daily_limit",
)  # fmt: skip
START_OVER = ("no_data_in_period", "no_subreddits", "nothing_found", "sources_closed", "reddit_forbidden")
# The picture on the start page: the people behind the first problem of each demo, and which of them wrote the quote
# (counted from 0). The quotes are in ui.yaml. A test compares all of it with the demos' own reports.
EXAMPLE_PEOPLE = {
    "validate": {"pods": [[3, 2, 2], [2, 2, 0], [2, 2], [2, 0], [3], [3]], "person": {"sv": 7, "en": 2}},
    "discover": {"pods": [[3, 2, 2], [3, 3], [3, 3], [3, 2], [3]], "person": {"sv": 7, "en": 0}},
}


def usd(lang: str, value: float) -> str:
    """Amounts below one cent are shown as such instead of as zero."""
    if 0 < value < 0.01:
        return i18n.text(lang, "ui.under_a_cent")
    return i18n.text(lang, "ui.usd", value=i18n.number(lang, value, 2))


def clock(at: float) -> str:
    """Local date and time."""
    return datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M")


def runs(app: Db, lang: str) -> list[dict[str, Any]]:
    rows = app.query(
        "SELECT r.*, (SELECT SUM(cost) FROM llm_usage u WHERE u.run_id=r.id) cost FROM runs r ORDER BY created DESC"
    )
    return [
        {
            "id": r["id"], "title": r["title"], "mode": r["mode"], "status": r["status"], "demo": bool(r["demo"]),
            "created": clock(r["created"]), "cost": usd(lang, r["cost"] or 0.0), "active": r["status"] in ACTIVE,
        }
        for r in rows
    ]  # fmt: skip


def spending(app: Db, lang: str) -> dict[str, str]:
    """What the user's AI calls have cost, now that analyses can be deleted but their cost cannot."""
    month_ago = time.time() - 30 * 86400
    return {
        "total": usd(lang, app.value("SELECT SUM(cost) FROM llm_usage", default=0.0)),
        "month": usd(lang, app.value("SELECT SUM(cost) FROM llm_usage WHERE at>?", (month_ago,), 0.0)),
    }


def _step_found(step: str, counts: dict[str, Any], lang: str) -> str:
    """What a step has found so far, in figures. Stands beside the name of the step."""

    def c(unit: str, name: str) -> str:
        return i18n.count(lang, unit, counts[name])

    t = i18n.translator(lang)
    if step == "subreddits" and "subreddits" in counts:
        return c("subreddits", "subreddits")
    if step == "collect" and "posts" in counts:
        return t("progress.collect", posts=c("posts", "posts"), comments=c("comments", "comments"))
    if step == "collect" and "fetched" in counts:
        return t("progress.fetched", texts=c("texts", "fetched"))
    if step == "clean" and "filtered" in counts:
        kept = counts.get("kept", counts["filtered"].get("kept", 0))
        return t("progress.clean", kept=i18n.count(lang, "texts", kept))
    if step == "detect" and "read" in counts:
        return t("progress.detect", texts=c("texts", "read"), mentions=c("mentions", "found"))
    if step == "detect" and "scored" in counts:
        return t("progress.scored", texts=c("texts", "scored"))
    if step == "group" and "problems" in counts:
        return c("problems", "problems")
    if step == "rank" and "ranked" in counts:
        return t("progress.rank", problems=c("problems", "ranked"))
    if step == "deepdive" and "deep_total" in counts:
        total = i18n.count(lang, "problems", counts["deep_total"])
        return t("progress.deepdive", done=counts["deep_done"], total=total)
    return ""


def _step_about(step: str, counts: dict[str, Any], lang: str) -> list[dict[str, str]]:
    """What a step decided, in words. Can be long, so it stands on lines of its own under the name of the step."""
    if step == "plan" and counts.get("interpretation"):
        return [{"name": "", "text": counts["interpretation"]}]
    if step != "subreddits" or not counts.get("subreddit_names"):
        return []
    by_source: dict[str, list[str]] = {}
    for place in counts["subreddit_names"]:
        by_source.setdefault(places.source_of(place), []).append(places.within(place))
    out = []
    for source, names in by_source.items():
        name = places.catalogue()["sources"][source]["name"][lang]
        out.append({"name": name, "text": ", ".join(filter(None, names))})
    if more := counts["subreddits"] - len(counts["subreddit_names"]):
        out.append({"name": "", "text": i18n.text(lang, "progress.more", n=i18n.number(lang, more))})
    return out


def notice(raw: dict[str, Any] | None, status: str, lang: str) -> dict[str, Any] | None:
    """Why an analysis stopped, in words, and what the user can do about it."""
    if status in ("new", "cancelled", "interrupted"):
        raw = {"code": status}
    if not raw:
        return None
    code = raw["code"]
    values = {k: v for k, v in raw.items() if k != "code"}
    key = code
    if code == "rate_limit" and values.get("until"):
        key = "rate_limit_until"
    if "until" in values:
        values["until"] = clock(values["until"])
    if "step" in values:
        values["step"] = i18n.text(lang, f"step.{values['step']}")
    out: dict[str, Any] = {"code": code}
    if code in RAISE_BUDGET:
        limit, spent = float(raw["limit"]), float(raw.get("spent", 0))
        out["suggest"] = round(max(limit * 2, spent + 2 * float(raw.get("needed", 0))) + 0.05, 1)
    for name in ("limit", "spent", "needed"):
        if name in values:
            values[name] = usd(lang, float(values[name]))
    if "texts" in values:
        values["texts"] = i18n.count(lang, "texts", int(values["texts"]))
    for name in ("step", "provider", "model", "message", "error"):
        values.setdefault(name, "")
    title, body = (f"pause.{key}.{part}" for part in ("title", "text"))
    if not i18n.has(title):
        title, body = "pause.other.title", "pause.other.text"
        values["code"] = code
    out["title"] = i18n.text(lang, title)
    out["text"] = i18n.text(lang, body, **values)
    out["action"] = (
        "budget" if code in RAISE_BUDGET else "settings" if code in FIX_SETTINGS else
        "again" if code in START_OVER else "resume"
    )  # fmt: skip
    return out


def progress(engine: Engine, run_id: str, lang: str) -> dict[str, Any] | None:
    """Everything on the progress page. None when the analysis does not exist."""
    app = engine.app
    row = app.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if row is None:
        return None
    state = json.loads(row["progress"] or "{}")
    counts, done, current = state.get("counts", {}), state.get("done", []), state.get("step", "")
    status = row["status"]
    steps = []
    for name in STEPS:
        if name in done or status == "done":
            place = "done"
        elif name == current:
            place = "now" if status in ACTIVE else "stopped"
        else:
            place = "waiting"
        steps.append({
            "name": name, "label": i18n.text(lang, f"step.{name}"), "state": place,
            "found": _step_found(name, counts, lang) if place != "waiting" else "",
            "about": _step_about(name, counts, lang) if place != "waiting" else [],
        })  # fmt: skip
    request = AnalysisRequest.model_validate_json(row["request"])
    used = usage(app, run_id)
    number = {k: i18n.number(lang, used[k]) for k in ("calls", "tokens_in", "tokens_out")}
    share = state.get("share")
    return {
        "id": run_id, "title": row["title"], "mode": row["mode"], "status": status, "active": status in ACTIVE,
        "demo": bool(row["demo"]), "created": clock(row["created"]),
        "period": i18n.text(lang, "fact.period_text", start=request.start, end=request.end),
        "steps": steps, "percent": None if share is None or status not in ACTIVE else round(share * 100),
        "current": next((s["label"] for s in steps if s["state"] == "now"), ""),
        "cost": usd(lang, used["cost"]), "budget": usd(lang, request.budget_usd),
        "budget_share": min(round(100 * used["cost"] / request.budget_usd), 100), "usage": number,
        "reused": i18n.count(lang, "progress.reused", used["cached_calls"]) if used["cached_calls"] else "",
        "notice": notice(json.loads(row["notice"]) if row["notice"] else None, status, lang),
    }  # fmt: skip


def cost_estimate(app: Db, settings: Settings, request: AnalysisRequest, lang: str) -> dict[str, Any]:
    raw = estimate(app, settings, request, available_texts(request))
    steps = [
        {
            "label": i18n.text(lang, f"estimate.{s['step']}"), "model": s["model"],
            "calls": i18n.number(lang, s["calls"]), "cost": usd(lang, s["cost"]),
        }
        for s in raw["steps"]
    ]  # fmt: skip
    return {
        "cost": usd(lang, raw["cost"]), "low": usd(lang, raw["low"]), "high": usd(lang, raw["high"]),
        "budget": usd(lang, raw["budget"]), "fits": raw["fits"], "texts": i18n.count(lang, "texts", raw["texts"]),
        "none": raw["texts"] == 0, "days": raw["days"], "steps": steps, "fetching": request.source == "forums",
        "models": list(dict.fromkeys(raw["models"])), "measured": any(s["measured"] for s in raw["steps"]),
    }  # fmt: skip


def datasets(app: Db, lang: str) -> list[dict[str, Any]]:
    out = []
    for row in app.query("SELECT * FROM datasets WHERE kind='files' ORDER BY created DESC"):
        stats = json.loads(row["stats"] or "{}")
        entry: dict[str, Any] = {
            "id": row["id"], "name": row["name"], "status": row["status"], "created": clock(row["created"]),
            "percent": round(100 * stats.get("share", 0)),
            "problem": i18n.text(lang, f"import.{row['notice']}") if row["notice"] else "",
        }  # fmt: skip
        left = {k: stats.get(k, 0) for k in ("removed", "bots", "empty", "skipped", "duplicates", "unreadable")}
        entry["left_out"] = ", ".join(i18n.count(lang, f"import.left.{k}", v) for k, v in left.items() if v)
        if row["status"] == "ready":
            days = [datetime.fromtimestamp(stats[k]).strftime("%Y-%m-%d") for k in ("first", "last") if stats[k]]
            subs = list(stats["subs"])
            entry.update(
                posts=i18n.count(lang, "posts", stats["posts"]),
                comments=i18n.count(lang, "comments", stats["comments"]),
                period=i18n.text(lang, "fact.period_text", start=days[0], end=days[-1]) if days else "",
                subs=[places.label(s) for s in subs[:6]], more_subs=max(stats["sub_count"] - 6, 0),
            )  # fmt: skip
        out.append(entry)
    return out


def providers(app: Db, settings: Settings, keys: KeyStore, lang: str) -> list[dict[str, Any]]:
    """The choices on the settings page, with the price of a normal analysis for each."""
    start, end = default_period()
    normal = AnalysisRequest(mode="discover", area="any", start=start, end=end, budget_usd=1000)
    out = []
    for provider_id, provider in settings.registry().providers.items():
        chosen = provider_id == settings.provider
        wanted = {
            "bulk": settings.bulk_model if chosen and settings.bulk_model in provider.models else provider.bulk,
            "strong": settings.strong_model if chosen and settings.strong_model in provider.models else provider.strong,
        }
        trial = settings.model_copy(
            update={"provider": provider_id, "bulk_model": wanted["bulk"], "strong_model": wanted["strong"]}
        )
        cost = estimate(app, trial, normal)
        out.append({
            "id": provider_id, "name": provider.name, "chosen": chosen, "provider": provider, "wanted": wanted,
            "note": provider.data_note.get(lang, ""), "key": key_state(keys, provider_id),
            "consent": provider_id in settings.consents, "cost": usd(lang, cost["cost"]), "days": cost["days"],
            "models": [(m, _model_label(provider, m, lang)) for m in provider.models], "free": provider.free_start,
            "limits": provider.limits, "login": provider.kind == "anthropic",
        })  # fmt: skip
    return out


def _model_label(provider: Provider, model_id: str, lang: str) -> str:
    model = provider.models[model_id]
    prices = {
        k: i18n.number(lang, v, 0 if v == int(v) else 2)
        for k, v in (("price_in", model.price_in), ("price_out", model.price_out))
    }
    return i18n.text(lang, "settings.model_price", name=model.name, **prices)


def key_state(keys: KeyStore, name: str) -> dict[str, str]:
    """Where a key is kept and its last characters. The key itself never reaches a page."""
    value, place = keys.find(name)
    tail = value[-4:] if value and len(value) > 12 else ""
    return {"place": place, "tail": tail, "env": keys.env_name(name)}


def sources(settings: Settings, keys: KeyStore, lang: str) -> list[dict[str, Any]]:
    """The open sources: what each one is, what it allows, and whether it is used."""
    known, ready = places.catalogue(), forums.usable(settings, keys)
    connected = "reddit" in forums.usable(settings.model_copy(update={"sources_off": []}), keys)
    out = []
    for source in places.SOURCES:
        about = known["sources"][source]
        out.append({
            "id": source, "link": about["link"], "rules": about["rules"], "on": source in ready,
            "can": source != "reddit" or connected, **{k: about[k][lang] for k in ("name", "about", "note")},
        })  # fmt: skip
    return out


def source_names(settings: Settings, keys: KeyStore, lang: str) -> str:
    """The sources in use as they stand in a sentence. Empty when all are switched off."""
    independent = i18n.text(lang, "source.independent", n=len(places.catalogue()["forums"]))
    names = [independent if s["id"] == "discourse" else s["name"] for s in sources(settings, keys, lang) if s["on"]]
    return i18n.listing(lang, names) if names else ""


def source_settings(settings: Settings, keys: KeyStore, lang: str) -> dict[str, Any]:
    """The part of the settings page that is about sources."""
    known = places.catalogue()
    names = {"client_id": REDDIT_ID, "client_secret": REDDIT_SECRET}
    reddit = [(field, key_state(keys, name), name) for field, name in names.items()]
    confirmed = settings.reddit_rights_confirmed is not None

    def listed(found: dict[str, Any]) -> list[dict[str, str]]:
        rows = [
            {"name": name, "link": places.home(name), "about": f["about"][lang], "licence": f.get("licence", "")}
            for name, f in found.items()
        ]
        return sorted(rows, key=lambda f: f["about"].lower())

    return {
        "all": sources(settings, keys, lang), "github": key_state(keys, GITHUB_KEY), "reddit": reddit,
        "confirmed": confirmed, "has_reddit": confirmed or any(key["place"] for _, key, _ in reddit),
        "checked": known["checked"].isoformat(),
        "listed": {"discourse": listed(known["forums"]), "lemmy": listed(known["communities"])},
    }  # fmt: skip
