"""The report as PDF, Markdown and JSON. They must show the same checked data. The page is tested with the web app."""

from __future__ import annotations

import io
import json
import math
import re
from collections import Counter
from itertools import chain

import pytest
from pypdf import PdfReader

from fpf import i18n
from fpf.db import APP_SCHEMA, Db
from fpf.llm.simulated import demo_threads
from fpf.models import Claim, Quote, Report, SeverityPart
from fpf.report import document as d
from fpf.report import figures
from fpf.report.layout import FULL, LEFT, LOW, TOP
from fpf.report.markdown import DOTS, bold, markdown
from fpf.report.pdf import HEAD, Writer, pdf
from fpf.report.words import Words, address, source_line, split_quote
from fpf.sources.demo import demo_request
from tests.helpers import (
    FORUM,
    HN,
    LEMMY,
    WHERE,
    Model,
    as_saved_before,
    choosing,
    demo_internet,
    file_request,
    forum_request,
    import_demo,
    ready_for_files,
    run,
    said,
    squeeze,
    start_engine,
)


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    """One finished analysis of each kind."""
    folder = tmp_path_factory.mktemp("reports")
    out = {}
    with pytest.MonkeyPatch.context() as patch, Db(folder / "app.db", APP_SCHEMA) as app:
        patch.setenv("FPF_HOME", str(folder / "home"))
        patch.setenv("FPF_NO_KEYRING", "1")
        ready_for_files(app)
        engine = start_engine(app, Model())
        dataset = import_demo(app, folder)
        for name, request in {
            "discover-en": demo_request("discover", "en"), "discover-sv": demo_request("discover", "sv"),
            "validate-en": demo_request("validate", "en"), "validate-sv": demo_request("validate", "sv"),
            "files-en": file_request(dataset, top_n=4),
        }.items():  # fmt: skip
            run_id, status = run(engine, request)
            assert status == "done", name
            out[name] = engine.report(run_id)
        engine.close()
        # Three sites that answer, one that does not, and a forum that is not there.
        net = demo_internet()
        del net.sites["forum.manager.io"]
        engine = start_engine(app, choosing(LEMMY, HN, "forum.manager.io"), web=net.web)
        run_id, status = run(engine, forum_request(include_subs=[FORUM, "gone@lemmy.world"], report_language="sv"))
        assert status == "done"
        out["forums-sv"] = engine.report(run_id)
        engine.close()
    return out


ALL = ("discover-en", "discover-sv", "validate-en", "validate-sv", "files-en", "forums-sv")
FOOT = re.compile(r"\n[^\n]*(Page|Sida) \d+ (of|av) \d+$")


def everyone(report: Report):
    return [*report.problems, *report.adjacent]


def count_line(p, words: Words) -> str:
    """How many people, the way the Markdown file writes it."""
    return f"**{' '.join(words.frequency_line(p).split())}**"


def part_of(text: str, p, words: Words) -> str:
    """What the Markdown file says about one problem, from its title to the next problem or chapter."""
    number = f"{words.number(p.id)}. " if words.number(p.id) else ""
    head = f'<a id="{p.id.lower()}"></a>\n\n### {number}{p.title}\n'
    assert text.count(head) == 1
    return re.split(r"\n##[ #](?!#)", text[text.index(head) + len(head) :])[0]


def pdf_text(content: bytes) -> str:
    """The text of all pages, without what stands at the foot of each."""
    pages = [page.extract_text() for page in PdfReader(io.BytesIO(content)).pages]
    assert all(FOOT.search(text) for text in pages)
    return " ".join(FOOT.sub("", text) for text in pages)


@pytest.mark.parametrize("before", [False, True], ids=["now", "saved-before"])
@pytest.mark.parametrize("name", ALL)
def test_all_formats_say_the_same(reports, name, before):
    report = as_saved_before(reports[name]) if before else reports[name]
    assert Report.model_validate_json(report.model_dump_json()) == report
    texts = {"markdown": squeeze(markdown(report)), "pdf": squeeze(pdf_text(pdf(report)))}
    for kind, text in texts.items():
        wanted = said(report, Words(report, plain=kind == "markdown"))
        assert len(wanted) > 200
        missing = [w for w in wanted if squeeze(w) not in text]
        assert not missing, (kind, missing[:3])


