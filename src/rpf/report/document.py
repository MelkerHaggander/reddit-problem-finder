"""The report as a plain list of blocks. The Markdown and PDF files are written from it, so they say the same."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from rpf.models import Claim, ProblemReport, Quote, Report
from rpf.report.words import OVERALL, SECTIONS, Words


@dataclass
class Heading:
    level: int
    text: str
    anchor: str = ""


@dataclass
class Para:
    text: str
    style: Literal["body", "lead", "muted", "warning", "strong"] = "body"


@dataclass
class Facts:
    rows: list[tuple[str, str]]


@dataclass
class Bullets:
    items: list[str]


@dataclass
class Line:
    """One statement with its mark and the ids of what it rests on."""

    text: str
    mark: str = ""
    refs: list[str] = field(default_factory=list)


@dataclass
class Lines:
    items: list[Line]
    # The problem whose quotes the refs point to. Empty when they point to problems.
    owner: str = ""


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]
    widths: list[int]
    right: set[int] = field(default_factory=set)
    # Row number -> anchor that the title in the second column links to.
    links: dict[int, str] = field(default_factory=dict)
    # Row number -> anchor that leads to this row, for problems without a section of their own.
    anchors: dict[int, str] = field(default_factory=dict)
    # Columns with values from 0 to 100 that can be drawn as bars.
    bars: set[int] = field(default_factory=set)


@dataclass
class Trend:
    """Share of the read texts that mention the problem, month by month."""

    points: list[tuple[str, float | None]]


@dataclass
class Quotes:
    owner: str
    items: list[Quote]


@dataclass
class Links:
    urls: list[str]


Block = Heading | Para | Facts | Bullets | Lines | Table | Trend | Quotes | Links


def _lines(words: Words, claims: list[Claim], owner: str = "") -> Lines:
    return Lines([Line(c.text, words.mark(c), c.evidence) for c in claims], owner)


def document(report: Report) -> Iterator[Block]:
    words = Words(report)
    t = words.t
    yield Heading(1, report.title)
    yield Para(f"{words.kind()}. {t('report.created', date=report.created)}.", "muted")
    for banner in words.banners():
        yield Para(banner, "warning")

    yield Heading(2, t("report.summary"), "summary")
    yield Facts(words.facts())
    if verdict := words.verdict():
        yield Heading(4, t("report.verdict"))
        yield Para(f"{verdict['headline']}.", "strong")
        yield Para(f"{verdict['text']} {verdict['note']}")
        yield Para(verdict["rule"], "muted")
    if report.summary:
        yield Heading(4, t("report.main_results"))
        yield _lines(words, report.summary)
    if not report.problems or all(p.evidence_level == "insufficient" for p in report.problems):
        yield Para(t("report.no_problems"), "strong")
    yield Heading(4, t("report.know_first"))
    yield Bullets(words.know_first())

    yield from _overview(report, words)

    if report.answers:
        yield Heading(2, t("report.answers"), "answers")
        for answer in report.answers:
            yield Heading(4, answer["question"])
            text = answer["text"] or t("report.no_answer")
            yield Lines([Line(text, t(f"report.answered.{answer['answered']}"), answer["evidence"])])

    main = [p for p in report.problems if p.kind == "main"]
    core = [p for p in report.problems if p.kind != "main"]
    if report.problems:
        yield Heading(2, t("report.main_problem" if main else "report.problems"), "problems")
        yield Para(f"{t('report.kinds_intro')} {t('report.quotes_intro')}", "muted")
    for p in main:
        yield from _problem(p, words)
    if main and core:
        yield Heading(2, t("report.facets"), "facets")
    for p in core:
        yield from _problem(p, words)
    if report.adjacent:
        yield Heading(2, t("report.adjacent"), "adjacent")
    for p in report.adjacent:
        yield from _problem(p, words)
    for name, rows in (("more", report.more), ("weak", report.weak)):
        if rows:
            yield Heading(2, t(f"report.{name}"), name)
            if name == "weak":
                people = words.count("people", report.method.get("min_evidence", 0))
                yield Para(t("report.weak_intro", minimum=people), "muted")
            yield _short_table(rows, words)

    if any(report.overall.values()):
        yield Heading(2, t("report.overall"), "overall")
        for name in OVERALL:
            if claims := report.overall.get(name):
                yield Heading(4, t(f"report.{name}"))
                yield _lines(words, claims)

    yield Heading(2, t("report.method"), "method")
    for heading, sentences in words.method():
        yield Heading(4, heading)
        yield Para(" ".join(sentences))
        if heading == t("method.heading.data"):
            columns, rows = words.subreddits()
            if rows:
                yield Table(columns, rows, [22, 40, 11, 9, 9, 12], {2, 3, 4, 5})
            if line := words.not_chosen():
                yield Para(line, "muted")
    yield Heading(2, t("report.limits"), "limits")
    yield Bullets(words.limits())
    yield Heading(2, t("report.checks"), "checks")
    marks = {True: t("check.ok"), False: t("check.failed"), None: t("check.info")}
    yield Table(
        [t("check.name"), t("check.result"), t("check.what")],
        [[name, marks[ok], line] for ok, name, line in words.checks()],
        [18, 14, 68],
    )
    if usage := words.usage():
        yield Heading(2, t("report.usage"), "usage")
        yield Para(" ".join(usage))
    yield from _sources([*report.problems, *report.adjacent], words)


def _sources(problems: list[ProblemReport], words: Words) -> Iterator[Block]:
    if not any(p.quotes for p in problems):
        return
    yield Heading(2, words.t("report.sources"), "sources")
    yield Para(words.t("report.quotes_intro"), "muted")
    for p in problems:
        if p.quotes:
            yield Heading(3, _name(p))
            yield Quotes(p.id, p.quotes)
        if p.links:
            yield Para(f"{words.t('report.more_links')}:")
            yield Links(p.links)


def _name(p: ProblemReport) -> str:
    return f"{p.rank}. {p.title}" if p.rank else p.title


def _overview(report: Report, words: Words) -> Iterator[Block]:
    t = words.t
    ranked = [p for p in report.problems if p.kind != "main"] or report.problems
    if not ranked:
        return
    yield Heading(2, t("report.table"), "overview")
    names = ("rank", "problem", "people", "discussions", "frequency", "severity", "evidence", "score")
    yield Table(
        [t(f"report.{name}") for name in names],
        [
            [
                str(p.rank or ""), p.title, words.n(p.authors), words.n(p.discussions), words.n(p.frequency),
                words.n(p.severity), t(f"evidence.{p.evidence_level}"), words.n(p.score),
            ]
            for p in ranked
        ],
        [6, 35, 10, 13, 10, 8, 12, 8],
        {0, 2, 3, 4, 5, 7},
        {i: p.id for i, p in enumerate(ranked)},
        bars={4, 5},
    )  # fmt: skip
    yield Para(t("report.numbers_are_computed"), "muted")


def _short_table(rows: list[dict], words: Words) -> Table:
    names = ("problem", "people", "discussions", "severity", "quotes")
    return Table(
        [words.t(f"report.{name}") for name in names],
        [
            [
                f"{r['rank']}. {r['title']}" if r["rank"] else r["title"], words.n(r["authors"]),
                words.n(r["discussions"]), words.n(r["severity"]), f'"{r["quote"]["text"]}"',
            ]
            for r in rows
        ],
        [31, 10, 13, 8, 38],
        {1, 2, 3},
        anchors={i: r["id"] for i, r in enumerate(rows)},
    )  # fmt: skip


def _problem(p: ProblemReport, words: Words) -> Iterator[Block]:
    """The fifteen fields of one problem, in a fixed order."""
    t = words.t
    yield Heading(3, _name(p), p.id)
    yield Para(p.definition, "lead")
    yield Facts([
        (t("report.frequency"), " ".join([words.frequency_line(p), *words.frequency_details(p)])),
        (t("report.severity"), f"{words.severity_line(p.severity)}. {words.severity_reason(p)}"),
        (t("report.evidence"), t(f"evidence.{p.evidence_level}")),
        (t("report.emotions"), words.emotions(p)),
        (t("report.trend"), words.trend(p)),
        (t("report.score"), _score(p, words)),
    ])  # fmt: skip
    if points := words.trend_points(p):
        yield Trend(points)
    if p.description:
        yield Heading(4, t("report.section.description"))
        yield _lines(words, p.description, p.id)
    for name in SECTIONS:
        if claims := p.sections.get(name):
            yield Heading(4, t(f"report.section.{name}"))
            yield _lines(words, claims, p.id)
    if unsure := words.uncertainties(p):
        yield Heading(4, t("report.missing"))
        yield Bullets(unsure)


def _score(p: ProblemReport, words: Words) -> str:
    """The sum behind the score, for example: 68 = Frequency 26 + Severity 20."""
    parts = " + ".join(f"{name.lower()} {words.n(points, 1)}" for name, _, _, points in words.score_rows(p))
    return f"{words.n(p.score, 1)} = {parts}. {words.score_note(p)}".strip()
