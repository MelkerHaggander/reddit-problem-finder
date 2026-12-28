"""Text, shapes and pages: what the PDF file is drawn with.

Everything is made of atoms, which a page break never cuts. Atoms under each other are a stack, and stacks side by side
are a band. A band stays on one page whenever a page can hold it."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from functools import partial
from itertools import pairwise, product
from math import ceil
from typing import Literal

from fpdf import FPDF

from fpf.paths import resource
from fpf.report.figures import Person

# The colours of the web page in light mode.
INK, SOFT, EDGE, HAIR = "#1d1d1f", "#67676c", "#86868b", "#d9d9de"
PAPER, TILE, PRESS = "#ffffff", "#f5f5f7", "#e8e8ed"
LINK, ALERT, GOOD = "#0066cc", "#c9000f", "#1d7a34"
# How hard a person is hit. Those who state no loss are a ring, and those of whom nothing is known are grey.
LEVELS = {1: "#ffbf80", 2: "#f98012", 3: "#b83a00"}

# The page in millimetres, and how many there are to a point.
LEFT, TOP, LOW, FULL = 20.0, 20.0, 276.0, 170.0
PT = 0.3528

# How round the corners of a bar are, and which of them: top or bottom, left or right.
ROUND, ALL_CORNERS = 0.8, "tl tr br bl"

FONTS = {"regular": "400", "medium": "500", "bold": "600", "numbers": "Numbers"}


@dataclass(frozen=True)
class Style:
    size: float = 9.25
    # Numbers are digits of equal width, for columns.
    font: Literal["regular", "medium", "bold", "numbers"] = "regular"
    color: str = INK
    link: int | str = ""
    underline: bool = False
    # A small round number that leads to a quote or a problem.
    badge: bool = False


Run = tuple[str, Style]
Word = tuple[str, Style, float]
# A part of a bar: the level, where it starts and how long it is, in percent.
Share = tuple[int | None, float, float]


@dataclass
class Atom:
    height: float
    draw: Callable[[float, float], None] = lambda x, y: None
    # How far down the text stands. Text side by side is lined up by it.
    base: float | None = None
    # Space and lines between things are left out at the top of a page.
    gap: bool = False
    # What is repeated when a page break comes just before, such as the head of a table.
    head: Atom | None = None


Stack = list[Atom]


def tall(stack: Stack) -> float:
    return sum(atom.height for atom in stack)


def space(height: float) -> Atom:
    return Atom(height, gap=True)


def lined_up(stacks: list[Stack]) -> list[Stack]:
    """Move the stacks down so that their first lines of text stand on the same line."""
    lowest = max((s[0].base for s in stacks if s and s[0].base is not None), default=0)
    return [
        [Atom(lowest - s[0].base), *s] if s and s[0].base is not None and lowest - s[0].base > 0.01 else s
        for s in stacks
    ]


# Where a line can be broken: after a space, and after a hyphen between words. A no-break space is not a place to break.
_PIECES = re.compile(r"[^ \t\n\r]+[ \t\n\r]*|[ \t\n\r]+")
_HYPHENS = re.compile(r"(?<=[^\W\d_]{3}-)(?=[^\W\d_]{3})")
# A number stays on the same line as the word after it.
_NUMBER = re.compile(r"\(?\d+([.,\u00a0]\d+)*")
# The height of a badge and the space after it.
BADGE, AFTER_BADGE = 3.3, 0.7
# The size of a dot in millimetres. Large dots have room for a number.
DOTS = {"xl": 4.9, "l": 4.2, "m": 2.3, "s": 1.6, "xs": 1.05, "hit": 1.75}


class _File(FPDF):
    foot: Callable[[], None]

    def footer(self) -> None:
        self.foot()


class Paper:
    def __init__(self, foot: Callable[[], None]):
        self.pdf = _File(format="A4")
        self.pdf.foot = foot
        # Before the fonts: fpdf2 2.8 only finds the placeholder when the fonts were loaded after it was named.
        self.pdf.alias_nb_pages("{total}")
        for name, file in FONTS.items():
            self.pdf.add_font(name, "", resource("fonts") / f"InstrumentSans-{file}.ttf")
        self.pdf.add_font("symbols", "", resource("fonts") / "DejaVuSans.ttf")
        self.pdf.set_fallback_fonts(["symbols"], exact_match=False)
        symbols = set(self.pdf.fonts["symbols"].cmap)
        self._own = {name: set(self.pdf.fonts[name].cmap) for name in FONTS}
        self._known = {name: found | symbols for name, found in self._own.items()}
        self._widths: dict[tuple[str, float, str], float] = {}
        self._places: dict[str, int] = {}
        # Headings wait here until there is something to put under them, so that they never end a page.
        self.waiting: Stack = []
        self.pdf.set_margins(LEFT, TOP, LEFT)
        self.pdf.set_auto_page_break(False)
        self.pdf.c_margin = 0

    # Links -------------------------------------------------------------------------------------------------

    def to(self, name: str) -> int:
        """A link to a place that may not have been drawn yet."""
        name = name.lower()
        if name not in self._places:
            self._places[name] = self.pdf.add_link()
        return self._places[name]

    def place(self, name: str, y: float) -> None:
        self.pdf.set_link(self.to(name), y=max(y - 4, 0), page=self.pdf.page)

    def close_links(self) -> None:
        """Targets that the report never reached lead to the first page, since a PDF cannot hold a link to nowhere."""
        for link in self._places.values():
            if self.pdf.links[link].page_number is None:
                self.pdf.set_link(link, page=1)

    # Shapes ------------------------------------------------------------------------------------------------

    def box(self, x: float, y: float, w: float, h: float, radius: float, color: str) -> None:
        with self.pdf.new_path() as path:
            path.style.fill_color = color
            path.style.stroke_color = None
            path.rectangle(x, y, w, h, radius, radius)

    def bar(self, x: float, y: float, w: float, h: float, color: str, corners: str = "") -> None:
        """A bar in a chart, or a part of one."""
        a, b, c, d = (min(ROUND, w / 2, h / 2) if name in corners else 0 for name in ("tl", "tr", "br", "bl"))
        with self.pdf.new_path() as path:
            path.style.fill_color = color
            path.style.stroke_color = None
            path.move_to(x + a, y)
            path.line_to(x + w - b, y)
            path.quadratic_curve_to(x + w, y, x + w, y + b)
            path.line_to(x + w, y + h - c)
            path.quadratic_curve_to(x + w, y + h, x + w - c, y + h)
            path.line_to(x + d, y + h)
            path.quadratic_curve_to(x, y + h, x, y + h - d)
            path.line_to(x, y + a)
            path.quadratic_curve_to(x, y, x + a, y)
            path.close()

    def rule(self, width: float, x: float, y: float) -> None:
        self.pdf.set_draw_color(HAIR)
        self.pdf.set_line_width(0.18)
        self.pdf.line(x, y, x + width, y)

    def icon(self, name: Literal["check", "note", "stop"], color: str, x: float, y: float, size: float) -> None:
        self.pdf.set_draw_color(color)
        self.pdf.set_line_width(size * 0.085)
        part = size / 20
        if name == "check":
            self.pdf.polyline([(x + a * part, y + b * part) for a, b in ((4.5, 10.5), (8.25, 14.25), (15.5, 6))])
            return
        self.pdf.circle(x + size / 2, y + size / 2, 7.75 * part, style="D")
        line, dot = ((5.5, 11), 14.4) if name == "stop" else ((9, 14.5), 5.7)
        self.pdf.line(x + size / 2, y + line[0] * part, x + size / 2, y + line[1] * part)
        self.pdf.set_fill_color(color)
        self.pdf.circle(x + size / 2, y + dot * part, 1.05 * part, style="F")

    def mark(self, x: float, y: float, size: float) -> None:
        """The mark of the app, drawn as in web/templates/_macros.html."""
        unit = size / 90
        self.pdf.set_fill_color(INK)
        for column, row in product(range(3), repeat=2):
            radius = 13 if column + row == 2 else 5.5
            self.pdf.circle(x + (13 + 32 * column) * unit, y + (13 + 32 * row) * unit, radius * unit, style="F")

    def dot(self, x: float, y: float, size: float, level: int | None, text: str = "", link: int | str = "") -> None:
        """One person. The number leads to what the person wrote."""
        middle = x + size / 2, y + size / 2
        if level:
            self.pdf.set_fill_color(LEVELS[level])
            self.pdf.circle(*middle, size / 2, style="F")
        elif level is None:
            self.pdf.set_fill_color(PRESS if text else EDGE)
            self.pdf.circle(*middle, size / 2, style="F")
        else:
            edge = size * 0.09
            self.pdf.set_fill_color(PAPER)
            self.pdf.set_draw_color(EDGE)
            self.pdf.set_line_width(edge)
            self.pdf.circle(*middle, (size - edge) / 2, style="DF")
        if text:
            style = Style(size * 0.5 / PT, "bold", PAPER if level == 3 else INK)
            self._centered(text, style, x, y, size, size)
            if link:
                self.pdf.link(x, y, size, size, link)

    def dots(
        self,
        groups: list[list[Person]],
        size: str,
        width: float,
        ground: str = TILE,
        loose: bool = False,
        owner: str = "",
    ) -> Stack:
        """People as dots, in a capsule for each discussion. Those with quotes carry the number of the first one."""
        big = DOTS[size]
        pad = 0.0 if loose else 0.27 * big
        step = big * (1.2 if loose else 1.23)
        between = 0.33 * big
        fits = max(int((width - 2 * pad + step - big) / step), 1)
        lines: list[list[tuple[float, int, list[Person]]]] = [[]]
        used = 0.0
        for group in groups:
            rows = ceil(len(group) / fits)
            wide = min(len(group), fits) * step - step + big + 2 * pad
            if lines[-1] and (rows > 1 or used + wide > width + 0.01):
                lines.append([])
                used = 0.0
            lines[-1].append((used, rows, group))
            used += wide + between if rows == 1 else width
        stack: Stack = []
        for line in lines:
            high = max((rows for _, rows, _ in line), default=1) * step - step + big + 2 * pad
            if stack:
                stack.append(Atom(between))
            # The middle of a dot stands where the middle of a small letter does.
            draw = partial(self._pods, line, big, pad, step, fits, ground, owner)
            stack.append(Atom(high, draw, high / 2 + 0.78))
        return stack

    def _pods(
        self, line: list[tuple[float, int, list[Person]]], big: float, pad: float, step: float, fits: int, ground: str,
        owner: str, x: float, y: float,
    ) -> None:  # fmt: skip
        for at, rows, group in line:
            if pad:
                wide, high = min(len(group), fits) * step - step + big + 2 * pad, rows * step - step + big + 2 * pad
                self.box(x + at, y, wide, high, big / 2 + pad, ground)
            for number, person in enumerate(group):
                quote = person.quotes[0] if owner and person.quotes and big > 4 else ""
                left, top = x + at + pad + number % fits * step, y + pad + number // fits * step
                self.dot(left, top, big, person.level, quote, self.to(f"{owner}-{quote}") if quote else "")

    def shares(self, parts: list[Share], width: float, high: float, ground: str = PAPER) -> Atom:
        """People as one bar in parts, for when they are too many for dots."""

        def draw(x: float, y: float) -> None:
            for number, (level, start, share) in enumerate(parts):
                color = HAIR if level == 0 else EDGE if level is None else LEVELS[level]
                corners = "tl bl " * (number == 0) + "tr br" * (number == len(parts) - 1)
                self.bar(x + width * start / 100, y, max(width * share / 100, 0.2), high, color, corners)
            for (_, _, before), (_, start, after) in pairwise(parts):
                # A line between parts that are thinner than the line itself would hide them.
                if width * min(before, after) / 100 > 0.9:
                    self.bar(x + width * start / 100 - 0.15, y, 0.3, high, ground)

        return Atom(high, draw, high / 2 + 0.78)

    # Text --------------------------------------------------------------------------------------------------

    def _use(self, style: Style) -> None:
        self.pdf.set_font(style.font, "", style.size)
        self.pdf.set_text_color(style.color)
        # Large text looks better a little tighter.
        tighter = 0.019 if style.size > 18 else 0.012 if style.size > 12 else 0
        self.pdf.set_char_spacing(-tighter * style.size)

    def _clean(self, font: str, text: str) -> str:
        """Characters that no font here has, such as emoji, are shown as a box."""
        text = re.sub(r"[\ufe00-\ufe0f\u200b-\u200d\u2060\u00ad]", "", text)
        known = self._known[font]
        return "".join(c if c in " \t\n\r" or ord(c) in known else "\u25a1" for c in text)

    def _width(self, style: Style, text: str) -> float:
        key = (style.font, style.size, text)
        if key not in self._widths:
            self._use(style)
            self._widths[key] = self.pdf.get_string_width(text)
        if style.badge:
            return max(BADGE, self._widths[key] + 1.7) + AFTER_BADGE
        return self._widths[key]

    def even(self, text: str, style: Style) -> Style:
        """Digits of equal width, for numbers that stand under each other."""
        return replace(style, font="numbers") if text and all(ord(c) in self._own["numbers"] for c in text) else style

    def _units(self, runs: Iterable[Run]) -> list[list[Word]]:
        """What must stay on one line: words, also when a part of them has another style."""
        units: list[list[Word]] = []
        glued = False
        for text, style in runs:
            if style.badge:
                word = (text, style, self._width(style, text.strip()))
                if glued:
                    units[-1].append(word)
                else:
                    units.append([word])
                glued = text[-1] == "\u00a0"
                continue
            for piece in _PIECES.findall(self._clean(style.font, text)):
                bare = piece.rstrip(" \t\n\r")
                if not bare:
                    if units:
                        units[-1].append((" ", style, self._width(style, " ")))
                    glued = False
                    continue
                parts = _HYPHENS.split(bare)
                parts[-1] += " " * (len(piece) > len(bare))
                for part in parts:
                    if glued:
                        units[-1].append((part, style, self._width(style, part)))
                    else:
                        units.append([(part, style, self._width(style, part))])
                    glued = False
                # A number stays with what it counts.
                glued = len(piece) == len(bare) or bool(_NUMBER.fullmatch(bare))
        return units

    def _bare(self, line: list[Word]) -> float:
        """The width without the space at the end."""
        text, style, size = line[-1]
        end = 0.0 if style.badge else size - self._width(style, text.rstrip(" ")) if text.endswith(" ") else 0.0
        return sum(size for _, _, size in line) - end

    def wrap(self, runs: Iterable[Run], width: float) -> list[list[Word]]:
        """Break styled text into lines of words with their widths."""
        lines: list[list[Word]] = [[]]
        used = 0.0
        for unit in self._units(runs):
            bare = self._bare(unit)
            if lines[-1] and used + bare > width + 0.01:
                lines.append([])
                used = 0.0
            if bare <= width + 0.01:
                lines[-1].extend(unit)
                used += sum(size for _, _, size in unit)
                continue
            # Wider than the whole line, such as an address: cut where the line ends.
            for text, style, _ in unit:
                while text:
                    fits = len(text)
                    while fits > 1 and used + self._width(style, text[:fits].rstrip()) > width:
                        fits -= max((fits - 1) // 12, 1)
                    part = text[:fits]
                    if fits > 2 and text[fits - 2 : fits + 1].isalpha() and fits < len(text):
                        fits -= 1
                        part = text[:fits] + "-"
                    lines[-1].append((part, style, self._width(style, part)))
                    used += lines[-1][-1][2]
                    text = text[fits:]
                    if text:
                        lines.append([])
                        used = 0.0
        return [line for line in lines if line]

    def _narrower(self, runs: list[Run], width: float, lines: list[list[Word]], fit: str) -> list[list[Word]]:
        """Headings get lines of about the same length. Other text only avoids a last line with a single short word."""
        # A word is never cut to make the lines even.
        least = max(self._bare(unit) for unit in self._units(runs))
        if fit == "pretty":
            if self._bare(lines[-1]) > 0.2 * width:
                return lines
            for part in (0.95, 0.9, 0.85, 0.8, 0.75):
                other = self.wrap(runs, part * width) if part * width >= least else lines
                if len(other) == len(lines) and self._bare(other[-1]) > 0.2 * width:
                    return other
            return lines
        low, high = max(width / 2, least), width
        if low >= high:
            return lines
        for _ in range(7):
            middle = (low + high) / 2
            other = self.wrap(runs, middle)
            if len(other) == len(lines):
                lines, high = other, middle
            else:
                low = middle
        return lines

    def lines(
        self, runs: Iterable[Run], width: float, leading: float = 1.45, align: Literal["left", "right"] = "left",
        fit: Literal["", "pretty", "balance"] = "",
    ) -> Stack:  # fmt: skip
        """Text as a stack with one atom for each line."""
        runs = list(runs)
        found = self.wrap(runs, width)
        if fit and len(found) > 1:
            found = self._narrower(runs, width, found, fit)
        size = max((style.size for _, style in runs if not style.badge), default=9.25)
        high = size * leading * PT
        base = high / 2 + 0.3 * size * PT
        return [
            Atom(high, partial(self._line, line, width - self._bare(line) if align == "right" else 0, base), base)
            for line in found
        ]

    def _line(self, line: list[Word], shift: float, base: float, x: float, y: float) -> None:
        at = x + shift
        joined: list[Word] = []
        for text, style, size in line:
            if joined and joined[-1][1] == style and not style.badge:
                joined[-1] = (joined[-1][0] + text, style, joined[-1][2] + size)
            else:
                joined.append((text, style, size))
        for text, style, size in joined:
            if style.badge:
                wide = size - AFTER_BADGE
                top = y + base - 1.12 - BADGE / 2
                self.box(at, top, wide, BADGE, BADGE / 2, PRESS)
                self._centered(text.strip(), style, at, top, wide, BADGE)
                if style.link:
                    self.pdf.link(at, top, wide, BADGE, style.link)
            else:
                self._write(text, style, at, y + base, size)
            at += size

    def _write(self, text: str, style: Style, x: float, base: float, size: float) -> None:
        """Text on a line, from the left."""
        high = style.size * PT
        self._use(style)
        self.pdf.set_xy(x, base - 0.8 * high)
        self.pdf.cell(size, high, text, link=style.link or None)
        if style.underline:
            self.pdf.set_draw_color(EDGE)
            self.pdf.set_line_width(0.1)
            self.pdf.line(x, base + 0.45, x + self._width(style, text.rstrip()), base + 0.45)

    def _centered(self, text: str, style: Style, x: float, y: float, w: float, h: float) -> None:
        text = self._clean(style.font, text)
        plain = replace(style, badge=False, link="")
        size = self._width(plain, text)
        # Capitals and digits are about 0.7 of the size.
        self._write(text, plain, x + (w - size) / 2, y + h / 2 + 0.35 * style.size * PT, size)

    # Pages -------------------------------------------------------------------------------------------------

    def _put(self, stack: Stack, x: float, y: float) -> tuple[Stack, float]:
        """Draw as much as fits on the page. Gives what is left, and how far down it came."""
        for number, atom in enumerate(stack):
            if atom.gap and y <= TOP + 0.01:
                continue
            needed = atom.height
            if number + 1 < len(stack):
                after = stack[number + 1]
                # The head of a table needs its first row, and a last line or row never stands alone on the next page.
                if after.head is atom or (number == len(stack) - 2 and after.height < 15):
                    needed += after.height
            # What is taller than a page has to be drawn anyway.
            if y + needed > LOW + 0.01 and y > TOP + 0.01:
                return stack[number:], y
            atom.draw(x, y)
            y += atom.height
        return [], y

    def beside(self, columns: list[tuple[float, Stack]]) -> Atom:
        """Stacks side by side as one atom."""
        base = max((s[0].base for _, s in columns if s and s[0].base is not None), default=None)
        return Atom(max((tall(stack) for _, stack in columns), default=0), partial(self._columns, columns), base)

    def _columns(self, columns: list[tuple[float, Stack]], x: float, y: float) -> None:
        for at, stack in columns:
            top = y
            for atom in stack:
                atom.draw(x + at, top)
                top += atom.height

    def tile(self, columns: list[tuple[float, Stack]], width: float, pad: float, radius: float = 4.8) -> Atom:
        """Stacks side by side on a grey ground."""
        inner = self.beside(columns)

        def draw(x: float, y: float) -> None:
            self.box(x, y, width, inner.height + 2 * pad, radius, TILE)
            inner.draw(x + pad, y + pad)

        return Atom(inner.height + 2 * pad, draw)

    def wait(self, *atoms: Atom) -> None:
        self.waiting.extend(atoms)

    def band(self, columns: list[tuple[float, Stack]], keep: bool = True, after: float = 0) -> None:
        """Draw stacks side by side, under the headings that wait for them, with room for what comes after."""
        body = max(tall(stack) for _, stack in columns) + after
        lead = tall(self.waiting)
        # What may be cut still needs room for its first part.
        needed = lead + (body if keep and lead + body <= LOW - TOP else min(body, 28))
        if self.pdf.y + needed > LOW + 0.01 and self.pdf.y > TOP + 0.01:
            self.pdf.add_page()
        y = self._put(self.waiting, LEFT, self.pdf.y)[1]
        self.waiting = []
        while True:
            placed = [(x, *self._put(stack, LEFT + x, y)) for x, stack in columns]
            y = max(low for _, _, low in placed)
            if not any(rest for _, rest, _ in placed):
                break
            self.pdf.add_page()
            y = TOP
            columns = [(x, [rest[0].head, *rest] if rest and rest[0].head else rest) for x, rest, _ in placed]
        self.pdf.set_y(y)