# Where the Markdown file shows the fields that every problem has. The others depend on what the texts say.
FACTS = ("severity", "evidence", "emotions")
PARTS = ("hits", "section.description", "trend")


@pytest.mark.parametrize("name", ALL)
def test_every_required_field_is_there(reports, name):
    report = reports[name]
    text = markdown(report)
    t = i18n.translator(report.language)
    problems = "main_problem" if report.request["mode"] == "validate" else "problems"
    for key in ("summary", "table", problems, "overall", "method", "limits", "checks"):
        assert text.count(f"\n## {t(f'report.{key}')}\n") == 1, key
    words = Words(report)
    for p in everyone(report):
        own = part_of(text, p, words)
        assert own.count(count_line(p, words)) == 1
        for key in FACTS:
            assert own.count(f"\n- **{t(f'report.{key}')}:** ") == 1, key
        for key in PARTS:
            if key != "section.description" or p.deep:
                assert own.count(f"\n#### {t(f'report.{key}')}\n") == 1, key
        lines = re.findall(r"^> (?:\[(.+)\]\((.+)\)|[a-z]+\.example)", own, re.M)
        assert len(lines) == len(p.quotes) > 0
        if name in ("files-en", "forums-sv"):
            assert [link for _, link in lines] == [q.link for q in p.quotes]
    found = {s for p in report.problems for s in p.sections}
    assert {"who", "causes", "short_term", "solutions", "shortcomings", "opportunities"} <= found
    assert report.period["first"] and report.period["last"]


def test_dates_numbers_and_words_follow_the_language(reports):
    swedish, english = markdown(reports["discover-sv"]), markdown(reports["discover-en"])
    assert "## Sammanfattning" in swedish and "## Summary" in english
    assert "73,3" in swedish and "73.3" in english
    for text in (swedish, english):
        # A key that was never translated would look like this.
        assert not re.search(r"\b(report|evidence|severity|method|limit|check|dots|how|hit)\.[a-z_]+\b", text)
        assert not re.search(r"\{\w+\}", text) and "None" not in text


# Marks -------------------------------------------------------------------------------------------------------


def test_the_demo_is_never_mistaken_for_a_result(reports):
    for name in ALL[:4]:
        report = reports[name]
        mark = i18n.text(report.language, "report.demo_short")
        pages = PdfReader(io.BytesIO(pdf(report))).pages
        assert all(mark in page.extract_text() for page in pages), name
        assert mark in markdown(report)
        assert json.loads(report.model_dump_json())["demo"] is True
    assert "SYNTHETIC" not in markdown(reports["files-en"])


def test_an_unfinished_report_says_so_on_every_page(reports):
    report = reports["files-en"].model_copy(update={"complete": False})
    assert "INCOMPLETE REPORT" in markdown(report)
    assert all("INCOMPLETE REPORT" in p.extract_text() for p in PdfReader(io.BytesIO(pdf(report))).pages)


# Sources -----------------------------------------------------------------------------------------------------


def test_pdf_links_lead_to_reddit_and_to_the_quotes(reports):
    report = reports["files-en"]
    reader = PdfReader(io.BytesIO(pdf(report)))
    outside, inside = [], 0
    for page in reader.pages:
        for annotation in page.get("/Annots", []):
            item = annotation.get_object()
            if "/A" in item and "/URI" in item["/A"]:
                outside.append(item["/A"]["/URI"])
            else:
                target = item["/Dest"] if "/Dest" in item else item["/A"]["/D"]
                assert target[0].get_object()["/Type"] == "/Page"
                inside += 1
    quotes = {q.link for p in everyone(report) for q in p.quotes}
    assert quotes and quotes <= set(outside)
    assert all(re.match(r"https://www\.reddit\.com/r/(nursing|sjukvard|newgrads)/", u) for u in outside)
    assert inside > 50
    assert len(reader.outline) > 5 and reader.metadata.title == report.title


