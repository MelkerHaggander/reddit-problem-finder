"""The report as a Markdown file."""

from __future__ import annotations

import re

from rpf.models import Quote, Report
from rpf.report import document as d
from rpf.report.words import Words, split_quote

# Characters that would turn a stranger's text into links, images, headings or HTML.
_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def escape(text: str) -> str:
    return _SPECIAL.sub(r"\\\1", re.sub(r"\s+", " ", text)).strip()


def markdown(report: Report) -> str:
    words = Words(report)
    out: list[str] = []
    for block in d.document(report):
        match block:
            case d.Heading(level, text, anchor):
                if anchor:
                    out.append(f'<a id="{anchor.lower()}"></a>')
                out.append(f"{'#' * level} {escape(text)}")
            case d.Para(text, style):
                text = escape(text)
                shapes = {"strong": "**{}**", "warning": "> **{}**", "muted": "_{}_"}
                out.append(shapes.get(style, "{}").format(text))
            case d.Facts(rows):
                out.append("\n".join(f"- **{escape(name)}:** {escape(value)}" for name, value in rows))
            case d.Bullets(items):
                out.append("\n".join(f"- {escape(item)}" for item in items))
            case d.Lines(items, owner):
                out.append("\n".join(_line(item, owner) for item in items))
            case d.Table():
                out.append(_table(block))
            case d.Trend():
                continue
            case d.Quotes(owner, items):
                out.append("\n".join(_quote(q, owner, words) for q in items))
            case d.Links(urls):
                out.append("\n".join(f"- <{url}>" for url in urls))
    return "\n\n".join(out) + "\n"


def _line(line: d.Line, owner: str) -> str:
    refs = "".join(
        f" [[{ref}]](#{owner.lower()}-{ref})" if owner else f" [[{ref}]](#{ref.lower()})" for ref in line.refs
    )
    mark = f" _({escape(line.mark)})_" if line.mark else ""
    return f"- {escape(line.text)}{mark}{refs}"


def _table(table: d.Table) -> str:
    rows = ["| " + " | ".join(escape(c) for c in table.columns) + " |"]
    rows.append("|" + "|".join("---:" if i in table.right else "---" for i in range(len(table.columns))) + "|")
    for number, row in enumerate(table.rows):
        cells = [escape(cell) for cell in row]
        if target := table.links.get(number):
            cells[1] = f"[{cells[1]}](#{target.lower()})"
        if anchor := table.anchors.get(number):
            cells[0] = f'<a id="{anchor.lower()}"></a>{cells[0]}'
        rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def bold(before: str, marked: str, after: str) -> str:
    """The marked words in bold. Spaces are kept, and added only where Markdown would not see the bold without them."""
    left = before[-1:].isspace() or (before[-1:].isalnum() and not marked[:1].isalnum())
    right = after[:1].isspace() or (after[:1].isalnum() and not marked[-1:].isalnum())
    return f"{escape(before)}{' ' * left}**{escape(marked)}**{' ' * right}{escape(after)}".strip()


def _quote(quote: Quote, owner: str, words: Words) -> str:
    notes = [words.t("report.indirect")] if quote.indirect else []
    notes += [words.t("report.opposite")] if quote.opposite else []
    place = f"r/{escape(quote.sub)}, {quote.date}" if quote.date else f"r/{escape(quote.sub)}"
    place = f"[{place}]({quote.link})" if quote.link else place
    extra = f" ({', '.join(notes)})" if notes else ""
    text = bold(*split_quote(quote))
    return f'- <a id="{owner.lower()}-{quote.id}"></a>**[{quote.id}]** {place}{extra}: {text}'
