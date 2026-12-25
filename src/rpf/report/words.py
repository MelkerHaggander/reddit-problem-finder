"""Turns the values in a report into sentences. The page, the PDF and the Markdown file all use these."""

from __future__ import annotations

from typing import Any

from rpf import i18n
from rpf.models import Claim, Lang, ProblemReport, Quote, Report
from rpf.pipeline.rank import severity_word

# Order of the parts under each problem. Description comes first and stands without a heading.
SECTIONS = (
    "arises", "who", "situations", "causes", "short_term", "long_term", "coping", "solutions", "shortcomings",
    "contradictions", "opportunities",
)  # fmt: skip
OVERALL = ("themes", "links", "root_causes", "hard", "opportunities")
LIMITS = ("not_representative", "dissatisfied", "order", "not_verified", "ai")
FEW_PEOPLE = 5
# A share of fewer texts than this in a month says nothing.
FEW_TEXTS = 5


def split_quote(quote: Quote) -> tuple[str, str, str]:
    """The words before the quote, the quote and the words after it."""
    at = quote.context.find(quote.text)
    if at < 0 and len(quote.context.lower()) == len(quote.context):
        at = quote.context.lower().find(quote.text.lower())
    if at < 0:
        return "", quote.text, ""
    end = at + len(quote.text)
    return quote.context[:at], quote.context[at:end], quote.context[end:]


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


