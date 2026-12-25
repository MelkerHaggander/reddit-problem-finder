"""The values behind the pictures and tables. The page and the PDF file draw them, the Markdown file writes them out."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import chain, count

from rpf.models import Claim, ProblemReport, Quote, Report, SeverityPart

# The parts of a problem in reading order, in groups that belong together.
GROUPS = (
    ("description", "who", "situations"),
    ("arises", "causes"),
    ("short_term", "long_term"),
    ("coping", "solutions", "shortcomings"),
    ("contradictions", "opportunities"),
)
SECTIONS = tuple(chain.from_iterable(GROUPS))
# A share of fewer texts than this in a month says nothing.
FEW_TEXTS = 5


@dataclass(frozen=True)
class Person:
    """One dot. The level is 0 (states no loss) to 3, or None in reports from before it was saved."""

    level: int | None = None
    quotes: tuple[str, ...] = ()


def claims(p: ProblemReport, section: str) -> list[Claim]:
    return p.description if section == "description" else p.sections.get(section, [])


def topics(p: ProblemReport) -> list[list[str]]:
    """The parts that this problem has, still in their groups."""
    return [found for group in GROUPS if (found := [section for section in group if claims(p, section)])]


def people(p: ProblemReport) -> list[list[Person]]:
    """Everyone behind the problem, grouped by discussion, with the quotes each one wrote."""
    wrote: dict[int, list[str]] = defaultdict(list)
    for quote in p.quotes:
        if quote.person is not None:
            wrote[quote.person].append(quote.id)
    number = count()
    return [[Person(level, tuple(wrote[next(number)])) for level in group] for group in p.pods]


def level(p: ProblemReport, quote: Quote) -> int | None:
    """How hard the writer of a quote is hit. None when the writer is not counted."""
    everyone = list(chain.from_iterable(p.pods))
    return everyone[quote.person] if quote.person is not None and quote.person < len(everyone) else None


def typical(part: SeverityPart) -> int:
    """The highest level that more than half of the people reach. The average one if only that was saved."""
    for least in (3, 2, 1):
        if 2 * sum(part.levels[least - 1 :]) > sum(part.levels):
            return least
    return round(part.level or 0)


def voices(p: ProblemReport) -> tuple[dict[str, list[Quote]], list[Quote]]:
    """The quote that stands next to each section, and the quotes that are left.

    As many sections as possible get a quote of their own. What speaks against the problem is always shown in full, and
    ideas get none, since nobody has said them.
    """
    place = {q.id: number for number, q in enumerate(p.quotes)}
    cited = {
        section: sorted({e for c in claims(p, section) for e in c.evidence if e in place}, key=place.__getitem__)
        for section in SECTIONS
        if section != "opportunities"
    }
    owner: dict[str, str] = {}

    def give(section: str, asked: set[str]) -> bool:
        if free := next((e for e in cited[section] if e not in owner), None):
            owner[free] = section
            return True
        for e in cited[section]:
            if e not in asked:
                asked.add(e)
                # Another section may have a second quote to take instead.
                if give(owner[e], asked):
                    owner[e] = section
                    return True
        return False

    for section in cited:
        give(section, set())
    for e in cited["contradictions"]:
        if p.quotes[place[e]].opposite:
            owner.setdefault(e, "contradictions")
    beside: dict[str, list[Quote]] = {section: [] for section in SECTIONS}
    for quote in p.quotes:
        if quote.id in owner:
            beside[owner[quote.id]].append(quote)
    return beside, [q for q in p.quotes if q.id not in owner]


def in_reading_order(p: ProblemReport) -> ProblemReport:
    """Number the quotes in the order that a reader meets them."""
    beside, rest = voices(p)
    quotes = [*chain.from_iterable(beside.values()), *rest]
    new = {quote.id: str(number) for number, quote in enumerate(quotes, 1)}

    def renamed(items: list[Claim]) -> list[Claim]:
        return [
            c.model_copy(update={"evidence": sorted((new[e] for e in c.evidence if e in new), key=int)}) for c in items
        ]

    return p.model_copy(
        update={
            "quotes": [q.model_copy(update={"id": new[q.id]}) for q in quotes],
            "description": renamed(p.description),
            "sections": {name: renamed(items) for name, items in p.sections.items()},
        }
    )


# Dots get smaller as people get more, and one size is used in a whole table so that its rows can be compared.
TABLE_SIZES = ((24, "m"), (60, "s"), (150, "xs"))
PICTURE_SIZES = ((45, "xl"), (70, "l"), (120, "m"), (200, "s"), (400, "xs"))
# How many dots there is room for in one line, and in a small picture without capsules.
IN_A_ROW = 16
FEW_ENOUGH = 60


def size(most: int, sizes: tuple[tuple[int, str], ...] = TABLE_SIZES) -> str:
    """How large dots there is room for. "bar" when there are too many people for dots."""
    return next((name for limit, name in sizes if most <= limit), "bar")


def tally(pods: list[list[int]]) -> list[tuple[int, int]]:
    """Level and number of people, hardest hit first."""
    found = Counter(chain.from_iterable(pods))
    return [(n, found[n]) for n in (3, 2, 1, 0) if found[n]]


def spread(levels: list[int]) -> list[tuple[int, int]]:
    """The same for one kind of loss, from the number of people at level 1, 2 and 3."""
    return [(level_, n) for level_, n in zip((3, 2, 1), reversed(levels), strict=False) if n]


def segments(counted: list[tuple[int | None, int]], most: int) -> list[tuple[int | None, float, float]]:
    """A bar in parts: the level, where it starts and how long it is, in percent of the longest bar."""
    out, at = [], 0.0
    for level_, n in counted:
        out.append((level_, round(at, 2), round(100 * n / most, 2)))
        at += 100 * n / most
    return out


def _calendar(first: str, last: str) -> list[str]:
    """Every month between two others, written as 2026-04."""
    out = []
    year, month = map(int, first.split("-"))
    while (name := f"{year:04d}-{month:02d}") <= last:
        out.append(name)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def trend(p: ProblemReport) -> list[tuple[str, float | None]]:
    """Every month with the share of the read texts that mention the problem. None where too few were read."""
    if p.trend.get("status", "unknown") == "unknown":
        return []
    read = {s["month"]: s for s in p.trend["series"]}
    enough = {month for month, s in read.items() if s["read"] >= FEW_TEXTS}
    return [
        (month, read[month]["hits"] / read[month]["read"] if month in enough else None)
        for month in _calendar(min(read), max(read))
    ]


def months(report: Report) -> list[tuple[str, int]]:
    """The number of texts from every month of the chosen period, also the empty ones."""
    found = report.period.get("months") or {}
    if len(found) < 2:
        return []
    first = min(report.period["start"][:7], *found)
    last = max(report.period["end"][:7], *found)
    return [(month, found.get(month, 0)) for month in _calendar(first, last)]
