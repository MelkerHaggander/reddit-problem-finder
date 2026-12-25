"""The report as page, PDF, Markdown and JSON. All four must show the same checked data."""

from __future__ import annotations

import io
import json
import re

import pytest
from pypdf import PdfReader

from rpf import i18n
from rpf.db import APP_SCHEMA, Db
from rpf.models import Claim, Quote, Report
from rpf.report.markdown import bold, markdown
from rpf.report.pdf import Writer, pdf
from rpf.report.words import SECTIONS, Words, split_quote
from rpf.sources.demo import demo_request
from tests.helpers import Model, file_request, import_demo, ready_for_files, run, start_engine


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    """One finished analysis of each kind."""
    folder = tmp_path_factory.mktemp("reports")
    out = {}
    with pytest.MonkeyPatch.context() as patch, Db(folder / "app.db", APP_SCHEMA) as app:
        patch.setenv("RPF_HOME", str(folder / "home"))
        patch.setenv("RPF_NO_KEYRING", "1")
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
    return out


ALL = ("discover-en", "discover-sv", "validate-en", "validate-sv", "files-en")


def pdf_text(content: bytes) -> str:
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)
    return re.sub(r"\s+", " ", text)


def squeeze(text: str) -> str:
    """Without spaces and escapes, since a PDF breaks lines and Markdown marks special characters."""
    return re.sub(r"[\s\\*_`>|-]+", "", text)


@pytest.mark.parametrize("name", ALL)
def test_all_formats_say_the_same(reports, name):
    report = reports[name]
    words = Words(report)
    assert Report.model_validate_json(report.model_dump_json()) == report
    texts = {"markdown": squeeze(markdown(report)), "pdf": squeeze(pdf_text(pdf(report)))}
    wanted = [report.title, *(c.text for c in report.summary)]
    for p in [*report.problems, *report.adjacent]:
        wanted += [p.title, p.definition, words.frequency_line(p), words.severity_line(p.severity), words.emotions(p)]
        wanted += [words.trend(p), *(c.text for c in p.description), *words.uncertainties(p)]
        wanted += [c.text for section in SECTIONS for c in p.sections.get(section, [])]
        wanted += [q.text for q in p.quotes]
    wanted += [c.text for claims in report.overall.values() for c in claims]
    wanted += [a["question"] for a in report.answers] + [a["text"] for a in report.answers]
    wanted += words.limits() + [line for _, _, line in words.checks()]
    wanted += [s for _, sentences in words.method() for s in sentences]
    assert len(wanted) > 100
    for kind, text in texts.items():
        missing = [w for w in wanted if squeeze(w) not in text]
        assert not missing, (kind, missing[:3])


@pytest.mark.parametrize("name", ALL)
def test_every_required_field_is_there(reports, name):
    report = reports[name]
    text = markdown(report)
    t = i18n.translator(report.language)
    for key in ("summary", "table", "problems", "overall", "method", "limits", "checks", "sources"):
        if key == "problems" and report.request["mode"] == "validate":
            key = "main_problem"
        assert f"## {t(f'report.{key}')}\n" in text, key
    first = report.problems[0]
    for key in ("frequency", "severity", "evidence", "emotions", "trend", "score"):
        in_problems = text.split(f"## {t('report.overall')}\n")[0].split(f"## {t('report.table')}\n")[1]
        assert in_problems.count(f"- **{t(f'report.{key}')}:**") == len(report.problems) + len(report.adjacent), key
    found = {s for p in report.problems for s in p.sections}
    assert {"who", "causes", "short_term", "solutions", "shortcomings", "opportunities"} <= found
    assert first.quotes and report.period["first"] and report.period["last"]
    assert text.count("\n## ") >= 8


def test_dates_numbers_and_words_follow_the_language(reports):
    swedish, english = markdown(reports["discover-sv"]), markdown(reports["discover-en"])
    assert "## Sammanfattning" in swedish and "## Summary" in english
    assert "73,3" in swedish and "73.3" in english
    for text in (swedish, english):
        # A key that was never translated would look like this.
        assert not re.search(r"\b(report|evidence|severity|method|limit|check)\.[a-z_]+\b", text)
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
    quotes = {q.link for p in [*report.problems, *report.adjacent] for q in p.quotes}
    assert quotes and quotes <= set(outside)
    assert all(u.startswith("https://www.reddit.com/r/demo_") for u in outside)
    assert inside > 50
    assert len(reader.outline) > 5 and reader.metadata.title == report.title


def test_markdown_references_point_at_something(reports):
    for name in ALL:
        text = markdown(reports[name])
        targets = set(re.findall(r"\]\(#([^)]+)\)", text))
        anchors = set(re.findall(r'<a id="([^"]+)"></a>', text))
        assert targets and targets <= anchors, (name, sorted(targets - anchors)[:5])


def test_every_claim_names_its_source(reports):
    for name in ALL:
        report = reports[name]
        for p in [*report.problems, *report.adjacent]:
            known = {q.id for q in p.quotes}
            for claim in [*p.description, *(c for cs in p.sections.values() for c in cs)]:
                assert claim.evidence and set(claim.evidence) <= known
        ids = {p.id for p in [*report.problems, *report.adjacent]} | {s["id"] for s in [*report.more, *report.weak]}
        for claim in [*report.summary, *(c for cs in report.overall.values() for c in cs)]:
            assert claim.evidence and set(claim.evidence) <= ids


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


def test_no_word_is_cut_in_a_narrow_pdf_column(reports, monkeypatch):
    whole = Writer.wrap
    cut = set()

    def wrap(self, runs, width):
        runs = list(runs)
        lines = whole(self, runs, width)
        words = {word for text, style in runs for word in self._clean(style.font, text).split()}
        cut.update({word.strip() for line in lines for word, _, _ in line} - words - {""})
        return lines

    monkeypatch.setattr(Writer, "wrap", wrap)
    for report in reports.values():
        pdf(report)
    assert cut == set()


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
