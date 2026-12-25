"""The report as a Markdown file. People are written as dots, since the file can show no colours."""

from __future__ import annotations

import re

from rpf.models import Quote, Report
from rpf.report import document as d
from rpf.report.figures import Person
from rpf.report.words import Words, address, split_quote

# Characters that would turn a stranger's text into links, images, headings or HTML.
_SPECIAL = re.compile(r"([\\`*_\[\]<>|#~])")
# What would make a paragraph a list or a line when it comes first.
_FIRST = re.compile(r"^(\d*)([.)+=-])(?=[\s.=+-]|$)")
# The fuller the dot, the harder the person is hit.
DOTS = {3: "●", 2: "◑", 1: "◔", 0: "○"}
# The longest bar of a chart, in characters.
LONGEST = 16


def escape(text: str) -> str:
    return _FIRST.sub(r"\1\\\2", _SPECIAL.sub(r"\\\1", re.sub(r"\s+", " ", text).strip()))


def markdown(report: Report) -> str:
    words = Words(report, plain=True)
    out: list[str] = []
    for block in d.document(report, words):
        out += _block(block, words)
    return "\n\n".join(part for part in out if part) + "\n"


def _block(block: d.Block, words: Words) -> list[str]:
    """The paragraphs of a block. Parts without anything to say are empty."""
    match block:
        case d.Title(text, lead, _, banners):
            return [f"# {escape(text)}", escape(lead), *(f"> **{escape(line)}**" for line in banners)]
        case d.Heading(level, text, anchor, number):
            title = f"{'#' * level} {number + '. ' if number else ''}{escape(text)}"
            return [f'<a id="{anchor.lower()}"></a>' if anchor else "", title]
        case d.Para(text, style):
            return [{"strong": "**{}**", "hint": "_{}_"}.get(style, "{}").format(escape(text))]
        case d.Bullets(items):
            return ["\n".join(f"- {escape(item)}" for item in items)]
        case d.Lines(items, owner):
            bullet = "- " if len(items) > 1 else ""
            return ["\n".join(bullet + _line(item, owner, words) for item in items)]
        case d.Sheet():
            return [_sheet(block, words)]
        case d.Table():
            return [_table(block)]
        case d.Chart():
            return [_chart(block, words)]
        case d.Flow(title, rows):
            return [f"### {escape(title)}", "\n".join(f"- **{escape(name)}:** {n}" for name, n, _ in rows)]
        case d.Legend(text, levels, bar):
            known = ", ".join(f"{DOTS[level]} {name}" for level, name in levels)
            return [] if bar or not levels else [f"{escape(text)} {known}."]
        case d.Columns(items):
            return ["\n".join(f"- **{escape(name)}:** {escape(text)}" for name, text in items)]
        case d.Voices(items):
            return [_voice(item, words) for item in items]
        case d.Links(items):
            return ["\n".join(f"- [{escape(text)}]({url})" for text, url in items)]
        case d.Portrait():
            return _portrait(block)
        case d.Row(label, blocks, voices, _, level):
            inside = [part for one in blocks for part in _block(one, words)]
            return [f"{'#' * level} {escape(label)}", *inside, *(_voice(voice, words) for voice in voices)]
        case d.Split(blocks, heading, points):
            inside = [part for one in blocks for part in _block(one, words)]
            return [*inside, f"### {escape(heading)}", "\n".join(f"- {escape(point)}" for point in points)]
    return []


def _line(line: d.Line, owner: str, words: Words) -> str:
    """The text, its mark, and links to the quotes or problems it rests on."""
    if owner:
        refs = [f"[[{ref}]](#{owner.lower()}-{ref})" for ref in line.refs]
    else:
        refs = [f"[[{words.number(ref)}]](#{ref.lower()})" for ref in line.refs if words.number(ref)]
    mark = [f"_({escape(line.mark)})_"] if line.mark else []
    return " ".join([escape(line.text), *mark, *refs])


def _sheet(sheet: d.Sheet, words: Words) -> str:
    results = {True: words.t("check.ok"), None: words.t("check.info"), False: words.t("check.failed")}
    out = []
    for number, (name, value) in enumerate(sheet.rows):
        parts = [_cell(part) for part in (value if isinstance(value, list) else [value])]
        # The words come before the picture.
        text = " ".join(sorted((part for part in parts if part), key=lambda part: part[0] in DOTS.values()))
        result = f"{results[sheet.marks[number]]}. " if sheet.marks else ""
        out.append(f"- **{escape(name)}:** {result}{text}")
    return "\n".join(out)


