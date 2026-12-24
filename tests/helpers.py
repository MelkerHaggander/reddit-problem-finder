"""Things that several test files use."""

from __future__ import annotations

import json
import threading
import time
from collections import Counter
from collections.abc import Callable
from typing import Any

from rpf.db import Db
from rpf.embed import HashEmbedder
from rpf.engine import Engine
from rpf.llm.providers import LLMReply, LLMRequest, ProviderError
from rpf.llm.simulated import SimulatedAdapter, demo_threads
from rpf.models import AnalysisRequest, Report, default_period
from rpf.settings import KeyStore, load_settings, save_settings
from rpf.sources.demo import demo_request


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


def start_engine(app: Db, model: Model) -> Engine:
    return Engine(
        app, KeyStore(), adapters=lambda settings, keys: lambda provider: model, embedder=HashEmbedder(),
        sleep=lambda seconds: None,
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


def demo_records(times: int = 1) -> list[dict[str, Any]]:
    """The demo texts in the shape of an archive file, spread over the last year."""
    end = time.time() - 86400
    out = []
    for number, text in enumerate(demo_threads()):
        at = int(end - (12 - text["m"]) * 30 * 86400 - number * 600)
        record = {
            "id": f"f{number:03d}", "subreddit": text["sub"], "author": f"file_{text['by']}", "created_utc": at,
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
    from rpf.importer import Importer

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