def test_markdown_references_point_at_something(reports):
    for name in ALL:
        text = markdown(reports[name])
        targets = set(re.findall(r"\]\(#([^)]+)\)", text))
        anchors = re.findall(r'<a id="([^"]+)"></a>', text)
        assert targets and targets <= set(anchors), (name, sorted(targets - set(anchors))[:5])
        assert len(anchors) == len(set(anchors))


def test_every_claim_names_its_source(reports):
    for name in ALL:
        report = reports[name]
        for p in everyone(report):
            known = {q.id for q in p.quotes}
            for claim in [*p.description, *(c for cs in p.sections.values() for c in cs)]:
                assert claim.evidence and set(claim.evidence) <= known
        ids = {p.id for p in everyone(report)} | {s["id"] for s in [*report.more, *report.weak]}
        for claim in [*report.summary, *(c for cs in report.overall.values() for c in cs)]:
            assert claim.evidence and set(claim.evidence) <= ids


def test_quotes_are_numbered_the_way_they_are_read(reports):
    for p in chain.from_iterable(map(everyone, reports.values())):
        beside, rest = figures.voices(p)
        shown = [q.id for q in [*chain.from_iterable(beside.values()), *rest]]
        assert shown == [q.id for q in p.quotes] == [str(n) for n in range(1, len(p.quotes) + 1)]
        # A quote stands beside something that rests on it.
        for section, quotes in beside.items():
            assert {q.id for q in quotes} <= {e for c in figures.claims(p, section) for e in c.evidence}
        assert not beside["opportunities"]
        assert figures.in_reading_order(p) == p


def test_a_section_gives_up_its_quote_when_it_has_another():
    """The first section takes quote 1. The second has only that one, so the first has to take quote 2 instead."""

    def claim(*evidence):
        return [Claim(text="Something.", evidence=list(evidence), kind="observation")]

    quotes = [Quote(id=i, text=i, context=i, summary="", sub="s", date="", link="") for i in "123"]

    class Problem:
        description = claim("1", "2")
        sections = {"who": claim("1"), "opportunities": claim("3")}

    problem = Problem()
    problem.quotes = quotes
    beside, rest = figures.voices(problem)
    assert [q.id for q in beside["description"]] == ["2"] and [q.id for q in beside["who"]] == ["1"]
    assert [q.id for q in rest] == ["3"]


# Pictures and tables -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ALL)
def test_every_dot_is_a_person(reports, name):
    report = reports[name]
    blocks = list(d.document(report, Words(report)))
    portraits = {b.owner: b for b in blocks if isinstance(b, d.Portrait)}
    assert set(portraits) == {p.id for p in everyone(report)}
    for p in everyone(report):
        drawn = portraits[p.id]
        assert [[one.level for one in pod] for pod in drawn.people] == p.pods
        assert sum(map(len, p.pods)) == p.authors and len(p.pods) <= p.discussions
        # A dot carries the numbers of the quotes that its person wrote. Those who say the opposite have no dot.
        numbered = sorted(quote for pod in drawn.people for one in pod for quote in one.quotes)
        assert numbered == sorted(q.id for q in p.quotes if q.person is not None)
        assert all(q.opposite for q in p.quotes if q.person is None)
        for loss, (label, people, _) in zip(Words(report).losses(p), drawn.hits.rows, strict=True):
            assert label.text == loss.name and int(people.count) == loss.people == sum(loss.levels)
            assert Counter(people.picture.groups[0]) == Counter({n: c for n, c in enumerate(loss.levels, 1) if c})
    overview = next(b for b in blocks if isinstance(b, d.Table) and b.large)
    for row in overview.rows:
        _, dots = row[1]
        assert sum(map(len, dots.groups)) == int(row[2])


def test_the_markdown_file_draws_as_many_people_as_it_says(reports):
    for report in reports.values():
        words, text = Words(report), markdown(report)
        for p in everyone(report):
            own = part_of(text, p, words).splitlines()
            line = next(line for line in own if line.startswith(count_line(p, words)))
            drawn = Counter(c for c in line if c in DOTS.values())
            assert drawn == {DOTS[level]: n for level, n in figures.tally(p.pods)}
        # The file can show no colours, so it does not speak of them outside the quotes.
        assert not re.search(r"^[^>\n].*(colour|färg)", text, re.M)


