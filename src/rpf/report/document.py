"""The report as a plain list of blocks, in the same order as the web page.

The PDF and Markdown files are written from it, so they say the same."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from rpf.models import Claim, ProblemReport, Quote, Report
from rpf.report import figures
from rpf.report.words import OVERALL, Words, address

# What can stand in a table -----------------------------------------------------------------------------------


@dataclass
class Dots:
    """People as dots. Those in the same group wrote in the same discussion, unless the dots are loose."""

    groups: list[list[int | None]]
    size: str = "m"
    loose: bool = False


@dataclass
class Bar:
    """People as one bar, when they are too many for dots: the level, where it starts and its length in percent."""

    parts: list[tuple[int | None, float, float]]


@dataclass
class Level:
    """How many people, and how hard most of them are hit."""

    people: str
    level: int


@dataclass
class Name:
    """What a row is about. It can lead to a section of its own."""

    text: str
    target: str = ""


@dataclass
class Aside:
    """Text of less weight, such as a quote in a table."""

    text: str
    url: str = ""


@dataclass
class People:
    """How many people, and beside the number how hard they are hit."""

    count: str
    picture: Dots | Bar
    # The longest number in the column, so that the pictures start at the same place.
    room: str


Cell = str | Dots | Bar | Level | Name | Aside | People

# Blocks ------------------------------------------------------------------------------------------------------


@dataclass
class Title:
    text: str
    lead: str
    # The conclusion of a validation weighs more than a description of the material.
    strong: bool
    banners: list[str]


@dataclass
class Heading:
    level: int
    text: str
    anchor: str = ""
    # The place of a problem, or the letter and number of one outside the ranking.
    number: str = ""


@dataclass
class Para:
    """An intro looks like a hint and belongs to what comes after it."""

    text: str
    style: Literal["body", "lead", "hint", "intro", "strong"] = "body"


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
    large: bool = False


@dataclass
class Sheet:
    """Names, and what there is to say about each of them."""

    rows: list[tuple[str, Cell | list[Cell]]]
    # The result of each check.
    marks: list[bool | None] = field(default_factory=list)


@dataclass
class Table:
    columns: list[str]
    # A cell can hold several things under each other.
    rows: list[list[Cell | list[Cell]]]
    # Columns that share the space that is left when the others have what they need.
    wide: dict[int, float] = field(default_factory=dict)
    right: set[int] = field(default_factory=set)
    # Row number -> anchor that leads to this row, for problems without a section of their own.
    anchors: dict[int, str] = field(default_factory=dict)
    large: bool = False


@dataclass
class Chart:
    """One column for each month: its name, the value and the value in words. None where the value is unknown."""

    title: str
    head: str
    points: list[tuple[str, float | None, str]]
    # Why some months have no value.
    note: str = ""


@dataclass
class Flow:
    """What was left after each step: name, number and the share of what the first step had."""

    title: str
    rows: list[tuple[str, str, float | None]]


@dataclass
class Legend:
    text: str
    levels: list[tuple[int, str]]
    bar: bool = False


@dataclass
class Columns:
    """Short texts side by side, each under its name."""

    items: list[tuple[str, str]]


@dataclass
class Voice:
    """A quote with the dot of the person who wrote it."""

    owner: str
    quote: Quote
    level: int | None


@dataclass
class Voices:
    items: list[Voice]


@dataclass
class Links:
    """Addresses, each with a shorter form to show."""

    items: list[tuple[str, str]]


@dataclass
class Portrait:
    """Everyone behind a problem, and how hard it hits them."""

    owner: str
    people: list[list[figures.Person]] | Bar | Dots
    size: str
    count: str
    details: str
    facts: list[tuple[str, str]]
    heading: str
    hits: Table | None
    unsaid: str


@dataclass
class Row:
    """A label, what is said under it, and the quotes that stand beside it."""

    label: str
    blocks: list[Block]
    voices: list[Voice] = field(default_factory=list)
    # The first of the rows that belong together.
    first: bool = True
    level: int = 3
    # Longer labels, such as questions, get more room.
    question: bool = False


@dataclass
class Split:
    """The main text, and beside it the points that the reader should keep in mind."""

    blocks: list[Block]
    heading: str
    points: list[str]


Block = (
    Title | Heading | Para | Bullets | Lines | Sheet | Table | Chart | Flow | Legend | Columns | Voices | Links
    | Portrait | Row | Split
)  # fmt: skip

# The report --------------------------------------------------------------------------------------------------


def document(report: Report, words: Words) -> Iterator[Block]:
    t = words.t
    main = [p for p in report.problems if p.kind == "main"]
    core = [p for p in report.problems if p.kind != "main"]
    ranked = core or main

    yield Title(report.title, words.in_short(), report.verdict is not None, words.banners())
    yield Heading(2, t("report.summary"), "summary")
    yield Split(list(_findings(report, words, main)), t("report.know_first"), words.know_first())
    yield Heading(3, t("fact.assignment"))
    made = f"{words.kind()}. {t('report.created', date=report.created)}."
    yield Sheet([*words.facts(), (t("fact.made"), made)])
    if ranked:
        yield from _overview(ranked, words)
    if report.answers:
        yield Heading(2, t("report.answers"), "answers")
        for number, a in enumerate(report.answers):
            text = Lines([Line(a["text"] or t("report.no_answer"), "", a["evidence"])])
            verdict = Para(t(f"report.answered.{a['answered']}"), "hint")
            yield Row(a["question"], [text, verdict], first=not number, question=True)

    if report.problems:
        yield Heading(2, t("report.main_problem" if main else "report.problems"), "problems")
        yield Columns(words.how_to_read())
    for p in main or core:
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
                yield Para(t("report.weak_intro", minimum=people), "intro")
            yield _short_table(rows, words)

    if any(report.overall.values()):
        yield Heading(2, t("report.overall"), "overall")
        for name in OVERALL:
            if claims := report.overall.get(name):
                yield Row(t(f"report.{name}"), [_lines(words, claims)])
    yield from _method(report, words, ranked)
    yield Heading(2, t("report.limits"), "limits")
    yield Bullets(words.limits())
    yield Heading(2, t("report.checks"), "checks")
    checks = words.checks()
    yield Sheet([(name, line) for _, name, line in checks], [ok for ok, _, _ in checks])
    if usage := words.usage():
        columns, rows = words.spending()
        yield Heading(3, t("report.usage"))
        yield Para(" ".join(usage), "intro")
        yield Table(columns, _plain(rows), {0: 1}, {2, 3, 4, 5})


def _lines(words: Words, claims: list[Claim], owner: str = "", large: bool = False) -> Lines:
    return Lines([Line(c.text, words.mark(c), c.evidence) for c in claims], owner, large)


def _plain(rows: list[list[str]]) -> list[list[Cell | list[Cell]]]:
    return [list(row) for row in rows]


def _crowd(people: int, pods: list[list[int]], size: str, most: int) -> Dots | Bar:
    """The people behind a problem, drawn so that they can be compared with the largest one in the same table."""
    if size == "bar":
        return Bar(figures.segments(figures.tally(pods) or [(None, people)], most))
    # Reports from before the levels were saved have only the number.
    return Dots([*pods], size) if pods else Dots([[None] * people], size, loose=True)


def _findings(report: Report, words: Words, main: list[ProblemReport]) -> Iterator[Block]:
    t = words.t
    if v := report.verdict:
        supporting: list[Cell] = [words.crowd(v["people"], v["discussions"])]
        opposing: list[Cell] = [words.against(v["against"])]
        size = figures.size(main[0].authors) if main else "m"
        if main:
            supporting.insert(0, _crowd(main[0].authors, main[0].pods, size, main[0].authors))
        if 0 < v["against"] <= figures.FEW_ENOUGH and size != "bar":
            opposing.insert(0, Dots([[None] * v["against"]], size, loose=True))
        yield Sheet([(t("verdict.for"), supporting), (t("verdict.against"), opposing)])
        yield Para(words.verdict_rule(), "hint")
    if not report.problems or all(p.evidence_level == "insufficient" for p in report.problems):
        yield Para(t("report.no_problems"), "strong")
    if report.summary:
        yield _lines(words, report.summary, large=True)


def _overview(ranked: list[ProblemReport], words: Words) -> Iterator[Block]:
    t = words.t
    yield Heading(2, t("report.table"), "overview")
    most = max(p.authors for p in ranked)
    size = figures.size(most)
    yield _legend(words, size == "bar", known=bool(ranked[0].pods))
    names = ("people", "discussions", "severity", "evidence", "score")
    yield Table(
        ["", t("report.problem"), *(t(f"report.{name}") for name in names)],
        [
            [
                str(p.rank or ""), [Name(p.title, p.id), _crowd(p.authors, p.pods, size, most)], words.n(p.authors),
                words.n(p.discussions), f"{words.severity(p.severity)} {words.n(p.severity)}",
                t(f"evidence.{p.evidence_level}"), words.n(p.score, 1),
            ]
            for p in ranked
        ],
        {1: 1}, {2, 3, 6}, large=True,
    )  # fmt: skip
    yield Para(t("report.numbers_are_computed"), "hint")
    columns, rows = words.what_is_lost(ranked)
    if len(rows) > 1:
        yield Heading(3, t("report.lost"))
        yield Para(words.lost_intro(rows), "intro")
        yield Table(
            [t("report.problem"), *columns],
            [
                [Name(p.title, p.id), *(Level(words.n(x.people), x.typical) if x else "" for x in row)]
                for p, row in rows
            ],
            {0: 1},
        )


def _legend(words: Words, bar: bool, known: bool) -> Legend:
    if not known:
        return Legend(words.t("dots.unknown"), [])
    levels = [(level, words.t(f"dots.{level}")) for level in (3, 2, 1, 0)]
    return Legend(words.t("dots.bar" if bar else "dots.person"), levels, bar)


def _short_table(rows: list[dict], words: Words) -> Table:
    most = max(r["authors"] for r in rows)
    size = figures.size(most)
    names = ("problem", "people", "severity", "quote")
    return Table(
        ["", *(words.t(f"report.{name}") for name in names)],
        [
            [
                words.number(r["id"]), [Name(r["title"]), _crowd(r["authors"], r.get("pods", []), size, most)],
                words.n(r["authors"]), f"{words.severity(r['severity'])} {words.n(r['severity'])}",
                Aside(r["quote"]["text"], r["quote"].get("link", "")),
            ]
            for r in rows
        ],
        {1: 1.15, 4: 1}, {2}, {i: r["id"] for i, r in enumerate(rows)},
    )  # fmt: skip


def _problem(p: ProblemReport, words: Words) -> Iterator[Block]:
    """The fifteen fields of one problem, in a fixed order. Every section has its own quote beside it."""
    t = words.t
    yield Heading(3, p.title, p.id, words.number(p.id))
    yield Para(p.definition, "lead")
    yield _portrait(p, words)
    beside, rest = figures.voices(p)

    def voices(quotes: list[Quote]) -> list[Voice]:
        return [Voice(p.id, q, figures.level(p, q)) for q in quotes]

    for topic in figures.topics(p):
        for number, name in enumerate(topic):
            lines = _lines(words, figures.claims(p, name), p.id)
            yield Row(t(f"report.section.{name}"), [lines], voices(beside[name]), not number, 4)
    more: list[tuple[str, list[Block]]] = []
    if unsure := words.uncertainties(p):
        more.append((t("report.missing"), [Bullets(unsure) if len(unsure) > 1 else Para(unsure[0])]))
    columns, places = words.where(p)
    if places:
        more.append((t("report.where"), [Table(columns, _plain(places), {}, {1, 2, 3})]))
    development: list[Block] = [Para(words.trend(p))]
    if series := figures.trend(p):
        points = [(month, value, words.month_share(value)) for month, value in series]
        note = t("report.trend_gaps", texts=figures.FEW_TEXTS) if any(value is None for _, value in series) else ""
        development.append(Chart(t("report.trend_chart"), t("report.share"), points, note))
    more.append((t("report.trend"), development))
    if rest:
        more.append((t("report.more_voices" if p.deep else "report.quotes"), [Voices(voices(rest))]))
    if p.links:
        more.append((t("report.more_links"), [Links([(address(url), url) for url in p.links])]))
    for number, (label, blocks) in enumerate(more):
        yield Row(label, blocks, first=not number, level=4)


def _portrait(p: ProblemReport, words: Words) -> Portrait:
    t = words.t
    size = figures.size(p.authors, figures.PICTURE_SIZES)
    known = bool(p.pods) and size != "bar"
    facts = [
        (t("report.severity"), words.severity_line(p.severity)),
        (t("report.evidence"), t(f"evidence.{p.evidence_level}")),
        (t("report.emotions"), words.emotions(p)),
    ]
    rows: list[list[Cell | list[Cell]]] = []
    losses = words.losses(p)
    most = max((loss.people for loss in losses), default=0)
    dot = "hit" if most <= 10 else "xs"
    for loss in losses:
        counted = figures.spread(loss.levels) or [(None, loss.people)]
        if sum(loss.levels) and p.authors <= figures.IN_A_ROW:
            picture: Dots | Bar = Dots([[level for level, n in counted for _ in range(n)]], dot, loose=True)
        else:
            picture = Bar(figures.segments(counted, p.authors))
        rows.append([Name(loss.name), People(words.n(loss.people), picture, words.n(most)), loss.words])
    columns = [t("report.loss"), t("report.people"), losses[0].says if losses else ""]
    return Portrait(
        p.id, figures.people(p) if known else _crowd(p.authors, p.pods, size, p.authors), size, words.frequency_line(p),
        " ".join(words.frequency_details(p)), facts, t("report.hits"),
        Table(columns, rows, {2: 1}) if rows else None, words.unsaid(p),
    )  # fmt: skip


def _method(report: Report, words: Words, ranked: list[ProblemReport]) -> Iterator[Block]:
    t = words.t
    yield Heading(2, t("report.method"), "method")
    if flow := words.flow():
        yield Flow(t("report.flow"), [(name, words.n(n), share) for name, n, share in flow])
    for name, sentences in words.method():
        blocks: list[Block] = [Para(" ".join(sentences))]
        if name == "data":
            columns, rows = words.sources()
            if rows:
                blocks.append(Table(columns, _plain(rows), {0: 1}, {1, 2, 3, 4, 5}))
            columns, rows = words.subreddits()
            if rows:
                blocks.append(Table(columns, _plain(rows), {1: 1}, {2, 3, 4, 5}))
            if line := words.not_chosen():
                blocks.append(Para(line, "hint"))
            if months := figures.months(report):
                blocks.append(Heading(4, t("report.per_month")))
                points: list[tuple[str, float | None, str]] = [(month, n, words.n(n)) for month, n in months]
                blocks.append(Chart(t("report.per_month"), t("report.texts"), points))
        elif name == "scores" and ranked:
            columns, scores = words.scores(ranked)
            blocks += [Heading(4, t("report.how_scored")), Para(t("report.scores_rule"), "hint")]
            table = [[Name(p.title), *cells] for p, cells in scores]
            blocks.append(Table([t("report.problem"), *columns], table, {0: 1}, set(range(1, len(columns) + 1))))
        yield Row(t(f"method.heading.{name}"), blocks)
