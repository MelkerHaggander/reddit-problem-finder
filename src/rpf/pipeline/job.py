"""What every step of an analysis shares: databases, models, progress, notices and the stop signal."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, TypeVar

from rpf import paths
from rpf.db import RUN_SCHEMA, Db
from rpf.embed import Embedder, HashEmbedder, Kind, ModelUnavailable, get_embedder
from rpf.llm.gateway import Cancelled, Gateway
from rpf.llm.registry import Role
from rpf.models import AnalysisRequest, Plan
from rpf.settings import Settings
from rpf.sources import places
from rpf.sources.datasets import open_dataset
from rpf.text.signals import ProblemModel

log = logging.getLogger("rpf")
A = TypeVar("A")
B = TypeVar("B")

# The nine steps the user sees, in order.
STEPS = ("plan", "subreddits", "collect", "clean", "detect", "group", "rank", "deepdive", "report")


def run_dir(run_id: str) -> Path:
    return paths.home() / "runs" / run_id


class Job:
    def __init__(
        self,
        app: Db,
        run_id: str,
        request: AnalysisRequest,
        settings: Settings,
        gateway: Gateway,
        cancel: threading.Event | None = None,
        embedder: Embedder | None = None,
        sources: Any = None,
    ):
        self.app, self.run_id, self.request, self.settings = app, run_id, request, settings
        self.gateway = gateway
        self.cancel = cancel or gateway.cancel
        # The open sources that this analysis may read. None when it reads files.
        self.sources = sources
        # Held while something in the run's state is read, changed and written back.
        self.lock = threading.RLock()
        self.run = Db(run_dir(run_id) / "run.db", RUN_SCHEMA)
        self.step = ""
        self._embedder = embedder
        self._problems: ProblemModel | None = None
        self._datasets: dict[str, Db] = {}
        self._shown = 0.0

    def close(self) -> None:
        for db in self._datasets.values():
            db.close()
        self.run.close()

    # State -------------------------------------------------------------------------------------------------

    @property
    def plan(self) -> Plan:
        return Plan.model_validate(self.run.get("plan"))

    def dataset_ids(self) -> list[str]:
        """The user's chosen data sets plus the one that this analysis fetched itself."""
        own = self.run.get("api_dataset")
        return [*self.request.datasets, *([own] if own else [])]

    def dataset(self, dataset_id: str) -> Db:
        with self.lock:
            if dataset_id not in self._datasets:
                self._datasets[dataset_id] = open_dataset(dataset_id)
            return self._datasets[dataset_id]

    def sites(self) -> dict[str, list[str]]:
        """The sites that this analysis reads, each with its chosen forums. Files count as one site."""
        out: dict[str, list[str]] = {}
        for forum in self.run.get("subreddits", []):
            if forum["chosen"]:
                site = places.site_of(forum["name"]) if self.request.source == "forums" else ""
                out.setdefault(site, []).append(forum["name"])
        return out

    def notice(self, code: str, **values: Any) -> None:
        """Something the reader of the report must know. Each code is stored once, with its latest values."""
        with self.lock:
            notices = [n for n in self.run.get("notices", []) if n["code"] != code]
            self.run.set("notices", [*notices, {"code": code, **values}])

    def drop_notice(self, code: str) -> None:
        with self.lock:
            self.run.set("notices", [n for n in self.run.get("notices", []) if n["code"] != code])

    def count(self, **values: Any) -> None:
        """Numbers for the progress page and the method section."""
        with self.lock:
            self.run.set("counts", {**self.run.get("counts", {}), **values})

    def progress(self, share: float | None = None, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._shown < 0.4:
            return
        self._shown = now
        done = {row["name"] for row in self.run.query("SELECT name FROM steps WHERE status='done'")}
        state = {
            "step": self.step,
            "share": None if share is None else round(min(max(share, 0.0), 1.0), 3),
            "done": [s for s in STEPS if s in done],
            "counts": self.run.get("counts", {}),
        }
        self.app.execute(
            "UPDATE runs SET progress=?, updated=? WHERE id=?", (json.dumps(state), time.time(), self.run_id)
        )

    def request_limit(self, role: Role) -> int:
        """Tokens that input and answer together may use in one call to this role's model."""
        ref = self.gateway.models[role]
        return min(ref.model.context // 2, 60000, ref.most_tokens)

    def stop_if_cancelled(self) -> None:
        if self.cancel.is_set():
            raise Cancelled

    # Models ------------------------------------------------------------------------------------------------

    @property
    def english(self) -> bool:
        """Is everything in English? What the app finds on the web itself is, except on Reddit."""
        if self.request.language != "all" or not self.sources:
            return self.request.language == "en"
        return "reddit" not in self.sources and not self.request.include_subs

    def embedder(self, kind: Kind | None = None) -> Embedder:
        """The sentence model for this analysis. Falls back to word overlap when nothing can be downloaded."""
        if self._embedder is not None:
            return self._embedder
        kind = kind or ("sentence" if self.english else "sentence-multi")
        try:
            return get_embedder(kind)
        except ModelUnavailable as exc:
            log.warning("Sentence model not available: %s", exc)
            self.notice("no_sentence_model")
            self._embedder = HashEmbedder()
            return self._embedder

    def problem_model(self) -> ProblemModel:
        """The free model that tells problems from other texts. Made once, since it reads its examples first."""
        if self._problems is None:
            self._problems = ProblemModel(self.embedder())
        return self._problems

    def in_parallel(self, work: Callable[[A], B], items: Iterable[A]) -> Iterator[tuple[A, B]]:
        """Run calls side by side and yield results as they finish.

        When one call stops the analysis (paused, cancelled), the calls that are already on their way are
        still collected, since they are paid for.
        """
        pending: dict[Future[B], A] = {}
        source = iter(items)
        failure: BaseException | None = None
        with ThreadPoolExecutor(max_workers=self.settings.parallel_calls) as pool:
            while True:
                while failure is None and len(pending) < self.settings.parallel_calls:
                    try:
                        item = next(source)
                    except StopIteration:
                        break
                    pending[pool.submit(work, item)] = item
                if not pending:
                    break
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    item = pending.pop(future)
                    try:
                        result = future.result()
                    except BaseException as exc:
                        failure = failure or exc
                    else:
                        yield item, result
        if failure is not None:
            raise failure
