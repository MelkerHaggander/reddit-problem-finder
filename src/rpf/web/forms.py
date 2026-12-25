"""Turns form fields into checked values, and errors into something the page can show next to the field."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from rpf.db import Db
from rpf.llm.registry import Limits
from rpf.models import AnalysisRequest, default_period
from rpf.settings import CustomProvider, Settings
from rpf.sources import places

ONLY_VALIDATE = ("problem", "questions")
ONLY_DISCOVER = ("focus", "exclude_topics", "purpose", "top_n")
SUB_LISTS = ("include_subs", "exclude_subs")
# Fields with several boxes to tick.
TICKED = ("datasets", "sources")
NUMBERS = ("top_n", "min_evidence", "budget_usd")
# Ready-made periods in months. Any other value of the field "period" means that the two dates are used.
PERIODS = ("3", "6", "12", "24")
# Where the message for each rule is shown.
FIELD_OF = {
    "problem_missing": "problem", "area_missing": "area", "period_reversed": "end",
    "manual_without_subreddits": "include_subs", "no_data": "datasets", "no_consent": "consent", "no_key": "key",
    "no_sources": "sources", "no_reddit_key": "sources", "reddit_rights": "sources", "source_off": "include_subs",
    "forums_in_english": "language",
}  # fmt: skip


def defaults(app: Db, settings: Settings, lang: str) -> dict[str, Any]:
    """An empty form. Everything that has a sensible default is filled in."""
    start, end = default_period()
    ready = [r["id"] for r in app.query("SELECT id FROM datasets WHERE status='ready' AND kind='files'")]
    fields = AnalysisRequest.model_fields
    values = {k: f.default for k, f in fields.items() if not f.is_required()}
    return {
        **values, "mode": "validate", "period": "12", "start": start.isoformat(), "end": end.isoformat(),
        # With one data set there is nothing to choose between.
        "datasets": ready if len(ready) == 1 else [], "budget_usd": settings.budget_usd, "report_language": lang,
        "include_subs": "", "exclude_subs": "",
    }  # fmt: skip


def from_request(request: AnalysisRequest) -> dict[str, Any]:
    """Fill the form with an earlier analysis."""
    values = {**request.model_dump(mode="json"), "period": "own"}
    for name in SUB_LISTS:
        values[name] = ", ".join(values[name])
    if values["source"] == "demo":
        values.update(source="forums", datasets=[])
    return values


def number(text: str) -> str:
    """Accept both 1,5 and 1.5."""
    return re.sub(r"[\s\u00a0]", "", text).replace(",", ".")


def read_request(form: Mapping[str, Any], base: dict[str, Any]) -> tuple[AnalysisRequest | None, dict, dict[str, str]]:
    """Returns the request (None if something is wrong), the values as typed, and field -> error code."""
    values = dict(base)
    for name in AnalysisRequest.model_fields:
        if name in TICKED and hasattr(form, "getlist"):
            values[name] = [str(v) for v in form.getlist(name) if v]
        elif name in form:
            values[name] = str(form[name]).strip()
    if "period" in form:
        values["period"] = str(form["period"])
    elif "start" in form or "end" in form:
        values["period"] = "own"
    if values.get("period") in PERIODS:
        start, end = default_period(months=int(values["period"]))
        values.update(start=start.isoformat(), end=end.isoformat())
    data = {name: value for name, value in values.items() if name != "period"}
    # Fields of the other mode may hold text that the user cannot see any more. They must not steer the analysis.
    for name in ONLY_DISCOVER if data["mode"] == "validate" else ONLY_VALIDATE:
        data[name] = AnalysisRequest.model_fields[name].default
    for name in SUB_LISTS:
        data[name] = places.split(str(data[name]))
    for name in NUMBERS:
        data[name] = number(str(data[name]))
    if isinstance(data["sources"], str):
        data["sources"] = [s for s in re.split(r"[\s,;]+", data["sources"].lower()) if s]
    errors: dict[str, str] = {}
    if data["source"] == "forums" and data["sub_mode"] == "auto" and "sources" in form and not data["sources"]:
        # The page always sends one empty value. So the boxes were there, and none was ticked.
        errors["sources"] = "no_sources"
    # The rules that compare fields are tried only when every field can be read. So a second round, in which the
    # unreadable ones have their usual values, finds what else is wrong. Then everything is shown at once.
    for _ in range(2):
        try:
            request = AnalysisRequest.model_validate(data)
            return None if errors else request, values, errors
        except ValidationError as exc:
            for error in exc.errors():
                code = error["msg"].removeprefix("Value error, ") if error["type"] == "value_error" else ""
                field = str(error["loc"][0]) if error["loc"] else FIELD_OF.get(code, "form")
                if not code:
                    code = "too_long" if error["type"] == "string_too_long" else _code_for(field)
                errors.setdefault(field, code)
                if error["loc"]:
                    rule = AnalysisRequest.model_fields[field]
                    data[field] = base[field] if rule.is_required() else rule.default
    return None, values, errors


def _code_for(field: str) -> str:
    if field in ("start", "end"):
        return "bad_date"
    return f"bad_{field}" if field in NUMBERS else "bad_value"


def read_limits(form: Mapping[str, Any]) -> Limits:
    values = {}
    for name in ("rpm", "rpd", "tpm", "tpd"):
        raw = number(str(form.get(f"limit_{name}", "")))
        if raw:
            if not raw.isdigit() or not 0 < int(raw) < 10**12:
                raise ValueError("bad_limit")
            values[name] = int(raw)
    return Limits(**values)


def read_custom(form: Mapping[str, Any]) -> CustomProvider | None:
    """The user's own provider. None when the fields are empty. Raises ValueError with an error code."""
    names = ("name", "base_url", "model_id", "price_in", "price_out", "context", "max_out")
    values = {n: str(form.get(f"custom_{n}", "")).strip() for n in names}
    if not values["base_url"] and not values["model_id"]:
        return None
    for name in ("price_in", "price_out", "context", "max_out"):
        values[name] = number(values[name])
    try:
        return CustomProvider.model_validate({k: v for k, v in values.items() if v})
    except ValidationError as exc:
        error = exc.errors()[0]
        if error["type"] == "value_error":
            raise ValueError(error["msg"].removeprefix("Value error, ")) from None
        raise ValueError("bad_custom") from None
