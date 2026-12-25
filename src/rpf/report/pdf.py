"""The report as a PDF file: labels in the left margin, text beside them, all sources last."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from rpf.models import Quote, Report
from rpf.paths import resource
from rpf.report import document as d
from rpf.report.words import Words, split_quote

INK, MUTED, PEN = (20, 32, 29), (88, 102, 97), (14, 95, 89)
MARKER, RULE, TRACK, ALERT = (255, 232, 115), (214, 221, 218), (228, 234, 232), (158, 42, 32)
LEFT, RIGHT, TOP, BOTTOM = 20.0, 20.0, 20.0, 20.0
# Width of the label column, and where the text beside it starts.
LABEL = 36.0
SIZES = {1: 21.0, 2: 15.0, 3: 11.5}


@dataclass(frozen=True)
class Style:
    font: str = "sans"
    bold: bool = False
    size: float = 9.5
    color: tuple[int, int, int] = INK
    link: int | str = ""
    marked: bool = False


BODY = Style()
SMALL = Style(size=8.0, color=MUTED)
LABELS = Style(size=8.5, bold=True, color=MUTED)
QUOTE = Style("serif", size=9.0)
PARAS = {
    "body": BODY, "lead": replace(BODY, size=10.5), "muted": SMALL, "strong": replace(BODY, bold=True),
    "warning": Style(size=9.5, bold=True, color=ALERT),
}  # fmt: skip

Run = tuple[str, Style]


class Writer(FPDF):
    def __init__(self, report: Report, words: Words):
        super().__init__(format="A4")
        self.report, self.words = report, words
        fonts = resource("fonts")
        for family, name in (("sans", "SchibstedGrotesk"), ("serif", "Literata")):
            self.add_font(family, "", fonts / f"{name}-400.ttf")
            self.add_font(family, "B", fonts / f"{name}-{700 if family == 'sans' else 600}.ttf")
        self.add_font("symbols", "", fonts / "DejaVuSans.ttf")
        self.set_fallback_fonts(["symbols"], exact_match=False)
        self._known = {f: set(self.fonts[f].cmap) | set(self.fonts["symbols"].cmap) for f in ("sans", "serif")}
        self._widths: dict[tuple[str, bool, float, str], float] = {}
        self.anchors: dict[str, int] = {}
        self._beside = False
        self.set_margins(LEFT, TOP, RIGHT)
        self.set_auto_page_break(False)
        self.c_margin = 0
        self.set_title(report.title)
        self.set_lang(report.language)
        self.set_creator(f"Reddit Problem Finder {report.app_version}")
        self.alias_nb_pages("{total}")

    # Page --------------------------------------------------------------------------------------------------

    def footer(self) -> None:
        y = self.h - 12
        self._style(replace(SMALL, size=7.5))
        self.set_xy(LEFT, y)
        banners = [
            self.words.t(k)
            for k, on in (
                ("report.demo_short", self.report.demo),
                ("report.incomplete_short", not self.report.complete),
            )
            if on
        ]
        if banners:
            self._style(Style(size=7.5, bold=True, color=ALERT))
        self.cell(120, 4, self._clean("sans", ". ".join(banners) or self.report.title))
        self._style(replace(SMALL, size=7.5))
        # The library reserves the width of the placeholder. Measure with digits instead, so the edge lines up.
        width = self.get_string_width(self.words.t("report.page", page=self.page_no(), total="00"))
        self.set_xy(self.w - RIGHT - width, y)
        self.cell(width, 4, self.words.t("report.page", page=self.page_no(), total="{total}"))

    def room(self, height: float) -> None:
        """Start a new page unless this much fits."""
        if self.y + height > self.h - BOTTOM:
            self.add_page()

    def anchor(self, name: str) -> int:
        """A link target that can be used before or after its place is known."""
        name = name.lower()
        if name not in self.anchors:
            self.anchors[name] = self.add_link()
        return self.anchors[name]

    def place(self, name: str) -> None:
        self.set_link(self.anchor(name), y=max(self.y - 4, 0), page=self.page)

    # Text --------------------------------------------------------------------------------------------------

    def _style(self, style: Style) -> None:
        self.set_font(style.font, "B" if style.bold else "", style.size)
        self.set_text_color(*style.color)

    def _clean(self, font: str, text: str) -> str:
        """Characters that no font here has, such as emoji, are shown as a box."""
        text = re.sub(r"[\ufe00-\ufe0f\u200b-\u200d\u2060]", "", text)
        known = self._known[font]
        return "".join(c if ord(c) in known else "\u25a1" for c in text)

    def _width(self, style: Style, word: str) -> float:
        key = (style.font, style.bold, style.size, word)
        if key not in self._widths:
            self.set_font(style.font, "B" if style.bold else "", style.size)
            self._widths[key] = self.get_string_width(word)
        return self._widths[key]

    def wrap(self, runs: Iterable[Run], width: float) -> list[list[tuple[str, Style, float]]]:
        """Break styled text into lines of words with their widths."""
        lines: list[list[tuple[str, Style, float]]] = [[]]
        used = 0.0
        for text, style in runs:
            for word in re.findall(r"\S+\s*|\s+", self._clean(style.font, text)):
                size = self._width(style, word)
                bare = self._width(style, word.rstrip())
                while bare > width:
                    # A single word wider than the line, such as an address.
                    cut = max(int(len(word) * width / bare) - 1, 1)
                    lines.append([(word[:cut], style, self._width(style, word[:cut]))])
                    lines.append([])
                    word, used = word[cut:], 0.0
                    size, bare = self._width(style, word), self._width(style, word.rstrip())
                if lines[-1] and used + bare > width:
                    lines.append([])
                    used = 0.0
                if not lines[-1]:
                    word = word.lstrip()
                    size = self._width(style, word)
                    if not word:
                        continue
                lines[-1].append((word, style, size))
                used += size
        return [line for line in lines if line]

    def flow(self, runs: Iterable[Run], x: float, width: float, leading: float = 1.42, keep: bool = False) -> None:
        """Write styled text in a column, line by line, over page breaks."""
        lines = self.wrap(runs, width)
        height = max((s.size for line in lines for _, s, _ in line), default=9.5) * leading * 0.3528
        if keep:
            self.room(height * len(lines))
        for line in lines:
            self.room(height)
            self._line(line, x, height)
            self.set_xy(LEFT, self.y + height)

    def _line(self, line: list[tuple[str, Style, float]], x: float, height: float) -> None:
        at, y = x, self.y
        joined: list[tuple[str, Style, float]] = []
        for word, style, size in line:
            if joined and joined[-1][1] == style:
                joined[-1] = (joined[-1][0] + word, style, joined[-1][2] + size)
            else:
                joined.append((word, style, size))
        for text, style, size in joined:
            if style.marked:
                self.set_fill_color(*MARKER)
                self.rect(at - 0.3, y + 0.4, self._width(style, text.rstrip()) + 0.6, height - 0.5, style="F")
            self._style(style)
            self.set_xy(at, y)
            self.cell(size, height, text, link=style.link or None, new_x=XPos.RIGHT, new_y=YPos.TOP)
            at += size
        self.set_xy(LEFT, y)

    # Blocks ------------------------------------------------------------------------------------------------

    @property
    def full(self) -> float:
        return self.w - LEFT - RIGHT

    def beside(self, label: str, items: list[list[Run]], gap: float = 1.0) -> None:
        """A label in the margin and one or more paragraphs beside it."""
        lines = self.wrap([(label, LABELS)], LABEL - 4)
        self.room(max(len(lines) * 4.3, 9.6))
        page, y = self.page, self.y
        for line in lines:
            self._line(line, LEFT, 4.76)
            self.set_y(self.y + 4.3)
        below = self.y
        self.set_y(y)
        for i, runs in enumerate(items):
            if i:
                self.ln(gap)
            self.flow(runs, LEFT + LABEL, self.full - LABEL)
        if self.page == page:
            self.set_y(max(self.y, below))

    def write_blocks(self) -> None:
        """Small headings become labels in the margin. What follows stays in the text column until the next heading."""
        label = ""
        for block in d.document(self.report):
            if isinstance(block, d.Heading) and block.level == 4:
                label, self._beside = block.text, True
                continue
            if isinstance(block, d.Heading | d.Table):
                self._beside = False
            self._block(block, label)
            label = ""

    def _block(self, block: d.Block, label: str) -> None:
        match block:
            case d.Heading(level, text, anchor):
                self._heading(level, text, anchor)
            case d.Para(text, style) if label or self._beside:
                self.beside(label, [[(text, PARAS[style])]])
                self.ln(1.6)
            case d.Para(text, style):
                self.flow([(text, PARAS[style])], LEFT, self.full - (0 if style == "warning" else 14))
                self.ln(2.2)
            case d.Facts(rows):
                for name, value in rows:
                    self.beside(name, [[(value, BODY)]])
                    self.ln(1.2)
                self.ln(1.2)
            case d.Bullets(items):
                self.beside(label, [[(item, BODY)] for item in items])
                self.ln(2)
            case d.Lines(items, owner):
                self.beside(label, [self._statement(item, owner) for item in items])
                self.ln(2.2)
            case d.Table():
                self._table(block)
            case d.Trend(points):
                self._trend(points)
            case d.Quotes(owner, items):
                for quote in items:
                    self._quote(quote, owner)
                self.ln(2)
            case d.Links(urls):
                self.beside("", [[(url, Style(size=8, color=PEN, link=url))] for url in urls], gap=0)
                self.ln(2)

    def _heading(self, level: int, text: str, anchor: str) -> None:
        if level == 1:
            self.flow([(text, Style(size=SIZES[1], bold=True))], LEFT, self.full, 1.18)
            self.ln(2)
            return
        self.room({2: 58, 3: 36}[level])
        if self.y > TOP + 1:
            self.ln({2: 8, 3: 5}[level])
        if anchor:
            self.place(anchor)
        if level == 2 or anchor:
            self.start_section(self._clean("sans", text), level - 2)
        self.flow(
            [(text, Style(size=SIZES[level], bold=True, color=PEN if level == 2 else INK))], LEFT, self.full, 1.25
        )
        self.ln({2: 2.5, 3: 1.8}[level])

    def _statement(self, line: d.Line, owner: str) -> list[Run]:
        runs: list[Run] = [(line.text + " ", BODY)]
        if line.mark:
            runs.append((f"({line.mark}) ", replace(SMALL, size=8.5)))
        for number, ref in enumerate(line.refs, 1):
            target = self.anchor(f"{owner}-{ref}" if owner else ref)
            # The commas keep 1, 11 and 8 from being read as 1118.
            comma = "," if number < len(line.refs) else ""
            runs.append((f"{ref}{comma} ", Style(size=7.5, bold=True, color=PEN, link=target)))
        return runs

    def _quote(self, quote: Quote, owner: str) -> None:
        self.room(14)
        self.place(f"{owner}-{quote.id}")
        t = self.words.t
        notes = [t("report.indirect")] * quote.indirect + [t("report.opposite")] * quote.opposite
        source = Style(size=7.5, color=PEN if quote.link else MUTED, link=quote.link)
        y, page = self.y, self.page
        self.flow([(quote.id, Style(size=9, bold=True))], LEFT, 8)
        self.set_y(y)
        self.flow([(f"r/{quote.sub}", source)], LEFT + 8, LABEL - 10)
        extra = ", ".join([quote.date, *notes] if quote.date else notes)
        self.flow([(extra, replace(SMALL, size=7.5))], LEFT + 8, LABEL - 10)
        below = self.y
        self.set_y(y)
        before, marked, after = split_quote(quote)
        self.flow(
            [(before, QUOTE), (marked, replace(QUOTE, marked=True)), (after, QUOTE)], LEFT + LABEL, self.full - LABEL
        )
        if self.page == page:
            self.set_y(max(self.y, below))
        self.ln(2.4)

    def _table(self, table: d.Table) -> None:
        scale = self.full / sum(table.widths)
        widths = [w * scale for w in table.widths]
        head = Style(size=7.5, bold=True, color=MUTED)
        cell = Style(size=8.5)
        for i, name in enumerate(table.columns):
            # Room for the longest word of the heading, in any language. The widest column gives it.
            missing = max((self._width(head, word) for word in name.split()), default=0) + 3.1 - widths[i]
            if missing > 0:
                widths[widths.index(max(widths))] -= missing
                widths[i] += missing

        def row(values: list[str], style: Style, target: str = "", anchor: str = "") -> None:
            wrapped = []
            for i, value in enumerate(values):
                look = replace(style, link=self.anchor(target), bold=True) if target and i == 1 else style
                wrapped.append(self.wrap([(value, look)], widths[i] - 3))
            height = style.size * 1.4 * 0.3528
            tall = max(map(len, wrapped), default=1) * height
            if self.y + tall + 2.4 > self.h - BOTTOM:
                self.add_page()
                if style is not head:
                    row(table.columns, head)
            if anchor:
                self.place(anchor)
            top, x = self.y, LEFT
            for i, lines in enumerate(wrapped):
                self.set_y(top)
                for line in lines:
                    size = sum(s for _, _, s in line)
                    self._line(line, x + (widths[i] - 3 - size if i in table.right else 0), height)
                    self.set_y(self.y + height)
                if i in table.bars and style is cell:
                    self._bar(x, top + height + 0.3, widths[i] - 3, float(values[i]) / 100)
                x += widths[i]
            self.set_y(top + max(tall, height + 2.2 if table.bars else 0) + 1.2)
            self.set_draw_color(*RULE)
            self.set_line_width(0.15)
            self.line(LEFT, self.y, LEFT + self.full - 3, self.y)
            self.set_y(self.y + 1.2)

        self.room(24)
        row(table.columns, head)
        for number, values in enumerate(table.rows):
            row(values, cell, table.links.get(number, ""), table.anchors.get(number, ""))
        self.ln(2.5)

    def _bar(self, x: float, y: float, width: float, share: float) -> None:
        self.set_fill_color(*TRACK)
        self.rect(x, y, width, 1.3, style="F")
        self.set_fill_color(*PEN)
        self.rect(x, y, width * min(max(share, 0), 1), 1.3, style="F")

    def _trend(self, points: list[tuple[str, float | None]]) -> None:
        """Columns for each month. The highest one carries its value, the axis its first and last month."""
        height, width = 16.0, self.full - LABEL
        self.room(height + 14)
        label = self.words.t("report.trend_chart")
        y = self.y + 5
        for line in self.wrap([(label, replace(SMALL, size=7.5))], LABEL - 4):
            self._line(line, LEFT, 3.8)
            self.set_y(self.y + 3.6)
        top = max(share or 0 for _, share in points) or 1
        slot = min(width / len(points), 10)
        highest = max(range(len(points)), key=lambda i: points[i][1] or 0)
        self.set_fill_color(*PEN)
        for i, (_, share) in enumerate(points):
            tall = height * (share or 0) / top
            x = LEFT + LABEL + i * slot
            if tall > 0:
                self.rect(x, y + height - tall, slot - 1.2, tall, style="F")
            if i == highest:
                self._style(replace(SMALL, size=7))
                self.set_xy(x - 5, y + height - tall - 3.6)
                self.cell(slot + 8.8, 3.4, self.words.share(share or 0), align="C")
        self.set_draw_color(*RULE)
        self.line(LEFT + LABEL, y + height, LEFT + LABEL + slot * len(points) - 1.2, y + height)
        self._style(replace(SMALL, size=7))
        self.set_xy(LEFT + LABEL, y + height + 0.8)
        self.cell(30, 3.4, points[0][0])
        self.set_xy(LEFT + LABEL + slot * len(points) - 31.2, y + height + 0.8)
        self.cell(30, 3.4, points[-1][0], align="R")
        self.set_y(y + height + 7)


def pdf(report: Report) -> bytes:
    words = Words(report)
    writer = Writer(report, words)
    writer.add_page()
    writer.write_blocks()
    # Targets that the report never reached, for example a problem that is listed without a section of its own.
    for link in writer.anchors.values():
        if writer.links[link].page_number is None:
            writer.set_link(link, page=1)
    return bytes(writer.output())