def test_a_report_from_before_shows_only_what_was_saved(reports):
    report = as_saved_before(reports["discover-en"])
    text = markdown(report)
    assert not re.search("[●◑◔○]", text.split("## The problems")[1].split("#### How hard")[0])
    portrait = next(b for b in d.document(report, Words(report)) if isinstance(b, d.Portrait))
    assert portrait.people.groups == [[None] * report.problems[0].authors]
    # Only the average was saved, so nothing is said about most of them.
    assert portrait.hits.columns[-1] == "On average" and "the average level" in text
    assert not re.search("most say|most of them", text, re.I)


@pytest.mark.parametrize(
    ("levels", "expected"),
    [([1, 1, 2], 2), ([1, 2, 4], 3), ([2, 2, 0], 1), ([1, 3, 0], 2), ([2, 1, 1], 1), ([0, 0, 1], 3)],
)
def test_most_people_are_more_than_half(levels, expected):
    """Two of four who lose a lot are not most people."""
    part = SeverityPart(dim="money", level=2.0, people=sum(levels), levels=levels)
    assert figures.typical(part) == expected


@pytest.mark.parametrize("name", ALL)
def test_the_score_can_be_computed_by_hand(reports, name):
    report = reports[name]
    ranked = [p for p in report.problems if p.kind != "main"]
    columns, rows = Words(report).scores(ranked)
    adjusted = columns[0] == i18n.text(report.language, "report.balanced")
    # Only when several sites were read is there anything to adjust.
    assert adjusted == (name == "forums-sv")
    weights = [float(re.search(r"(\d+)\s?%$", column)[1]) / 100 for column in columns[adjusted:-2]]
    assert sum(weights) == pytest.approx(1) and len(rows) == len(ranked)
    for p, cells in rows:
        *values, factor, score = (float(cell.replace(",", ".")) for cell in cells)
        people = values.pop(0) if adjusted else p.authors
        assert values[0] == pytest.approx(100 * math.log1p(people) / math.log1p(30), abs=0.15)
        assert factor * sum(v * w for v, w in zip(values, weights, strict=True)) == pytest.approx(score, abs=0.15)


def test_parts_of_a_bar_and_sizes_of_dots():
    assert figures.spread([5, 0, 2]) == [(3, 2), (1, 5)]
    assert figures.tally([[3, 2, 2], [0]]) == [(3, 1), (2, 2), (0, 1)]
    assert figures.segments([(3, 1), (2, 2), (0, 1)], 8) == [(3, 0.0, 12.5), (2, 12.5, 25.0), (0, 37.5, 12.5)]
    for sizes in (figures.TABLE_SIZES, figures.PICTURE_SIZES):
        assert [limit for limit, _ in sizes] == sorted(limit for limit, _ in sizes)
        assert figures.size(1, sizes) == sizes[0][1] and figures.size(sizes[-1][0] + 1, sizes) == "bar"


def test_an_address_is_short_and_still_leads_there():
    long = "https://www.reddit.com/r/nursing/comments/1abc23/a_very_long_title_that_nobody_types/"
    assert address(long) == "r/nursing/comments/1abc23"
    assert address("https://www.reddit.com/user/someone") == "user/someone"
    assert address("https://forum.manager.io/t/12/3") == "forum.manager.io/t/12/3"


# Several sites -----------------------------------------------------------------------------------------------


def test_the_sources_are_compared_by_people_and_not_by_size(reports):
    """The people are counted from the labels of the demo texts, without the program's own code."""
    columns, rows = Words(reports["forums-sv"]).sources()
    assert columns[0] == "Källa" and [row[0] for row in rows] == ["Hacker News", "Lemmy", "Fristående forum"]
    for (*_, read, found, share), place in zip(rows, (HN, LEMMY, FORUM), strict=True):
        own = [t for t in demo_threads() if WHERE[t["sub"]] == place and t["l"] == "P"]
        people = len({t["by"] for t in own})
        assert int(found) == people and share == f"{100 * people / int(read):.1f}".replace(".", ",")
    # One source has nothing to be compared with.
    assert Words(reports["files-en"]).sources()[1] == []


