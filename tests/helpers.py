"""Things that several test files use."""

from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fpf.db import Db
from fpf.embed import HashEmbedder
from fpf.engine import Engine
from fpf.llm.providers import LLMReply, LLMRequest, ProviderError
from fpf.llm.simulated import SimulatedAdapter, demo_threads
from fpf.models import AnalysisRequest, Report, default_period
from fpf.report.figures import SECTIONS, claims
from fpf.report.words import OVERALL, Words
from fpf.settings import KeyStore, load_settings, save_settings
from fpf.sources import places
from fpf.sources.demo import demo_request
from tests import fake_forums as fake
from tests.fake_forums import Internet, Text


class Model(SimulatedAdapter):
    """The simulated model with a price, and with trouble on demand.

    `trouble` is asked before every call. It may raise a ProviderError, or return an answer to use instead.
    `change` may alter a finished answer.
    """

    def __init__(self, price: float = 0.0):
        super().__init__()
        self.price = price
        self.trouble: Callable[[LLMRequest, int], dict[str, Any] | str | None] = lambda request, number: None
        self.change: Callable[[LLMRequest, dict[str, Any]], dict[str, Any]] = lambda request, answer: answer
        self.asked: list[str] = []
        self.refused = 0
        self._lock = threading.Lock()

    def complete(self, model_id, model, request: LLMRequest) -> LLMReply:
        with self._lock:
            self.asked.append(request.task)
            number = self.asked.count(request.task)
        try:
            answer = self.trouble(request, number)
        except ProviderError:
            self.refused += 1
            raise
        if isinstance(answer, str):
            return LLMReply(answer, "stop", tokens_in=100, tokens_out=10, cost=self.price)
        if answer is None:
            answer = json.loads(super().complete(model_id, model, request).text)
        text = json.dumps(self.change(request, answer), ensure_ascii=False)
        return LLMReply(text, "stop", tokens_in=1000, tokens_out=200, cost=self.price)

    def fail_at(self, task: str, number: int, error: ProviderError) -> None:
        """Every call for this task fails from the given one on, until trouble is taken away again."""

        def trouble(request: LLMRequest, count: int) -> None:
            if request.task == task and count >= number:
                raise error

        self.trouble = trouble

    def calm(self) -> None:
        self.trouble = lambda request, number: None


def start_engine(app: Db, model: Model, **more: Any) -> Engine:
    return Engine(
        app, KeyStore(), adapters=lambda settings, keys: lambda provider: model, embedder=HashEmbedder(),
        sleep=lambda seconds: None, **more,
    )  # fmt: skip


def run(engine: Engine, request: AnalysisRequest) -> tuple[str, str]:
    run_id = engine.create(request)
    engine.start(run_id)
    return run_id, engine.wait(run_id, 60)


def notice(engine: Engine, run_id: str) -> dict[str, Any]:
    return json.loads(engine.app.value("SELECT notice FROM runs WHERE id=?", (run_id,)) or "{}")


def ready_for_files(app: Db) -> None:
    """A key and a yes, so that an analysis of files may start."""
    settings = load_settings(app)
    settings.consents["anthropic"] = time.time()
    save_settings(app, settings)
    KeyStore().set("anthropic", "sk-test")


def on_reddit(text: dict[str, Any]) -> str:
    """The name of the forum of a demo text, as if it were a subreddit."""
    return text["sub"].removesuffix(".example")


def demo_records(times: int = 1) -> list[dict[str, Any]]:
    """The demo texts in the shape of an archive file from Reddit, spread over the last year."""
    end = time.time() - 86400
    out = []
    for number, text in enumerate(demo_threads()):
        at = int(end - (12 - text["m"]) * 30 * 86400 - number * 600)
        record = {
            "id": f"f{number:03d}", "subreddit": on_reddit(text), "author": f"file_{text['by']}", "created_utc": at,
            "score": 2,
        }  # fmt: skip
        if text["is_post"]:
            record |= {"title": text["t"], "selftext": text["b"], "num_comments": 0}
        else:
            post = f"t3_f{text['post']:03d}"
            record |= {"body": text["b"], "link_id": post, "parent_id": post}
        out.append(record)
    return out


def import_demo(app: Db, folder) -> str:
    """Import the demo texts as if they were the user's own file."""
    from fpf.importer import Importer

    path = folder / "nursing.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in demo_records()), encoding="utf-8")
    importer = Importer(app)
    dataset_id = importer.start([(path, path.name)], [])
    importer.wait(dataset_id)
    return dataset_id


def file_request(dataset_id: str, mode: str = "discover", **changes) -> AnalysisRequest:
    demo = demo_request(mode, "en")
    start, end = default_period()
    base = {**demo.model_dump(), "source": "files", "datasets": [dataset_id], "start": start, "end": end}
    return AnalysisRequest.model_validate({**base, **changes})


def content(report: Report) -> dict[str, Any]:
    """The report without the parts that say when and how it was made."""
    return report.model_dump(exclude={"id", "created", "usage", "request", "qa"}) | {
        "qa": [q.model_dump() for q in report.qa]
    }


