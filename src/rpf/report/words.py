"""Turns the values in a report into sentences. The page, the PDF and the Markdown file all use these."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rpf import i18n
from rpf.models import Claim, Lang, ProblemReport, Quote, Report, SeverityPart
from rpf.pipeline.rank import IMPACT, severity_word
from rpf.report import figures
from rpf.sources import places

OVERALL = ("themes", "links", "root_causes", "hard", "opportunities")
LIMITS = ("not_representative", "dissatisfied", "order", "not_verified", "ai")
FEW_PEOPLE = 5


@dataclass(frozen=True)
class Loss:
    """What a number of people say about one kind of loss."""

    name: str
    people: int
    # How many of them are at level 1, 2 and 3. Empty in reports from before it was saved.
    levels: list[int]
    # The level that most of them reach, as a number and in words, and the heading for those words.
    typical: int
    words: str
    says: str


# A problem and what it costs people, with None for every kind of loss that nobody mentions.
LossRow = tuple[ProblemReport, list[Loss | None]]


def split_quote(quote: Quote) -> tuple[str, str, str]:
    """The words before the quote, the quote and the words after it."""
    at = quote.context.find(quote.text)
    if at < 0 and len(quote.context.lower()) == len(quote.context):
        at = quote.context.lower().find(quote.text.lower())
    if at < 0:
        return "", quote.text, ""
    end = at + len(quote.text)
    return quote.context[:at], quote.context[at:end], quote.context[end:]


def address(url: str) -> str:
    """A link in a form that is short enough to read, and that still leads there when it is typed."""
    path = url.removeprefix("https://www.reddit.com/")
    if path == url:
        return url.removeprefix("https://")
    parts = path.split("/")
    return "/".join(parts[:4]) if parts[0] == "r" and parts[2:3] == ["comments"] else path


def source_line(quote: Quote) -> str:
    """Where a quote was written, and when."""
    place = places.label(quote.sub)
    if quote.sub == places.GITHUB and quote.link:
        # The search covers every project there. The address tells which one it is.
        place = "/".join(address(quote.link).split("/")[:3])
    return f"{place}, {quote.date}" if quote.date else place


def _first_upper(text: str) -> str:
    return text[:1].upper() + text[1:]


class Words:
    def __init__(self, report: Report, lang: Lang | None = None, plain: bool = False):
        self.report = report
        self.lang: Lang = lang or report.language
        # A file that can show no colours has its own wording of the texts that speak of them.
        self.plain = plain

    def t(self, key: str, **values: object) -> str:
        own = f"{key}.plain"
        return i18n.text(self.lang, own if self.plain and i18n.has(own) else key, **values)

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

    def month_share(self, value: float | None) -> str:
        return self.t("report.trend_few") if value is None else self.share(value)

    # One problem -------------------------------------------------------------------------------------------

    @staticmethod
    def number(problem: str) -> str:
        """What the reader calls a problem: its place, or a letter and a number for those outside the ranking. The
        problem that a whole validation is about needs no number."""
        return problem[1:] if problem.startswith("P") else "" if problem == "M" else problem

    def called(self, problem: str) -> str:
        """The number and title of a problem that is referred to."""
        r = self.report
        titles = {p.id: p.title for p in [*r.problems, *r.adjacent]} | {p["id"]: p["title"] for p in [*r.more, *r.weak]}
        return f"{self.t('report.problem')} {self.number(problem)}: {titles.get(problem, '')}"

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

    def crowd(self, people: int, discussions: int) -> str:
        return self.t(
            "evidence.crowd", people=self.count("people", people), discussions=self.count("discussions", discussions)
        )

    def tally(self, pods: list[list[int]]) -> str:
        """How many people are hit how hard, hardest first."""
        found = [self.count(f"hit.{level}", n) for level, n in figures.tally(pods)]
        return self.listing(found) if found else ""

    def picture(self, people: int, discussions: int, pods: list[list[int]]) -> str:
        """A picture of people in words, for those who cannot see it."""
        parts = [self.crowd(people, discussions), self.tally(pods)]
        return ": ".join(part for part in parts if part) + "."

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

    def losses(self, p: ProblemReport) -> list[Loss]:
        """What people say about how hard the problem hits them, most stated first."""
        stated = sorted((s for s in p.severity_parts if s.people), key=lambda s: (-s.people, -(s.level or 0)))
        return [self._loss(part) for part in stated]

    def _loss(self, part: SeverityPart) -> Loss:
        typical = figures.typical(part)
        name = _first_upper(self.t(f"{'loss' if i18n.has(f'loss.{part.dim}') else 'dim'}.{part.dim}"))
        says = self.t("report.most_say" if any(part.levels) else "report.on_average")
        return Loss(name, part.people, part.levels, typical, self.t(f"level.{part.dim}.{typical}"), says)

    def unsaid(self, p: ProblemReport) -> str:
        """The kinds of loss that no text mentions. They are unknown, not zero."""
        silent = [self.t(f"dim.{s.dim}") for s in p.severity_parts if not s.people]
        if len(silent) == len(p.severity_parts):
            return self.t("severity.nothing")
        return self.t("severity.unknown", dims=self.listing(silent, "or")) if silent else ""

    def what_is_lost(self, problems: list[ProblemReport]) -> tuple[list[str], list[LossRow]]:
        """Problems against kinds of loss: names of the columns, and one row for each problem."""
        rows = []
        for p in problems:
            parts = {s.dim: s for s in p.severity_parts}
            rows.append((p, [self._loss(parts[d]) if d in parts and parts[d].people else None for d in IMPACT]))
        return [_first_upper(self.t(f"dim.{d}")) for d in IMPACT], rows

    def lost_intro(self, rows: list[LossRow]) -> str:
        known = any(any(loss.levels) for _, losses in rows for loss in losses if loss)
        return self.t("report.lost_intro" if known else "report.lost_intro.average")

    def listing(self, items: list[str], word: str = "and") -> str:
        return i18n.listing(self.lang, items, word)

    def trend(self, p: ProblemReport) -> str:
        status = p.trend.get("status", "unknown")
        if status == "unknown":
            return self.t("trend.unknown")
        return self.t(
            f"trend.{status}", first=self.share(p.trend["first"]), second=self.share(p.trend["second"])
        )  # fmt: skip

    def emotions(self, p: ProblemReport) -> str:
        if not p.emotions:
            return self.t("emotion.none")
        # The first number says what is counted, the rest follow it.
        numbers = [self.count("people", p.emotions[0]["people"]), *(self.n(e["people"]) for e in p.emotions[1:])]
        parts = [f"{self.t('emotion.' + e['name'])} ({n})" for e, n in zip(p.emotions, numbers, strict=True)]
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

    def scores(self, problems: list[ProblemReport]) -> tuple[list[str], list[tuple[ProblemReport, list[str]]]]:
        """How every score was computed: names of the columns with their weights, and one row for each problem."""
        parts = list(problems[0].parts) if problems else []
        weights = self.report.method.get("weights", {}) if len(parts) > 1 else {}
        columns = [self.t(f"report.{'consequences_score' if k == 'consequences' else k}") for k in parts]
        if weights:
            columns = [f"{name}, {self.share(weights.get(k, 1.0))}" for name, k in zip(columns, parts, strict=True)]
        # What the frequency is computed from, when that is not simply the number of people.
        evened = self.several_sites() and any(p.balanced is not None for p in problems)
        rows = []
        for p in problems:
            values = {
                "frequency": p.frequency, "severity": p.severity, "consequences": p.consequences_score,
                "spread": p.spread,
            }  # fmt: skip
            cells = [self.n(p.authors if p.balanced is None else p.balanced, 1)] if evened else []
            cells += [self.n(values[k], 1) for k in parts]
            rows.append((p, [*cells, self.n(p.evidence_factor, 3), self.n(p.score, 1)]))
        first = [self.t("report.balanced")] if evened else []
        return [*first, *columns, self.t("report.factor"), self.t("report.score")], rows

    def several_sites(self) -> bool:
        """Whether texts from more than one site were read."""
        return sum(s["sites"] for s in self.report.method.get("sources", [])) > 1

    def where(self, p: ProblemReport) -> tuple[list[str], list[list[str]]]:
        """People per forum, for problems that are found in more than one."""
        columns = [self.t(f"report.{name}") for name in ("subreddit", "people", "read", "per_100")]
        rows = [
            [places.label(s["name"]), self.n(s["people"]), self.n(s["read"]), self.n(s["per_100"], 1)]
            for s in p.subreddits
        ]
        return columns, rows if len(rows) > 1 else []

    # The whole report --------------------------------------------------------------------------------------

    def how_to_read(self) -> list[tuple[str, str]]:
        return [(self.t(f"how.{name}"), self.t(f"how.{name}.text")) for name in ("numbers", "marks", "quotes")]

    def in_short(self) -> str:
        """The result in one sentence."""
        if self.report.verdict:
            return f"{self.t('verdict.' + self.report.verdict['code'])}."
        counts = self.report.method.get("counts", {})
        if not counts.get("people"):
            return ""
        return self.t(
            "report.in_short", people=self.count("people", counts["people"]),
            problems=self.count("problems", counts.get("problems", 0)), texts=self.count("read_texts", counts["read"]),
            subreddits=self.count("subreddits", self._subreddits_read()),
        )  # fmt: skip

    def _subreddits_read(self) -> int:
        return sum(s["read"] > 0 for s in self.report.method.get("subreddits", []))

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
        texts = self.count("texts", counts.get("read", 0))
        subreddits = self.count("subreddits", self._subreddits_read())
        return self.t("fact.material_text", texts=texts, subreddits=subreddits)

    def verdict_rule(self) -> str:
        """What the conclusion of a validation does not say, and the rule it follows."""
        if not (v := self.report.verdict):
            return ""
        note = "verdict.absence" if v["code"] in ("insufficient", "contradicted") else "verdict.not_proof"
        strong, minimum = self.count("people", v["strong"]), self.count("people", v["minimum"])
        return f"{self.t(note)} {self.t('verdict.rule', strong=strong, minimum=minimum)}"

    def notices(self) -> list[str]:
        return [self.notice(n) for n in self.report.notices]

    def notice(self, notice: dict[str, Any]) -> str:
        values = {k: v for k, v in notice.items() if k != "code"}
        if "step" in values:
            values["step"] = self.t(f"step.{values['step']}")
        if "names" in values:
            values["names"] = ", ".join(places.label(name) for name in values["names"])
        for key, called in (("sources", self.site), ("places", places.label)):
            if key in values:
                found = [f"{called(s['name'])} ({self.t('reason.' + s['reason'])})" for s in values[key]]
                values[key] = ", ".join(found)
        for key in ("texts", "planned"):
            if key in values:
                values[key] = self.count("texts", values[key])
        return self.t(f"notice.{notice['code']}", **values)

    def know_first(self) -> list[str]:
        """The limits that belong on the first page."""
        return [*self.notices(), self.t("limit.not_representative"), self.t("limit.dissatisfied")]

    def limits(self) -> list[str]:
        out = [*self.notices(), *(self.t(f"limit.{name}") for name in LIMITS)]
        if self.several_sites():
            out.append(self.t("limit.several_sites"))
        return out + self.rights()

    def rights(self) -> list[str]:
        """What the reader may do with texts from open sources."""
        if not self.report.method.get("sources"):
            return []
        known = places.catalogue()
        told: dict[str, list[str]] = {"no": [], "unclear": []}
        for forum in self.report.method["subreddits"]:
            source = places.source_of(forum["name"])
            if source == "discourse":
                # Every forum has a licence of its own. NC stands for non-commercial.
                licence = known["forums"].get(forum["name"], {}).get("licence", "")
                name, rule = forum["name"], "no" if "NC" in licence else "yes" if licence else "unclear"
            else:
                name, rule = self.source(source), known["sources"][source]["allows"]["commercial"]
            if forum["read"] and rule in told and name not in told[rule]:
                told[rule].append(name)
        commercial = [self.t(f"limit.commercial_{rule}", names=self.listing(n)) for rule, n in told.items() if n]
        return [self.t("limit.rights"), *commercial]

    def method(self) -> list[tuple[str, list[str]]]:
        """How the analysis was made, as sentences under the name of each part."""
        t, m = self.t, self.report.method
        counts, reading = m.get("counts", {}), m.get("reading") or {}
        names = [self.source(s["name"], inside=True) for s in m.get("sources", [])]
        data = [t(f"method.source_{m['source']}", names=self.listing(names) if names else "?")]
        if m.get("files"):
            data.append(t("method.files", names=self.listing(m["files"])))
        data.append(t("method.period", start=self.report.period["start"], end=self.report.period["end"]))
        if self.report.period["first"]:
            data.append(t("method.covered", first=self.report.period["first"], last=self.report.period["last"]))
        if "posts" in counts:
            posts, comments = self.count("posts", counts["posts"]), self.count("comments", counts["comments"])
            key = "method.fetched" if m["source"] in ("forums", "reddit") else "method.collected"
            data.append(t(key, posts=posts, comments=comments))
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

        scores = [t("method.frequency")]
        if self.several_sites():
            scores.append(t("method.balanced"))
        scores.append(t("method.severity"))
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
        return [(name, lines) for name, lines in out if lines]

    def _filtered(self, counts: dict[str, Any]) -> str:
        kept, removed = self.count("texts", counts["kept"]), self._removed(counts)
        if not removed:
            return self.t("method.filtered_none", kept=kept)
        return self.t("method.filtered", kept=kept, removed=removed)

    def _removed(self, counts: dict[str, Any]) -> str:
        gone = [
            self.count(f"filter.{name}", counts["filtered"][name])
            for name in ("duplicates", "ads", "too_short", "other_language", "other_kind")
            if counts.get("filtered", {}).get(name)
        ]
        return self.listing(gone) if gone else ""

    def flow(self) -> list[tuple[str, int, float | None]]:
        """From everything that was collected to the problems. The share is of the collected texts."""
        counts = self.report.method.get("counts", {})
        collected = counts.get("posts", 0) + counts.get("comments", 0)
        texts = [("collected", collected), ("kept", counts.get("kept")), ("read", counts.get("read"))]
        rest = [(name, counts.get(name)) for name in ("mentions", "people", "problems")]
        return [
            (self.t(f"flow.{name}"), n, n / collected if (name, n) in texts and collected else None)
            for name, n in [*texts, *rest]
            if n is not None
        ]

    def _probe(self, probe: dict[str, int]) -> str:
        return self.t(
            "method.probe", read=self.count("texts", probe["read"]), unread=self.count("texts", probe["unread"]),
            found=self.n(probe["found"]), low=self.n(probe["missed_low"]), high=self.n(probe["missed_high"]),
        )  # fmt: skip

    def source(self, name: str, inside: bool = False) -> str:
        """The name of a source. The independent forums have no proper name, so no capital inside a sentence."""
        full = places.catalogue()["sources"][name]["name"][self.lang]
        return full[:1].lower() + full[1:] if inside and name == "discourse" else full

    def site(self, address: str) -> str:
        """The name of a source, from its own name or from the address it is read through."""
        sources = {address: name for name, address in places.SITES.items()} | {name: name for name in places.SOURCES}
        return self.source(sources[address]) if address in sources else address

    def sources(self) -> tuple[list[str], list[list[str]]]:
        """The table of open sources, when there is more than one to compare."""
        rows = [
            [
                self.source(s["name"]), self.n(s["forums"]), self.n(s["docs"]), self.n(s["read"]), self.n(s["people"]),
                self.n(100 * s["people"] / s["read"], 1) if s["read"] else "",
            ]
            for s in self.report.method.get("sources", [])
        ]  # fmt: skip
        return self.t("method.source.columns").split("|"), rows if len(rows) > 1 else []

    def subreddits(self) -> tuple[list[str], list[list[str]]]:
        """The table of forums and why each one was chosen."""
        rows = []
        for s in self.report.method.get("subreddits", []):
            why = s.get("why") or (self.t("method.sub.by_user") if s.get("by_user") else "")
            shares = [self.share(s[k]) if s.get(k) is not None else "" for k in ("relevance", "first_person")]
            rows.append([places.label(s["name"]), why, self.n(s.get("docs", 0)), self.n(s.get("read", 0)), *shares])
        return self.t("method.sub.columns").split("|"), rows

    def not_chosen(self) -> str:
        m = self.report.method
        if not m.get("not_chosen"):
            return ""
        names = ", ".join(places.label(name) for name in m["not_chosen"])
        return self.t("method.not_chosen", subreddits=self.count("subreddits", m["not_chosen_count"]), names=names)

    def checks(self) -> list[tuple[bool | None, str, str]]:
        """Result, name and explanation of every quality check."""
        out = []
        for check in self.report.qa:
            v = check.values
            if check.id == "missed":
                line = self._probe(v)
            elif check.id == "quotes":
                line = self.t("qa.quotes.text", ok=self.n(v["ok"]), total=self.count("mentions", v["total"]))
                if v["dropped"]:
                    line += " " + self.t("qa.quotes.dropped", dropped=self.count("mentions", v["dropped"]))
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

    def spending(self) -> tuple[list[str], list[list[str]]]:
        """What every step of the analysis asked of the AI models."""
        columns = [self.t(f"usage.{name}") for name in ("step", "model", "calls", "tokens_in", "tokens_out", "cost")]
        if self.report.demo or not self.report.usage.get("calls"):
            return columns, []
        return columns, [
            [
                self.t(f"estimate.{s['step']}") if i18n.has(f"estimate.{s['step']}") else s["step"], s["model"],
                self.n(s["calls"] - s["cached_calls"]), self.n(s["tokens_in"]), self.n(s["tokens_out"]),
                self.n(s["cost"], 3),
            ]
            for s in self.report.usage["steps"]
        ]  # fmt: skip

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