def test_what_was_not_read_is_named_with_the_reason(reports):
    report = reports["forums-sv"]
    silent, gone = Words(report).notices()
    assert "forum.manager.io (svarade inte)" in silent and "gone@lemmy.world (finns inte)" in gone
    first_page = PdfReader(io.BytesIO(pdf(report))).pages[0].extract_text()
    assert squeeze(silent) in squeeze(first_page) and squeeze(gone) in squeeze(first_page)


def read_from(report: Report, *names: str) -> Words:
    changed = report.model_copy(deep=True)
    changed.method["subreddits"] = [{"name": name, "read": 5} for name in names]
    return Words(changed, "en")


def test_what_may_be_done_with_the_texts_follows_each_source(reports):
    report = reports["forums-sv"]
    quotes, *trade = Words(report, "en").rights()
    assert quotes.startswith("The quotes belong to the people who wrote them.")
    assert trade == [
        "Texts from Hacker News may not be used commercially without permission.",
        f"The app does not know whether texts from {FORUM} and Lemmy may be used commercially.",
    ]
    # One licence says non-commercial, the other does not. GitHub's rules leave it open to all.
    words = read_from(report, "forum.manager.io", "forum.choiceofgames.com", "github.com")
    assert words.rights()[1:] == ["Texts from forum.manager.io may not be used commercially without permission."]
    words = read_from(report, "a@lemmy.world", "b@lemmy.world", "independent.example.org")
    assert "Lemmy and independent.example.org may be" in words.rights()[1]
    # Files are the user's own business.
    assert Words(reports["files-en"]).rights() == Words(reports["discover-en"]).rights() == []


def test_a_quote_from_github_names_its_project():
    quote = Quote(id="1", text="a", context="a", summary="", sub="github.com", date="2026-05-01", link="")
    assert source_line(quote) == "GitHub, 2026-05-01"
    quote.link = "https://github.com/owner/project/issues/3#issuecomment-4"
    assert source_line(quote) == "github.com/owner/project, 2026-05-01"


# Text from strangers -----------------------------------------------------------------------------------------


NASTY = "See <img src=x onerror=alert(1)> [click](javascript:alert(2)) # not a heading | *bold* `code` \U0001f62d 漢字"


def with_nasty_text(report: Report) -> Report:
    report = report.model_copy(deep=True)
    problem = report.problems[0]
    problem.title = problem.definition = NASTY
    problem.quotes[0] = Quote(**{**problem.quotes[0].model_dump(), "text": NASTY, "context": f"Before. {NASTY} After."})
    problem.description.append(Claim(text=NASTY, evidence=["1"], kind="observation"))
    return report


def test_markdown_from_strangers_stays_text(reports):
    text = markdown(with_nasty_text(reports["files-en"]))
    assert not re.search(r"(?<!\\)<img", text) and not re.search(r"(?<!\\)\]\(javascript:", text)
    assert not re.search(r"^# not a heading", text, re.M)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("- not a list", r"\- not a list"), ("1. not a list", r"1\. not a list"), ("+", r"\+"), ("---", r"\---"),
        ("2025-12-25 to 2026-12-25", "2025-12-25 to 2026-12-25"), ("3.5 hours", "3.5 hours"), ("-5 degrees", "-5 degrees"),
    ],
)  # fmt: skip
def test_only_what_would_start_a_list_is_escaped(text, expected):
    from fpf.report.markdown import escape

    assert escape(text) == expected


@pytest.mark.parametrize(
    "parts, expected",
    [
        (("I chart ", "vitals twice", ", every shift."), "I chart **vitals twice**, every shift."),
        (("Fine. ", "I counted.", " Really."), "Fine. **I counted.** Really."),
        # Markdown would show the stars here without an extra space.
        (("", "I counted.", "Really."), "**I counted.** Really."),
        (("again", "(and again)", ""), "again **(and again)**"),
    ],
)
def test_bold_words_in_markdown_keep_the_text_as_it_was(parts, expected):
    assert bold(*parts) == expected


def test_pdf_copes_with_any_character(reports):
    content = pdf(with_nasty_text(reports["files-en"]))
    assert "onerror=alert(1)" in pdf_text(content)
    assert b"/JavaScript" not in content and b"/JS" not in content