class Words:
    def __init__(self, report: Report, lang: Lang | None = None):
        self.report = report
        self.lang: Lang = lang or report.language
        self.t = i18n.translator(self.lang)

    # Numbers -----------------------------------------------------------------------------------------------

    def n(self, value: float, decimals: int = 0) -> str:
        return i18n.number(self.lang, value, decimals)

    def count(self, unit: str, n: int) -> str:
        return i18n.count(self.lang, unit, n)

    def share(self, value: float) -> str:
        return i18n.percent(self.lang, value)

    def severity(self, score: float) -> str:
        """The word for a score, for example high."""
        return self.t(f"severity.{severity_word(score)}")

    def severity_line(self, score: float) -> str:
        return f"{self.severity(score)}, {self.t('report.scale', value=self.n(score))}"

    # One problem -------------------------------------------------------------------------------------------

    def mark(self, claim: Claim) -> str:
        """What kind of statement it is. Empty for an observation, which is the normal case."""
        if claim.kind == "observation":
            return ""
        mark = self.t(f"report.kind.{claim.kind}")
        return f"{mark}, {self.t('report.partly')}" if claim.support == "partly" else mark

    def frequency_line(self, p: ProblemReport) -> str:
        key = "evidence.text" if p.authors_known else "evidence.text_unknown"
        people, discussions = self.count("people", p.authors), self.count("discussions", p.discussions)
        return self.t(key, people=people, discussions=discussions, mentions=self.count("texts", p.mentions))

    def frequency_details(self, p: ProblemReport) -> list[str]:
        out = [self.t("evidence.share", share=self.share(p.share_of_read))]
        if p.indirect_share:
            out.append(self.t("evidence.indirect", share=self.share(p.indirect_share)))
        if p.general:
            out.append(self.t("evidence.general", texts=self.count("texts", p.general)))
        out.append(self.against(p.opposite))
        return out

    def against(self, people: int) -> str:
        if not people:
            return self.t("evidence.no_opposite")
        return self.t("evidence.opposite", people=self.count("people", people))

    def severity_reason(self, p: ProblemReport) -> str:
        """Which losses the score rests on, most stated first, and what the texts leave out."""
        stated = sorted((s for s in p.severity_parts if s.people), key=lambda s: (-s.people, -(s.level or 0)))
        if not stated:
            return self.t("severity.nothing")
        parts = [f"{self.t('dim.' + s.dim)} {self.n(s.level or 0, 1)} ({s.people})" for s in stated]
        out = [self.t("severity.reason", parts=self.listing(parts))]
        if silent := [self.t(f"dim.{s.dim}") for s in p.severity_parts if not s.people]:
            out.append(self.t("severity.unknown", dims=self.listing(silent, "or")))
        return " ".join(out)

    def listing(self, items: list[str], word: str = "and") -> str:
        """a, b and c"""
        last = self.t(f"word.{word}")
        return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}"

    def trend(self, p: ProblemReport) -> str:
        status = p.trend.get("status", "unknown")
        if status == "unknown":
            return self.t("trend.unknown")
        return self.t(
            f"trend.{status}", first=self.share(p.trend["first"]), second=self.share(p.trend["second"])
        )  # fmt: skip

    @staticmethod
    def trend_points(p: ProblemReport) -> list[tuple[str, float | None]]:
        """Every month with the share of the read texts that mention the problem. None where too few were read."""
        if p.trend.get("status", "unknown") == "unknown":
            return []
        read = {s["month"]: s for s in p.trend["series"]}
        out: list[tuple[str, float | None]] = []
        year, month = map(int, min(read).split("-"))
        while (name := f"{year:04d}-{month:02d}") <= max(read):
            known = read.get(name)
            out.append((name, known["hits"] / known["read"] if known and known["read"] >= FEW_TEXTS else None))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return out

    def emotions(self, p: ProblemReport) -> str:
        if not p.emotions:
            return self.t("emotion.none")
        parts = [f"{self.t('emotion.' + e['name'])} ({self.count('people', e['people'])})" for e in p.emotions]
        return _first_upper(self.listing(parts)) + "."

    def uncertainties(self, p: ProblemReport) -> list[str]:
        """What the program knows about its own evidence, then what the model found missing in the texts."""
        out = []
        if p.authors < FEW_PEOPLE:
            out.append(self.t("evidence.small"))
        if p.severity_known < 0.4 and any(s.people for s in p.severity_parts):
            out.append(self.t("severity.thin"))
        if p.deep_failed:
            out.append(self.t("report.deep_failed"))
        elif not p.deep:
            validating = self.report.request.get("mode") == "validate"
            out.append(self.t("report.no_deep_facet" if validating else "report.no_deep", n=len(self.report.problems)))
        return out + p.missing

    def score_rows(self, p: ProblemReport) -> list[tuple[str, float, float, float]]:
        """Name, value, weight and points for every part of the score."""
        values = {
            "frequency": p.frequency, "severity": p.severity, "consequences": p.consequences_score, "spread": p.spread,
        }  # fmt: skip
        weights = self.report.method.get("weights", {})
        if self.report.method.get("ranking", "combined") != "combined":
            weights = {}
        return [
            (self.t(f"report.{'consequences_score' if k == 'consequences' else k}"), values[k], weights.get(k, 1.0), v)
            for k, v in p.parts.items()
        ]

    def score_note(self, p: ProblemReport) -> str:
        if p.evidence_factor >= 1:
            return ""
        factor = self.n(p.evidence_factor, 2)
        return self.t("report.score_factor", factor=factor, people=self.count("people", p.authors))

    # The whole report --------------------------------------------------------------------------------------

    def kind(self) -> str:
        return self.t(f"report.mode_{self.report.request['mode']}")

    def banners(self) -> list[str]:
        out = [self.t("report.demo")] if self.report.demo else []
        return out + ([] if self.report.complete else [self.t("report.incomplete")])

    def facts(self) -> list[tuple[str, str]]:
        r, request, plan = self.report, self.report.request, self.report.plan
        rows = [("problem", request["problem"])] if request["mode"] == "validate" else []
        rows += [("area", request["area"])]
        audience = request["audience"] or (plan.audience if plan else "")
        rows += [("audience", audience), ("questions", request["questions"]), ("focus", request["focus"])]
        rows += [("exclude", request["exclude_topics"]), ("geo", request["geo"])]
        purpose = request["purpose"] or _first_upper(self.t(f"purpose.{r.method.get('purpose', 'general')}"))
        rows += [("purpose", purpose)]
        rows += [("interpretation", plan.interpretation if plan else "")]
        rows += [("period", self.period()), ("material", self.material())]
        return [(self.t(f"fact.{name}"), value) for name, value in rows if value]

    def period(self) -> str:
        return self.t("fact.period_text", start=self.report.period["start"], end=self.report.period["end"])

    def material(self) -> str:
        counts = self.report.method.get("counts", {})
        subs = sum(s["read"] > 0 for s in self.report.method.get("subreddits", []))
        texts = self.count("texts", counts.get("read", 0))
        return self.t("fact.material_text", texts=texts, subreddits=self.count("subreddits", subs))

    def verdict(self) -> dict[str, str] | None:
        v = self.report.verdict
        if not v:
            return None
        missing = v["code"] in ("insufficient", "contradicted")
        return {
            "code": v["code"],
            "headline": self.t(f"verdict.{v['code']}"),
            "text": self.t(
                "verdict.text", people=self.count("people", v["people"]),
                discussions=self.count("discussions", v["discussions"]), against=self.against(v["against"]),
                texts=self.count("texts", v["read"]),
            ),
            "rule": self.t(
                "verdict.rule", strong=self.count("people", v["strong"]), minimum=self.count("people", v["minimum"])
            ),
            "note": self.t("verdict.absence" if missing else "verdict.not_proof"),
        }  # fmt: skip

    def notices(self) -> list[str]:
        return [self.notice(n) for n in self.report.notices]

    def notice(self, notice: dict[str, Any]) -> str:
        values = {k: v for k, v in notice.items() if k != "code"}
        if "step" in values:
            values["step"] = self.t(f"step.{values['step']}")
        if "names" in values:
            values["names"] = ", ".join(f"r/{name}" for name in values["names"])
        for key in ("texts", "planned"):
            if key in values:
                values[key] = self.count("texts", values[key])
        return self.t(f"notice.{notice['code']}", **values)

    def know_first(self) -> list[str]:
        """The limits that belong on the first page."""
        return [*self.notices(), self.t("limit.not_representative"), self.t("limit.dissatisfied")]

    def limits(self) -> list[str]:
        return [*self.notices(), *(self.t(f"limit.{name}") for name in LIMITS)]

    def method(self) -> list[tuple[str, list[str]]]:
        """How the analysis was made, as headings with sentences."""
        t, m = self.t, self.report.method
        counts, reading = m.get("counts", {}), m.get("reading") or {}
        data = [t(f"method.source_{m['source']}")]
        if m.get("files"):
            data.append(t("method.files", names=self.listing(m["files"])))
        data.append(t("method.period", start=self.report.period["start"], end=self.report.period["end"]))
        if self.report.period["first"]:
            data.append(t("method.covered", first=self.report.period["first"], last=self.report.period["last"]))
        if "posts" in counts:
            posts, comments = self.count("posts", counts["posts"]), self.count("comments", counts["comments"])
            data.append(t("method.collected", posts=posts, comments=comments))
        if "kept" in counts:
            data.append(self._filtered(counts))

        read = []
        if "read" in counts:
            read.append(t("method.read", read=self.count("texts", counts["read"])))
        if reading.get("stopped"):
            read.append(t(f"method.stopped.{reading['stopped']}"))
        probe = reading.get("probe") or {}
        if probe.get("read"):
            read.append(self._probe(probe))
        if "mentions" in counts:
            mentions, problems = self.count("mentions", counts["mentions"]), counts.get("problems", 0)
            read.append(t("method.found", mentions=mentions, problems=self.count("problems", problems)))
            read.append(t("method.grouping"))

        scores = [t("method.frequency"), t("method.severity")]
        weights = m.get("weights", {})
        if m.get("ranking") == "combined" and weights:
            names = [
                f"{t('report.' + ('consequences_score' if k == 'consequences' else k)).lower()} {self.share(v)}"
                for k, v in weights.items()
            ]
            scores += [t("method.score", weights=self.listing(names))]
            scores += [t("method.purpose", purpose=t(f"purpose.{m['purpose']}"))]
        elif m.get("ranking"):
            scores.append(t("method.score_one", name=t(f"report.{m['ranking']}").lower()))
        scores.append(t("report.numbers_are_computed"))

        models = m.get("models", {})
        if self.report.demo:
            used = [t("method.models_demo")]
        else:
            named = {role: self.listing(names) if names else "?" for role, names in models.items()}
            used = [t("method.models", **named)] if any(models.values()) else []
        out = [("data", data), ("reading", read), ("scores", scores), ("models", used)]
        return [(t(f"method.heading.{name}"), lines) for name, lines in out if lines]

    def _filtered(self, counts: dict[str, Any]) -> str:
        kept = self.count("texts", counts["kept"])
        gone = [
            self.count(f"filter.{name}", counts["filtered"][name])
            for name in ("duplicates", "ads", "too_short", "other_language", "other_kind")
            if counts.get("filtered", {}).get(name)
        ]
        if not gone:
            return self.t("method.filtered_none", kept=kept)
        return self.t("method.filtered", kept=kept, removed=self.listing(gone))

    def _probe(self, probe: dict[str, int]) -> str:
        return self.t(
            "method.probe", read=self.count("texts", probe["read"]), unread=self.count("texts", probe["unread"]),
            found=self.n(probe["found"]), low=self.n(probe["missed_low"]), high=self.n(probe["missed_high"]),
        )  # fmt: skip

    def subreddits(self) -> tuple[list[str], list[list[str]]]:
        """The table of subreddits and why each one was chosen."""
        rows = []
        for s in self.report.method.get("subreddits", []):
            why = s.get("why") or (self.t("method.sub.by_user") if s.get("by_user") else "")
            shares = [self.share(s[k]) if s.get(k) is not None else "" for k in ("relevance", "first_person")]
            rows.append([f"r/{s['name']}", why, self.n(s.get("docs", 0)), self.n(s.get("read", 0)), *shares])
        return self.t("method.sub.columns").split("|"), rows

    def not_chosen(self) -> str:
        m = self.report.method
        if not m.get("not_chosen"):
            return ""
        names = ", ".join(f"r/{name}" for name in m["not_chosen"])
        return self.t("method.not_chosen", subreddits=self.count("subreddits", m["not_chosen_count"]), names=names)

    def checks(self) -> list[tuple[bool | None, str, str]]:
        """Result, name and explanation of every quality check."""
        out = []
        for check in self.report.qa:
            v = check.values
            if check.id == "missed":
                line = self._probe(v)
            elif check.id == "quotes":
                line = self.t(
                    "qa.quotes.text", ok=self.n(v["ok"]), total=self.count("mentions", v["total"]), dropped=v["dropped"]
                )
            elif check.id == "members":
                line = self.t("qa.members.text", checked=self.count("mentions", v["checked"]), moved=self.n(v["moved"]))
            elif check.id == "claims":
                line = self.t(
                    "qa.claims.text", total=self.count("claims", v["total"]), supported=self.n(v["supported"]),
                    partly=self.n(v["partly"]), dropped=self.n(v["dropped"]),
                )  # fmt: skip
                if v["unchecked"]:
                    line += " " + self.t("qa.claims.unchecked", claims=self.count("claims", v["unchecked"]))
                if v["ideas"]:
                    line += " " + self.t("qa.claims.ideas", ideas=self.count("ideas", v["ideas"]))
            elif check.id == "counting" and check.ok:
                line = self.t("qa.counting.text", duplicates=self.count("duplicates", v["duplicates"]))
            elif check.id == "counting":
                line = self.t("qa.counting.bad", problems=self.count("problems", v["wrong"]))
            elif check.id == "sources":
                key = "qa.sources.text" if check.ok else "qa.sources.bad"
                line = self.t(key, references=self.count("references", v["count"]))
            else:
                line = self.t(f"qa.{check.id}.{'text' if check.ok else 'bad'}")
            out.append((check.ok, self.t(f"qa.{check.id}"), line))
        return out

    def usage(self) -> list[str]:
        u = self.report.usage
        if self.report.demo or not u.get("calls"):
            return []
        out = [
            self.t(
                "usage.line", calls=self.count("calls", u["calls"]), tokens_in=self.n(u["tokens_in"]),
                tokens_out=self.n(u["tokens_out"]), cost=self.n(u["cost"], 2), budget=self.n(u["budget"], 2),
            )
        ]  # fmt: skip
        if u.get("cached_calls"):
            out.append(self.t("usage.cached", answers=self.count("answers", u["cached_calls"])))
        if u.get("estimated"):
            out.append(self.t("usage.estimated"))
        return [*out, self.t("usage.free")]