def _dots(groups: list[list[int | None]] | list[list[Person]]) -> str:
    """People as dots, with a space between discussions. Nothing when it is not known how hard they are hit."""
    levels = [[one.level if isinstance(one, Person) else one for one in group] for group in groups]
    if any(level is None for group in levels for level in group):
        return ""
    return " ".join("".join(DOTS[level] for level in group if level is not None) for group in levels)


def _cell(cell: d.Cell) -> str:
    match cell:
        case str():
            return escape(cell)
        case d.Name(text, target):
            return f"[{escape(text)}](#{target.lower()})" if target else escape(text)
        case d.Aside(text, url):
            return f"{escape(text)} [{escape(address(url))}]({url})" if url else escape(text)
        case d.Dots(groups):
            return _dots(groups)
        case d.Level(people, level):
            return f"{people} {DOTS[level]}" if level in DOTS else people
        case d.People(count, picture):
            return f"{count} {_cell(picture)}".strip()
    return ""


def _table(table: d.Table) -> str:
    """What stands under each other in a cell gets a column of its own here."""
    spread = {
        at: any(isinstance(row[at], list) and any(_cell(part) for part in row[at][1:]) for row in table.rows)
        for at in range(len(table.columns))
    }
    head, rule = [], []
    for at, title in enumerate(table.columns):
        head += [escape(title), *([""] if spread[at] else [])]
        rule += ["---:" if at in table.right else "---", *(["---"] if spread[at] else [])]
    rows = []
    for number, row in enumerate(table.rows):
        cells: list[str] = []
        for at, cell in enumerate(row):
            parts = [_cell(part) for part in (cell if isinstance(cell, list) else [cell])]
            cells += [parts[0], *([" ".join(parts[1:])] if spread[at] else [])]
        if anchor := table.anchors.get(number):
            cells[0] = f'<a id="{anchor.lower()}"></a>{cells[0]}'
        rows.append(cells)
    return "\n".join("| " + " | ".join(cells) + " |" for cells in (head, rule, *rows))


def _chart(chart: d.Chart, words: Words) -> str:
    """A row for each month, with a bar made of characters."""
    most = max(value or 0 for _, value, _ in chart.points) or 1
    rows = [f"| {words.t('report.month')} | {escape(chart.head)} |  |", "| --- | ---: | --- |"]
    for month, value, text in chart.points:
        rows.append(f"| {month} | {escape(text)} | {'█' * round(LONGEST * (value or 0) / most)} |")
    return "\n".join(rows)


def _portrait(p: d.Portrait) -> list[str]:
    people = p.people.groups if isinstance(p.people, d.Dots) else [] if isinstance(p.people, d.Bar) else p.people
    out = [
        f"**{escape(p.count)}** {_dots(people)}".strip(),
        escape(p.details),
        "\n".join(f"- **{escape(name)}:** {escape(value)}" for name, value in p.facts),
    ]
    if p.hits or p.unsaid:
        out += [f"#### {escape(p.heading)}", _table(p.hits) if p.hits else "", escape(p.unsaid)]
    return out


def bold(before: str, marked: str, after: str) -> str:
    """The marked words in bold. Spaces are kept, and added only where Markdown would not see the bold without them."""
    left = before[-1:].isspace() or (before[-1:].isalnum() and not marked[:1].isalnum())
    right = after[:1].isspace() or (after[:1].isalnum() and not marked[-1:].isalnum())
    return f"{escape(before)}{' ' * left}**{escape(marked)}**{' ' * right}{escape(after)}".strip()


def _voice(voice: d.Voice, words: Words) -> str:
    """A quote with its number, the dot of the person who wrote it, and the source on a line of its own."""
    quote: Quote = voice.quote
    notes = [words.t("report.indirect")] * quote.indirect + [words.t("report.opposite")] * quote.opposite
    place = words.t("report.source_line", sub=quote.sub, date=quote.date) if quote.date else f"r/{quote.sub}"
    source = f"[{escape(place)}]({quote.link})" if quote.link else escape(place)
    dot = f"{DOTS[voice.level]} " if voice.level is not None else ""
    text = f'<a id="{voice.owner.lower()}-{quote.id}"></a>**[{quote.id}]** {dot}{bold(*split_quote(quote))}'
    return f"> {text}\n>\n> {', '.join([source, *notes])}"