def test_the_quote_is_found_in_its_context():
    quote = Quote(
        id="1", text="I counted.", context="Fourteen clicks. i COUNTED. Really.", summary="", sub="s", date="", link=""
    )
    assert split_quote(quote) == ("Fourteen clicks. ", "i COUNTED.", " Really.")
    assert split_quote(quote.model_copy(update={"context": "Something else"})) == ("", "I counted.", "")


# Pages of the PDF file ---------------------------------------------------------------------------------------


@pytest.fixture
def written(monkeypatch):
    """Everything that is written on the pages: (page, text, style, left, right, base)."""
    out = []
    write = Writer._write

    def note(self, text, style, x, base, size):
        shown = text.rstrip().replace("{total}", "00")
        out.append((self.pdf.page_no(), shown, style, x, x + self._width(style, shown), base))
        write(self, text, style, x, base, size)

    monkeypatch.setattr(Writer, "_write", note)
    return out


def crowded(report: Report) -> Report:
    """The same report with hundreds of people behind some problems, and with long titles."""
    report = report.model_copy(deep=True)
    for number, p in enumerate(report.problems):
        times = (40, 9, 5, 2, 1)[number % 5]
        p.pods = [pod * (times if at < 2 else 1) for at, pod in enumerate(p.pods)]
        p.authors = sum(map(len, p.pods))
        for part in p.severity_parts:
            part.levels = [n * times for n in part.levels]
            part.people *= times
        if number % 2:
            p.title = f"{p.title}, and everything that follows when the same thing happens again the week after"
    return report


@pytest.mark.parametrize("name", [*ALL, "crowded"])
def test_nothing_leaves_the_page_and_no_heading_stands_alone(reports, written, name):
    pdf(crowded(reports["discover-en"]) if name == "crowded" else reports[name])
    pages = max(page for page, *_ in written)
    assert pages > 5
    for page, text, _, left, right, base in written:
        assert left > LEFT - 0.2 and right < LEFT + FULL + 0.2, (page, text)
        assert base > TOP and (base < LOW or text), (page, text)
    for page in range(1, pages + 1):
        body = [(base, text, style) for at, text, style, _, _, base in written if at == page and base < LOW + 1]
        _, text, style = max(body, key=lambda one: one[0])
        assert style != HEAD and (style.size < 11 or style.font != "bold"), (page, text)


def test_no_word_is_cut_in_a_narrow_pdf_column(reports, monkeypatch):
    whole = Writer.wrap
    cut = set()

    def wrap(self, runs, width):
        runs = list(runs)
        lines = whole(self, runs, width)
        parts = lambda text: re.split(r"[\s\u00a0]+|(?<=-)", text)  # noqa: E731
        words = {word for text, style in runs for word in parts(self._clean(style.font, text))}
        cut.update({word for line in lines for text, _, _ in line for word in parts(text)} - words - {""})
        return lines

    monkeypatch.setattr(Writer, "wrap", wrap)
    for report in reports.values():
        pdf(report)
    assert cut == set()


@pytest.mark.parametrize("number", ["1\u00a0034", "1\u00a0111", "620\u00a0175", "11\u00a0111\u00a0111", "1,1"])
def test_a_number_is_never_cut_in_a_pdf_table(reports, number):
    # Digits of equal width take more room than the usual ones, most of all the figure one.
    writer = Writer(reports["discover-en"], Words(reports["discover-en"]))
    rows = [writer._table(d.Table(["Forum", "Read"], [["a", text]], {0: 1}, {1}), 120)[1] for text in ("7", number)]
    assert rows[0].height == rows[1].height


def test_a_word_wider_than_its_column_is_cut_with_a_hyphen(reports):
    words = Words(reports["discover-en"])
    writer = Writer(reports["discover-en"], words)
    word = "Bemanningskonsekvensbeskrivningarna"
    lines = writer.wrap([(word, HEAD)], 20)
    pieces = [text for line in lines for text, _, _ in line]
    assert len(pieces) > 1 and all(piece.endswith("-") for piece in pieces[:-1])
    assert "".join(piece.removesuffix("-") for piece in pieces) == word
    assert all(sum(size for _, _, size in line) < 21.5 for line in lines)