def said(report: Report, words: Words) -> list[str]:
    """What a reader must find in every format, whatever it looks like. The program's own words are used, so this shows
    that a format leaves nothing out, not that the numbers are right."""
    t = words.t
    out = [report.title, words.in_short(), *words.banners(), *words.know_first(), words.verdict_rule()]
    out += [part for fact in words.facts() for part in fact]
    if v := report.verdict:
        out += [words.crowd(v["people"], v["discussions"]), words.against(v["against"])]
    for p in [*report.problems, *report.adjacent]:
        out += [p.title, p.definition, words.frequency_line(p), *words.frequency_details(p)]
        out += [words.severity_line(p.severity), t(f"evidence.{p.evidence_level}"), words.emotions(p)]
        out += [part for loss in words.losses(p) for part in (loss.name, words.n(loss.people), loss.words)]
        out += [words.unsaid(p), words.trend(p), *words.uncertainties(p), *(q.text for q in p.quotes)]
        out += [cell for row in words.where(p)[1] for cell in row]
        for name in SECTIONS:
            if found := claims(p, name):
                out += [t(f"report.section.{name}"), *(c.text for c in found), *map(words.mark, found)]
    out += [part for row in [*report.more, *report.weak] for part in (row["title"], row["quote"]["text"])]
    for name in OVERALL:
        if found := report.overall.get(name):
            out += [t(f"report.{name}"), *(c.text for c in found)]
    out += [c.text for c in report.summary]
    out += [part for a in report.answers for part in (a["question"], a["text"], t(f"report.answered.{a['answered']}"))]
    out += [part for name, lines in words.method() for part in (t(f"method.heading.{name}"), *lines)]
    out += [part for name, n, _ in words.flow() for part in (name, words.n(n))]
    ranked = [p for p in report.problems if p.kind != "main"] or report.problems
    out += [cell for table in (words.sources(), words.subreddits()) for row in table[1] for cell in row]
    out += [cell for _, row in words.scores(ranked)[1] for cell in row]
    out += [*words.limits(), *(part for _, *check in words.checks() for part in check), *words.usage()]
    out += [cell for row in words.spending()[1] for cell in row]
    return [text for text in out if text]


def squeeze(text: str) -> str:
    """Without spaces and escapes, since a PDF breaks lines and Markdown marks special characters."""
    return re.sub(r"[\s\\*_`>|-]+", "", text)


def as_saved_before(report: Report) -> Report:
    """The report as the first version of the app saved it, without how hard each person is hit."""
    data = report.model_dump(mode="json")
    for p in [*data["problems"], *data["adjacent"]]:
        del p["pods"]
        for part in p["severity_parts"]:
            del part["levels"]
        for quote in p["quotes"]:
            del quote["person"]
    for row in [*data["more"], *data["weak"]]:
        del row["pods"]
    del data["method"]["counts"]["people"]
    return Report.model_validate(data)


def gold(key: str) -> dict[str, int]:
    """What the labels of the demo texts say about one problem, counted without the program's own code."""
    own = [t for t in demo_threads() if t["l"] == "P" and t["p"] == key]
    against = [t for t in demo_threads() if t["l"] == "C" and t["p"] == key]
    return {
        "authors": len({t["by"] for t in own}), "discussions": len({t["post"] for t in own}),
        "mentions": len(own), "opposite": len({t["by"] for t in against}),
        "subreddits": len({t["sub"] for t in own}),
    }  # fmt: skip


def tasks(model: Model) -> Counter[str]:
    return Counter(model.asked)


# The demo texts on pretend forums ---------------------------------------------------------------------------

# One community that the app chooses from itself, and one forum that it does not know of.
HN, LEMMY, FORUM = places.HACKER_NEWS, "jobs@lemmy.world", "forum.vardfolk.org"
WHERE = {"nursing.example": LEMMY, "sjukvard.example": FORUM, "newgrads.example": HN}
# Words that the pretend Hacker News finds the demo texts by.
QUERIES = [
    "supply room drawers",
    "orientation modules",
    "nurse report order",
    "hours late notes",
    "ICU spot nursing eighteen",
]


def demo_internet() -> Internet:
    """The demo texts as if they were written on three sites, and two forums that nobody has written about this in."""
    start, end = default_period()
    first, days = datetime(start.year, start.month, start.day, tzinfo=UTC), (end - start).days
    threads: dict[int, Text] = {}
    found: dict[str, list[Text]] = {place: [] for place in WHERE.values()}
    for number, text in enumerate(demo_threads()):
        at = first + timedelta(days=(text["m"] - 1) * days / 12 + 2 + (text["post"] * 7) % 24)
        age = (datetime.now(UTC) - at).total_seconds() / fake.DAY - number / 1000
        item = Text(100 + number, text["b"], f"writer_{text['by']}", age, text.get("t", ""))
        if text["is_post"]:
            threads[number] = item
            found[WHERE[text["sub"]]].append(item)
        else:
            threads[text["post"]].answers.append(item)
    for story in found[HN]:
        # Discussions with fewer than three answers are not worth a call.
        story.answers += [Text(1000 * n + story.number, "Good luck.", f"kind_{n}", story.days) for n in (1, 2, 3)]
    other = {"gardening@lemmy.world": [Text(1, "My tomatoes are ripe.", title="Tomatoes")]}
    return Internet(
        fake.Lemmy({LEMMY: found[LEMMY], **other}), fake.HackerNews(found[HN]),
        fake.Discourse(FORUM, found[FORUM]), fake.GitHub({}),
        fake.Discourse("forum.manager.io", [Text(1, "How do I print?", title="Printing")]),
    )  # fmt: skip


def forum_request(**changes: Any) -> AnalysisRequest:
    """The demo's question, asked to the forums on the web."""
    return AnalysisRequest.model_validate(
        {**demo_request("discover", "en").model_dump(), "source": "forums", **changes}
    )


def choosing(*names: str) -> Model:
    """A model that plans to read these forums."""
    model = Model()

    def change(request, answer):
        if request.task == "plan":
            answer["search_queries"] = QUERIES
            answer["subreddits"] = [{"name": n, "size": "broad", "why": "People tell about their work."} for n in names]
        return answer

    model.change = change
    return model
