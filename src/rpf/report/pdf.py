"""The report as a PDF file, set like the web page: label, text and quote side by side, and people as dots."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from functools import partial

from rpf.models import Report
from rpf.report import document as d
from rpf.report.figures import Person
from rpf.report.layout import (
    ALERT,
    ALL_CORNERS,
    DOTS,
    EDGE,
    FULL,
    GOOD,
    HAIR,
    INK,
    LEFT,
    LEVELS,
    LINK,
    PAPER,
    PRESS,
    PT,
    SOFT,
    TILE,
    Atom,
    Paper,
    Run,
    Stack,
    Style,
    lined_up,
    space,
    tall,
)  # fmt: skip
from rpf.report.words import Words, source_line, split_quote

BODY = Style()
STRONG = Style(font="bold")
HINT = Style(size=8.25, color=SOFT)
SMALL = Style(size=8.5)
HEAD = Style(size=7.75, color=SOFT)
# The words around a quote are softer than the quote itself.
AROUND, QUOTED = Style(size=8.4, color=SOFT), Style(size=8.4, font="medium")
SOURCE = Style(size=7.5, color=SOFT)
MARK = Style(size=6.75, font="medium", badge=True)
PARAS = {"body": BODY, "lead": Style(size=12, color=SOFT), "hint": HINT, "intro": HINT, "strong": STRONG}
# Where the text and the quotes of a problem start, and how wide they are. Text alone gets a comfortable line.
TEXT, TEXT_WIDTH, QUOTE, QUOTE_WIDTH, READING = 33.0, 74.0, 113.0, 57.0, 112.0
# The dot at a quote, and where the text beside it starts.
SPEAKER, SAID = 4.3, 6.2


class Writer(Paper):
    def __init__(self, report: Report, words: Words, digits: int = 2):
        super().__init__(self._foot)
        self.report, self.words = report, words
        # How many digits the number of pages has. It is written before the last page is known.
        self.digits = digits
        self.pdf.set_title(report.title)
        self.pdf.set_lang(report.language)
        self.pdf.set_creator(f"{words.t('app.name')} {report.app_version}")

    def _foot(self) -> None:
        t, pdf = self.words.t, self.pdf
        base = pdf.h - 11
        marks = [t("report.demo_short")] * self.report.demo
        marks += [t("report.incomplete_short")] * (not self.report.complete)
        left = LEFT
        if marks:
            self.icon("stop", ALERT, left, base - 2.75, 3.4)
            left += 4.4
        look = Style(size=7.5, font="bold") if marks else SOURCE
        line = self.wrap([(". ".join(marks) or self.report.title, look)], 130)[0]
        self._line(line, 0, 0, left, base)
        # The library reserves the width of the placeholder. Measure with digits instead, so that the edge lines up.
        page = t("report.page", page=pdf.page_no(), total="0" * self.digits)
        text = t("report.page", page=pdf.page_no(), total="{total}")
        self._write(text, SOURCE, LEFT + FULL - self._width(SOURCE, page), base, 30)

    def write(self) -> None:
        self.pdf.add_page()
        blocks: list[d.Block | None] = [None, *d.document(self.report, self.words), None, None]
        for before, block, after, later in zip(blocks, blocks[1:], blocks[2:], blocks[3:], strict=False):
            if isinstance(block, d.Row):
                # A short last row never stands alone on the next page.
                last = isinstance(after, d.Row) and not isinstance(later, d.Row)
                self._row(block, before, after if last else None)
            elif block:
                self._add(block, before)

    # Blocks on the page ------------------------------------------------------------------------------------

    def _add(self, block: d.Block, before: d.Block | None) -> None:
        match block:
            case d.Title():
                self._title(block)
            case d.Heading():
                self._heading(block, before)
            case d.Para(text, "lead"):
                self.wait(space(1.6), *self.lines([(text, PARAS["lead"])], 140, 1.35, fit="balance"), space(5.5))
            case d.Para(text, "intro"):
                self.wait(*self.lines([(text, HINT)], READING, fit="pretty"), space(3.5))
            case d.Legend():
                self.wait(*self._legend(block), space(5))
            case d.Para():
                self.band([(0, [space(0 if isinstance(before, d.Heading) else 3), *self._stack(block, FULL)])])
            case d.Table():
                rows = self._stack(block, FULL)
                self.wait(space(4 if isinstance(before, d.Para) else 0))
                self.band([(0, rows)], keep=tall(rows) < 100)
            case d.Split():
                self._split(block)
            case _:
                self.band([(0, self._stack(block, FULL))])

    def _title(self, block: d.Title) -> None:
        name = Style(size=8.75, font="bold")

        def brand(x: float, y: float) -> None:
            self.box(x, y, 7.4, 3.5, 1.75, PRESS)
            for number, level in enumerate((1, 2, 3)):
                self.dot(x + 1.1 + number * 1.87, y + 1.0, 1.5, level)
            self._write(self.words.t("app.name"), name, x + 9.2, y + 1.75 + 0.35 * name.size * PT, 60)

        size = 30 if len(block.text) < 90 else 24
        self.band([(0, [Atom(3.5, brand), Atom(15.5)])])
        self.band([(0, self.lines([(block.text, Style(size=size, font="bold"))], 160, 1.08, fit="balance"))])
        if block.lead:
            look = Style(size=13.5, color=INK if block.strong else SOFT, font="medium" if block.strong else "regular")
            self.band([(0, [Atom(3), *self.lines([(block.lead, look)], 150, 1.35, fit="balance")])])
        for line in block.banners:
            runs = [(line, Style(size=9, font="medium"))]
            sign = Atom(4.2, partial(self._sign, "stop", ALERT, 4.2))
            width = min(max(self._bare(row) for row in self.wrap(runs, 140)) + 17, FULL)
            self.band([(0, [Atom(5), self.tile([(0, [sign]), (6.4, self.lines(runs, 140, 1.4))], width, 4.2, 3.6)])])

    def _sign(self, name: str, color: str, size: float, x: float, y: float) -> None:
        self.icon(name, color, x, y, size)  # type: ignore[arg-type]

    def _heading(self, block: d.Heading, before: d.Block | None) -> None:
        """Chapters, problems and the small headings inside a chapter."""

        def mark(x: float, y: float) -> None:
            if block.anchor:
                self.place(block.anchor, y)
            if block.level == 2 or block.anchor:
                self.pdf.set_y(y)
                self.pdf.start_section(self._clean("regular", block.text), block.level - 2)

        if block.level == 2:
            above, below, size = 15.0, 5.0, 20.0
        elif block.anchor:
            above, below, size = (6.0 if isinstance(before, d.Heading) else 14.0), 0.0, 16.0
        else:
            above, below, size = 10.0, 3.0, 11.5
        if isinstance(before, d.Columns):
            above = 11.0
        style = Style(size=size, font="bold")
        at = 0.0
        columns: list[tuple[float, Stack]] = []
        if block.number:
            at = self._width(style, block.number) + 2.8
            columns.append((0, self.lines([(block.number, replace(style, color=SOFT))], 30, 1.18)))
        columns.append((at, self.lines([(block.text, style)], 150 - at, 1.18, fit="balance")))
        self.wait(space(above), Atom(0, mark), self.beside(columns), space(below))

    def _row(self, block: d.Row, before: d.Block | None, last: d.Row | None) -> None:
        """Label, text and quotes. A line parts the topics, except right under a grey ground."""
        if isinstance(before, d.Portrait | d.Flow):
            self.wait(space(7))
        elif isinstance(before, d.Row) and not block.first:
            self.wait(space(4.6))
        else:
            line = Atom(0, partial(self.rule, FULL), gap=True)
            self.wait(space(5.5 if isinstance(before, d.Row) else 0), line, space(5.5))
        columns, whole = self._beside_each_other(block)
        after = 0.0
        if last:
            end, short = self._beside_each_other(last)
            after = max(tall(stack) for _, stack in end) + 5.5
            after = after if short and after < 20 else 0
        self.band(columns, whole, after)

    def _beside_each_other(self, block: d.Row) -> tuple[list[tuple[float, Stack]], bool]:
        """The columns of a row, and whether they have to stay on the same page."""
        at = 62.0 if block.question else TEXT
        label = self.lines([(block.label, STRONG)], at - 4, 1.35)
        width = TEXT_WIDTH if block.voices else FULL - at
        text = self._parts(block.blocks, width)
        voices: Stack = []
        for number, voice in enumerate(block.voices):
            voices += [Atom(3.2)] * (number > 0) + self._voice(voice, QUOTE_WIDTH)
        first, second, third = lined_up([label, text, voices])
        # Lists and long parts can go on over the page break.
        whole = not any(isinstance(part, d.Voices | d.Links | d.Heading) for part in block.blocks)
        return [(0, first), (at, second), (QUOTE, third)], whole

    def _parts(self, blocks: list[d.Block], width: float) -> Stack:
        """The blocks of a row under each other. A heading stays with the beginning of what it is about."""
        out: Stack = []
        held: Stack = []
        for number, part in enumerate(blocks):
            gap = space(6 if isinstance(part, d.Heading) else 1.4 if isinstance(part, d.Para) else 3.6)
            stack = self._stack(part, width)
            if isinstance(part, d.Table) and tall(stack) < 60 and number:
                stack = [self.beside([(0, stack)])]
            if isinstance(part, d.Heading) or (held and isinstance(part, d.Para)):
                out += [gap] * (number > 0 and not held)
                held += [gap, *stack] if held else stack
                continue
            stack = [gap, *stack] if number else stack
            if held:
                # The gap, and either a chart or the head of a table and two rows.
                stack = [self.beside([(0, [*held, *stack[:4]])]), *stack[4:]]
                held = []
            out += stack
        return out + held

    # Blocks as stacks --------------------------------------------------------------------------------------

    def _stack(self, block: d.Block, width: float) -> Stack:
        """A block as atoms, so that it can stand on the page, in a tile or beside something else."""
        match block:
            case d.Para(text, style):
                return self.lines([(text, PARAS[style])], min(width, READING), fit="pretty")
            case d.Heading(_, text):
                return [*self.lines([(text, STRONG)], width), Atom(0.6)]
            case d.Lines(items, owner, large):
                return self._lines(items, owner, large, min(width, READING))
            case d.Bullets(items):
                return self._bullets(items, BODY, min(width, READING))
            case d.Sheet():
                return self._sheet(block, width)
            case d.Table():
                return self._table(block, width)
            case d.Chart():
                return self._chart(block, width)
            case d.Flow():
                return [self._flow(block, width)]
            case d.Columns(items):
                part = (width - 2 * 9) / 3
                names = Style(size=8.5, font="bold")
                stacks = [
                    [*self.lines([(name, names)], part), Atom(0.4), *self.lines([(text, HINT)], part, fit="pretty")]
                    for name, text in items
                ]
                return [self.beside([(number * (part + 9), stack) for number, stack in enumerate(stacks)])]
            case d.Voices(items):
                return self._in_pairs([partial(self._voice, voice) for voice in items], width)
            case d.Links(items):
                look = Style(size=7.75, color=LINK)
                return self._in_pairs(
                    [partial(self._link, text, replace(look, link=url)) for text, url in items], width, 1.0
                )
            case d.Portrait():
                return [self._portrait(block, width)]
        return []

    def _link(self, text: str, look: Style, width: float) -> Stack:
        return self.lines([(text, look)], width)

    def _in_pairs(self, items: list, width: float, gap: float = 4.2) -> Stack:
        """Two in each line, read from left to right."""
        half = (width - 8) / 2
        out: Stack = []
        for at in range(0, len(items), 2):
            pair = [make(half) for make in items[at : at + 2]]
            out += [space(gap)] * (at > 0)
            out.append(self.beside([(number * (half + 8), stack) for number, stack in enumerate(pair)]))
        return out

    def _statement(self, line: d.Line, owner: str, look: Style) -> list[Run]:
        """The text, its mark and small numbers for what it rests on."""
        runs: list[Run] = [(line.text, look)]
        if line.mark:
            # A mark is only broken after a comma.
            mark = line.mark.replace(" ", "\u00a0").replace(",\u00a0", ", ")
            runs += [(" ", look), (mark, replace(HINT, size=8))]
        shown = [(self.words.number(ref) if not owner else ref, ref) for ref in line.refs]
        shown = [(number, ref) for number, ref in shown if number]
        # A few numbers stay together on one line, with the word before them.
        after = "\u00a0" if len(shown) < 8 else " "
        for at, (number, ref) in enumerate(shown):
            if not at:
                runs.append((after, look))
            link = self.to(f"{owner}-{ref}" if owner else ref)
            runs.append((number + (after if at < len(shown) - 1 else " "), replace(MARK, link=link)))
        return runs

    def _lines(self, items: list[d.Line], owner: str, large: bool, width: float) -> Stack:
        look = Style(size=11.5) if large else BODY
        out: Stack = []
        for number, line in enumerate(items):
            out += [Atom(3.2 if large else 1.7)] * (number > 0)
            out += self.lines(self._statement(line, owner, look), width, 1.4 if large else 1.45, fit="pretty")
        return out

    def _bullets(self, items: Iterable[str], look: Style, width: float) -> Stack:
        def point(x: float, y: float) -> None:
            self.pdf.set_fill_color(EDGE)
            self.pdf.circle(x + 0.55, y + look.size * 0.73 * PT, 0.42, style="F")

        out: Stack = []
        for number, item in enumerate(items):
            text = self.lines([(item, look)], width - 3.4, fit="pretty")
            text[0] = self.beside([(0, [Atom(0, point)]), (3.4, [text[0]])])
            out += [Atom(1.5)] * (number > 0) + [text[0]] + [self.beside([(3.4, [atom])]) for atom in text[1:]]
        return out

    def _split(self, block: d.Split) -> None:
        left: Stack = []
        for number, part in enumerate(block.blocks):
            left += [Atom(4.5 if number else 0), *self._stack(part, 104)]
        points = self._bullets(block.points, Style(size=8.5), 45)
        aside = [*self.lines([(block.heading, Style(size=10, font="bold"))], 45, 1.3), Atom(1.8), *points]
        self.band([(0, left), (FULL - 55, [self.tile([(0, aside)], 55, 5)])])

    def _sheet(self, sheet: d.Sheet, width: float) -> Stack:
        signs = {True: ("check", GOOD), None: ("note", SOFT), False: ("stop", ALERT)}
        # The names decide how much room they need.
        names = [self._width(STRONG, name) for name, _ in sheet.rows]
        at = min(max(names, default=0) + 6 + 5.5 * bool(sheet.marks), 46)
        out: Stack = []
        for number, (name, value) in enumerate(sheet.rows):
            label = self.lines([(name, STRONG)], at - 5 - 5.5 * bool(sheet.marks), 1.35)
            cells = lined_up([label, self._cell(value, BODY, min(width - at, READING + 10))])
            columns = [(5.5 if sheet.marks else 0.0, cells[0]), (at, cells[1])]
            if sheet.marks:
                icon, color = signs[sheet.marks[number]]
                columns.append((0, [Atom(0.35), Atom(4, partial(self._sign, icon, color, 4.0))]))
            row = self.beside(columns)
            out += [Atom(0, partial(self.rule, width)), Atom(2.1), row, Atom(2.1)]
        return out

    def _legend(self, legend: d.Legend) -> Stack:
        out = self.lines([(legend.text, HINT)], FULL)
        if not legend.levels:
            return out

        def draw(x: float, y: float) -> None:
            for level, name in legend.levels:
                if legend.bar:
                    self.box(x, y + 0.8, 2.3, 2.3, 0.4, LEVELS.get(level, HAIR))
                else:
                    self.dot(x, y + 0.8, 2.3, level)
                self._write(name, HINT, x + 3.3, y + 3.0, 40)
                x += 3.3 + self._width(HINT, name) + 6

        return [*out, Atom(0.6), Atom(4.2, draw)]

    def _portrait(self, p: d.Portrait, width: float) -> Atom:
        """Everyone behind a problem to the left, and how hard it hits them to the right."""
        half = 58.0
        out: Stack = []
        if isinstance(p.people, d.Bar):
            out.append(self.shares(p.people.parts, half, 4.2, TILE))
        elif isinstance(p.people, d.Dots):
            out += self.dots(_persons(p.people.groups), p.size, half, PAPER, p.people.loose)
        else:
            out += self.dots(p.people, p.size, half, PAPER, owner=p.owner)
        out += [Atom(3.4), *self.lines([(p.count, STRONG)], half, 1.35, fit="balance"), Atom(1)]
        out += [*self.lines([(p.details, HINT)], half, 1.4, fit="pretty"), Atom(3.6)]
        for name, value in p.facts:
            label = self.lines([(name, replace(SMALL, font="medium"))], 18)
            cells = lined_up([label, self.lines([(value, SMALL)], half - 19, fit="pretty")])
            row = self.beside([(0, cells[0]), (19, cells[1])])
            out += [Atom(0, partial(self.rule, half)), Atom(1.25), row, Atom(1.25)]
        right = width - 14 - half - 9
        hits = [*self.lines([(p.heading, Style(size=10, font="bold"))], right), Atom(1)]
        if p.hits:
            hits += self._table(p.hits, right, tight=True)
        if p.unsaid:
            hits += [Atom(1.6), *self.lines([(p.unsaid, HINT)], right, fit="pretty")]
        return self.tile([(0, out), (half + 9, hits)], width, 7)

    def _voice(self, voice: d.Voice, width: float) -> Stack:
        """A quote belongs to a person, so it starts with that person's dot."""
        quote, t = voice.quote, self.words.t
        before, said, after = split_quote(quote)
        text = self.lines([(before, AROUND), (said, QUOTED), (after, AROUND)], width - SAID, 1.42, fit="pretty")
        notes = [t("report.indirect")] * quote.indirect + [t("report.opposite")] * quote.opposite
        source: list[Run] = [(source_line(quote), replace(SOURCE, link=quote.link, underline=bool(quote.link)))]
        source += [(f", {', '.join(notes)}", SOURCE)] if notes else []
        name = f"{voice.owner}-{quote.id}"

        def person(x: float, y: float) -> None:
            self.place(name, y)
            self.dot(x, y + text_base - 1.05 - SPEAKER / 2, SPEAKER, voice.level, quote.id)

        text_base = text[0].base or 0
        first = Atom(text[0].height, _both(person, partial(_shifted, text[0].draw, SAID)), text_base)
        rest = [*text[1:], Atom(0.5), *self.lines(source, width - SAID, 1.35)]
        return [first, *(self.beside([(SAID, [atom])]) for atom in rest)]

    def _flow(self, flow: d.Flow, width: float) -> Atom:
        inner = width - 14
        rows: Stack = [*self.lines([(flow.title, Style(size=10, font="bold"))], inner), Atom(1.4)]
        for number, (name, value, share) in enumerate(flow.rows):
            label = self.lines([(name, BODY)], 62)
            amount = self.lines([(value, replace(BODY, font="bold"))], 16, align="right")

            def bar(x: float, y: float, share: float | None = share) -> None:
                if share is not None:
                    self.bar(x, y + 1.35, max((inner - 86) * share, 0.4), 2, EDGE, ALL_CORNERS)

            rows += [Atom(0, partial(self.rule, inner))] * (number > 0)
            rows += [Atom(1.5), self.beside([(0, label), (64, amount), (86, [Atom(4.7, bar)])]), Atom(1.5)]
        return self.tile([(0, rows)], width, 7)

    def _chart(self, chart: d.Chart, width: float) -> Stack:
        """Months as columns. The numbers are written out when there is room, since paper has nothing to point at."""
        look = Style(size=6.9, color=SOFT)
        slot = min(width / len(chart.points), 11.0)
        roomy = slot >= max(self._width(look, text) for _, value, text in chart.points if value is not None) + 1
        most = max(value or 0 for _, value, _ in chart.points) or 1
        high, foot = 21.0, 3.6

        def draw(x: float, y: float) -> None:
            ground = y + foot + high
            for number, (month, value, text) in enumerate(chart.points):
                left, middle = x + number * slot, x + (number + 0.5) * slot
                size, thick = high * (value or 0) / most, min(slot * 0.62, 6.2)
                if size > 0:
                    self.bar(middle - thick / 2, ground - size, thick, size, EDGE, "tl tr")
                if value is not None and (roomy or value == most):
                    self._write(text, look, middle - self._width(look, text) / 2, ground - size - 1.1, 20)
                year, name = month.split("-")
                if roomy:
                    self._write(name, look, middle - self._width(look, name) / 2, ground + 3.4, 10)
                    if not number or name == "01":
                        self._write(year, look, middle - self._width(look, year) / 2, ground + 6.5, 10)
                elif number in (0, len(chart.points) - 1):
                    shift = self._width(look, month) if number else 0
                    self._write(month, look, left + (slot - shift if number else 0), ground + 3.4, 20)
            self.rule(slot * len(chart.points), x, ground)

        out = [Atom(foot + high + (7.4 if roomy else 4.4), draw)]
        if chart.note:
            out += [Atom(0.8), *self.lines([(chart.note, HINT)], min(width, READING))]
        return out

    # Tables ------------------------------------------------------------------------------------------------

    def _cell(self, cell: d.Cell | list[d.Cell], look: Style, width: float, right: bool = False) -> Stack:
        """One or several things under each other in a cell."""
        out: Stack = []
        for part in cell if isinstance(cell, list) else [cell]:
            if out:
                out.append(Atom(1.3))
            match part:
                case str():
                    style = self.even(part, look) if right else look
                    out += self.lines([(part, style)], width, 1.4, "right" if right else "left", "pretty")
                case d.Name(text, target):
                    name = replace(look, font="bold", link=self.to(target) if target else "")
                    out += self.lines([(text, name)], width, 1.3, fit="pretty")
                case d.Aside(text, url):
                    out += self.lines([(text, replace(look, size=look.size - 0.6, color=SOFT, link=url))], width, 1.4)
                case d.Dots(groups, size, loose):
                    out += self.dots(_persons(groups), size, width, TILE, loose)
                case d.Bar(parts):
                    out.append(self.shares(parts, width, 2.5))
                case d.Level(people, level):
                    out.append(self._level(people, level, look))
                case d.People(count, picture, room):
                    number = self.lines([(count, self.even(count, look))], self._tens(room, look), 1.4, "right")
                    at = self._tens(room, look) + 2.2
                    cells = lined_up([number, self._cell(picture, look, width - at)])
                    out.append(self.beside([(0, cells[0]), (at, cells[1])]))
        return out

    def _tens(self, count: str, look: Style) -> float:
        """Room for a number of two digits or more, so that numbers under each other end in line."""
        return max(self._width(replace(look, font="numbers"), "00"), self._width(self.even(count, look), count))

    def _level(self, people: str, level: int, look: Style) -> Atom:
        style = Style(size=8.25, font="bold", color=PAPER if level == 3 else INK)
        wide, high = self._level_width(people), 5.3

        def draw(x: float, y: float) -> None:
            self.box(x, y, wide, high, high / 2, LEVELS.get(level, HAIR))
            self._centered(people, style, x, y, wide, high)

        return Atom(high, draw, high / 2 + 0.35 * look.size * PT)

    def _level_width(self, people: str) -> float:
        return max(5.3, self._width(Style(size=8.25, font="bold"), people) + 3)

    def _needs(self, cell: d.Cell | list[d.Cell], look: Style) -> float:
        """The width of a cell on a single line."""
        match cell:
            case str():
                return max(self._width(look, cell), self._width(self.even(cell, look), cell))
            case d.Name(text) | d.Aside(text):
                return self._width(replace(look, font="bold"), text)
            case d.Level(people):
                return self._level_width(people)
            case d.Dots(groups, size):
                return sum(len(group) for group in groups) * DOTS[size] * 1.2
            case d.Bar():
                return 18.0
            case d.People(_, picture, room):
                return self._tens(room, look) + 2.2 + self._needs(picture, look)
        return 0.0

    def _heading_width(self, title: str) -> float:
        """The least that a column needs for its heading, which may take two lines when it is long."""
        width = max((self._bare(unit) for unit in self._units([(title, HEAD)])), default=0)
        while len(self.wrap([(title, HEAD)], width)) > (2 if len(title) > 10 else 1):
            width += 0.5
        return width

    def _table(self, table: d.Table, width: float, tight: bool = False) -> Stack:
        """Columns are as wide as what they hold, and the wide ones share the rest."""
        look = Style(size=9.5) if table.large else SMALL
        name = replace(look, size=10.5) if table.large else look
        gap, pad = (4.0 if tight else 5.0), (3.1 if table.large else 1.45)
        count = len(table.columns)
        widths = []
        for at, title in enumerate(table.columns):
            needs = (self._needs(row[at], look if title else replace(name, font="bold")) for row in table.rows)
            widths.append(max([self._heading_width(title), *needs]) if at not in table.wide else 0)
        widths = [min(size, width * 0.36) for size in widths]
        free = width - sum(widths)
        # Where there are many columns they move closer together, so that the wide ones have room for whole words.
        while gap > 3 and free - gap * (count - 1) < 35 * len(table.wide):
            gap -= 0.5
        rest = max(free - gap * (count - 1), 24 * len(table.wide))
        whole = sum(table.wide.values())
        widths = [rest * table.wide[at] / whole if at in table.wide else size for at, size in enumerate(widths)]
        starts = [sum(widths[:at]) + gap * at for at in range(count)]
        full = min(starts[-1] + widths[-1], width)

        sides = ["right" if at in table.right else "left" for at in range(count)]
        heads = [
            self.lines([(title, HEAD)], widths[at] + 0.1, 1.3, sides[at]) if title else []
            for at, title in enumerate(table.columns)
        ]
        deepest = max(map(tall, heads))
        # Headings stand on the line under them, also when one of them needs two lines.
        cells = [(starts[at], [Atom(deepest - tall(stack)), *stack]) for at, stack in enumerate(heads)]
        head = self.beside([(0, [self.beside(cells), Atom(1.5), Atom(0, partial(self.rule, full))])])
        head.base = max(deepest - stack[-1].height + (stack[-1].base or 0) for stack in heads if stack)
        out = [head]
        for number, row in enumerate(table.rows):
            stacks = []
            for at, cell in enumerate(row):
                rank = isinstance(cell, str) and not table.columns[at]
                style = replace(name, font="bold", color=SOFT) if rank else name if isinstance(cell, list) else look
                stacks.append(self._cell(cell, style, widths[at] + 0.1, at in table.right))
            columns = list(zip(starts, lined_up(stacks), strict=True))
            line = self.beside(columns)
            parts: Stack = [Atom(pad), line, Atom(pad)]
            if number < len(table.rows) - 1:
                parts.append(Atom(0, partial(self.rule, full)))
            if anchor := table.anchors.get(number):
                parts.insert(0, Atom(0, partial(self._anchor, anchor)))
            atom = self.beside([(0, parts)])
            atom.head = head
            out.append(atom)
        return out

    def _anchor(self, name: str, x: float, y: float) -> None:
        self.place(name, y)


def _persons(groups: list[list[int | None]]) -> list[list[Person]]:
    return [[Person(level) for level in group] for group in groups]


def _shifted(draw, by: float, x: float, y: float) -> None:
    draw(x + by, y)


def _both(first, second):
    def draw(x: float, y: float) -> None:
        first(x, y)
        second(x, y)

    return draw


def pdf(report: Report) -> bytes:
    words = Words(report)
    writer = Writer(report, words)
    writer.write()
    if (digits := len(str(writer.pdf.page_no()))) != writer.digits:
        writer = Writer(report, words, digits)
        writer.write()
    writer.close_links()
    return bytes(writer.pdf.output())
