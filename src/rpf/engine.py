"""Runs analyses in the background, one at a time, step by step. Every finished step is kept on disk."""

from __future__ import annotations

import json
import logging
import shutil
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from typing import Any

from rpf.db import Db
from rpf.embed import Embedder, HashEmbedder
from rpf.llm.gateway import Cancelled, Gateway, Paused
from rpf.llm.providers import Adapter, AnthropicAdapter, OpenAIAdapter
from rpf.llm.registry import Role
from rpf.llm.simulated import SimulatedAdapter, demo_ref
from rpf.models import AnalysisRequest, Report
from rpf.paths import write_private
from rpf.pipeline.clean import collect, filter_texts
from rpf.pipeline.deepdive import deepdive
from rpf.pipeline.detect import detect
from rpf.pipeline.group import group, group_locally
from rpf.pipeline.job import STEPS, Job, run_dir
from rpf.pipeline.plan import choose_subreddits, make_plan
from rpf.pipeline.rank import rank
from rpf.report.build import build
from rpf.settings import REDDIT_ID, REDDIT_SECRET, KeyStore, Settings, load_settings
from rpf.sources import forums, places
from rpf.sources.datasets import delete_dataset
from rpf.sources.demo import add_demo_data
from rpf.sources.web import Web

log = logging.getLogger("rpf")

WORK: dict[str, Callable[[Job], None]] = {
    "plan": make_plan, "subreddits": choose_subreddits, "collect": collect, "clean": filter_texts, "detect": detect,
    "group": group, "rank": rank, "deepdive": deepdive,
}  # fmt: skip
ACTIVE = ("queued", "running")


def adapter_factory(settings: Settings, keys: KeyStore) -> Callable[[str], Adapter]:
    def make(provider_id: str) -> Adapter:
        if provider_id == "demo":
            return SimulatedAdapter()
        provider = settings.registry().providers[provider_id]
        key = keys.get(provider_id)
        if provider.kind == "anthropic":
            if not key and not settings.use_ant_login:
                raise Paused("no_key", provider=provider.name)
            return AnthropicAdapter(key)
        if not key:
            raise Paused("no_key", provider=provider.name)
        return OpenAIAdapter(provider, key)

    return make


def missing_for(app: Db, request: AnalysisRequest, keys: KeyStore) -> list[str]:
    """What the user must arrange before this analysis can start. Empty when everything is in place."""
    if request.source == "demo":
        return []
    settings = load_settings(app)
    out = []
    ref = settings.model_ref("bulk")
    login = ref.provider.kind == "anthropic" and settings.use_ant_login
    if not keys.get(ref.provider_id) and not login:
        out.append("no_key")
    if ref.provider_id not in settings.consents:
        out.append("no_consent")
    if request.source == "files":
        ready = {r[0] for r in app.query("SELECT id FROM datasets WHERE status='ready'")}
        if not request.datasets or not set(request.datasets) <= ready:
            out.append("no_data")
        return out
    if forums.out_of_reach(request, settings, keys):
        out.append("source_off")
        return out
    names = forums.wanted(request, settings, keys)
    if not names and request.sources == ["reddit"] and "reddit" not in settings.sources_off:
        if not (keys.get(REDDIT_ID) and keys.get(REDDIT_SECRET)):
            out.append("no_reddit_key")
        if not settings.reddit_rights_confirmed:
            out.append("reddit_rights")
    elif not names:
        out.append("no_sources")
    elif request.language == "sv" and "reddit" not in names and not request.include_subs:
        out.append("forums_in_english")
    return out


class Engine:
    def __init__(
        self,
        app: Db,
        keys: KeyStore | None = None,
        adapters: Callable[[Settings, KeyStore], Callable[[str], Adapter]] = adapter_factory,
        embedder: Embedder | None = None,
        reddit: Callable[[str, str, threading.Event], Any] | None = None,
        web: Callable[[threading.Event], Web] = Web,
        sleep: Callable[[float], None] | None = None,
    ):
        self.app = app
        self.keys = keys or KeyStore()
        self._adapters, self._embedder, self._sleep = adapters, embedder, sleep
        self._reddit, self._web = reddit, web
        self._queue: deque[str] = deque()
        self._lock = threading.Condition()
        self._current: tuple[str, threading.Event] | None = None
        self._thread: threading.Thread | None = None
        self._closing = False
        # A run that was active when the app stopped can be resumed, but does not start by itself.
        app.execute("UPDATE runs SET status='interrupted' WHERE status IN ('running','queued')")
        self.purge()

    # Control -----------------------------------------------------------------------------------------------

    def create(self, request: AnalysisRequest) -> str:
        run_id = uuid.uuid4().hex[:12]
        demo = request.source == "demo"
        if demo:
            request = request.model_copy(update={"datasets": [add_demo_data(self.app)]})
        now = time.time()
        self.app.execute(
            "INSERT INTO runs(id,created,updated,mode,title,status,request,demo) VALUES(?,?,?,?,?,'new',?,?)",
            (run_id, now, now, request.mode, request.subject()[:200], request.model_dump_json(), int(demo)),
        )
        return run_id

    def start(self, run_id: str) -> None:
        """Queue a new or stopped analysis. Finished steps are not done again."""
        with self._lock:
            row = self.app.one("SELECT status FROM runs WHERE id=?", (run_id,))
            if row is None or row["status"] in (*ACTIVE, "done"):
                return
            self._set(run_id, "queued", None)
            self._queue.append(run_id)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, name="analysis", daemon=True)
                self._thread.start()
            self._lock.notify_all()

    def cancel(self, run_id: str) -> None:
        with self._lock:
            if run_id in self._queue:
                self._queue.remove(run_id)
                self._set(run_id, "cancelled", None)
            elif self._current and self._current[0] == run_id:
                self._current[1].set()

    def delete(self, run_id: str, wait: float = 60.0) -> bool:
        """Remove an analysis with its report, texts and stored model answers."""
        self.cancel(run_id)
        with self._lock:
            if not self._lock.wait_for(lambda: not self._current or self._current[0] != run_id, timeout=wait):
                return False
        request = self.request(run_id)
        own = [d for d in ([] if request is None else request.datasets) if request and request.source == "demo"]
        folder = run_dir(run_id)
        if (folder / "run.db").exists():
            with Db(folder / "run.db") as run:
                if api := run.get("api_dataset"):
                    own.append(api)
        for dataset_id in own:
            delete_dataset(self.app, dataset_id)
        shutil.rmtree(folder, ignore_errors=True)
        self.app.execute("DELETE FROM llm_cache WHERE run_id=?", (run_id,))
        self.app.execute("DELETE FROM runs WHERE id=?", (run_id,))
        return True

    def close(self) -> None:
        """Stop after the calls that are under way. Their answers are kept."""
        with self._lock:
            self._closing = True
            self._queue.clear()
            if self._current:
                self._current[1].set()
            self._lock.notify_all()
        if self._thread:
            self._thread.join(timeout=30)

    def wait(self, run_id: str, timeout: float = 600) -> str:
        """Block until an analysis has stopped, and return its status. For the command line and the tests."""
        with self._lock:
            self._lock.wait_for(lambda: self.status(run_id) not in ACTIVE, timeout=timeout)
        return self.status(run_id)

    def set_budget(self, run_id: str, budget_usd: float) -> None:
        """Change the limit of an analysis that is not running."""
        request = self.request(run_id)
        if request is None or self.status(run_id) in ACTIVE:
            return
        changed = AnalysisRequest.model_validate({**request.model_dump(), "budget_usd": budget_usd})
        self.app.execute("UPDATE runs SET request=? WHERE id=?", (changed.model_dump_json(), run_id))

    # Reading -----------------------------------------------------------------------------------------------

    def status(self, run_id: str) -> str:
        return self.app.value("SELECT status FROM runs WHERE id=?", (run_id,), "")

    def request(self, run_id: str) -> AnalysisRequest | None:
        raw = self.app.value("SELECT request FROM runs WHERE id=?", (run_id,))
        return AnalysisRequest.model_validate_json(raw) if raw else None

    @staticmethod
    def report(run_id: str) -> Report | None:
        path = run_dir(run_id) / "report.json"
        return Report.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else None

    def purge(self) -> None:
        """Texts that were fetched from open sources are only borrowed. Delete them when their days are up."""
        limit = time.time() - 86400 * load_settings(self.app).api_cache_days
        busy = {r[0] for r in self.app.query("SELECT id FROM runs WHERE status IN ('running','queued')")}
        for row in self.app.query("SELECT id, name FROM datasets WHERE kind='api' AND created<?", (limit,)):
            if row["name"] in busy:
                continue
            try:
                delete_dataset(self.app, row["id"])
            except OSError:
                # Windows refuses while the file is open. It stays on the list and is tried again next time.
                log.exception("Could not delete fetched data %s", row["id"])

    # Work --------------------------------------------------------------------------------------------------

    def _set(self, run_id: str, status: str, notice: dict[str, Any] | None) -> None:
        self.app.execute(
            "UPDATE runs SET status=?, notice=?, updated=? WHERE id=?",
            (status, json.dumps(notice, ensure_ascii=False) if notice else None, time.time(), run_id),
        )

    def _loop(self) -> None:
        while True:
            with self._lock:
                self._lock.wait_for(lambda: self._queue or self._closing)
                if self._closing:
                    return
                run_id = self._queue.popleft()
                cancel = threading.Event()
                self._current = (run_id, cancel)
                self._set(run_id, "running", None)
            try:
                status, notice = self._execute(run_id, cancel)
            except Exception as exc:
                log.exception("Analysis %s could not run", run_id)
                status, notice = "failed", {"code": "internal", "error": f"{type(exc).__name__}: {exc}"[:300]}
            with self._lock:
                self._set(run_id, status, notice)
                self._current = None
                if status == "done":
                    # Before anyone is told: when an analysis is reported as done, borrowed texts are gone.
                    self.purge()
                self._lock.notify_all()

    def _execute(self, run_id: str, cancel: threading.Event) -> tuple[str, dict[str, Any] | None]:
        request = self.request(run_id)
        settings = load_settings(self.app)
        demo = request.source == "demo"
        roles: tuple[Role, ...] = ("bulk", "strong")
        models = {role: demo_ref() if demo else settings.model_ref(role) for role in roles}
        gateway = Gateway(
            self.app, run_id, models, self._adapters(settings, self.keys), request.budget_usd, cancel, self._sleep
        )
        sources = None
        if request.source == "forums":
            try:
                sources = self._open(request, settings, cancel)
            except Paused as stop:
                gateway.close()
                return "paused", {"code": stop.reason, "step": "", **stop.details}
        # The demo has so few words that it needs no language model on disk. That keeps it instant and offline.
        job = Job(
            self.app, run_id, request, settings, gateway, cancel, HashEmbedder() if demo else self._embedder, sources
        )
        try:
            for name in request.sources if sources else []:
                if request.may_choose(name) and name not in sources:
                    reason = "source_off" if name in settings.sources_off else "key"
                    forums.failed(job, places.SITES.get(name, name), reason)
            return self._steps(job)
        finally:
            job.close()
            gateway.close()
            if sources:
                sources.close()

    def _open(self, request: AnalysisRequest, settings: Settings, cancel: threading.Event) -> forums.Sources:
        """Everything that this analysis may read from. It can have been switched off since the analysis was made."""
        names = forums.wanted(request, settings, self.keys)
        if not names:
            raise Paused("no_reddit_key" if request.sources == ["reddit"] else "no_sources")
        return forums.open_sources(
            self.app, names, self.keys, self._web(cancel), lambda: self._connect(cancel)
        )  # fmt: skip

    def _connect(self, cancel: threading.Event) -> Any:
        client_id, secret = self.keys.get(REDDIT_ID), self.keys.get(REDDIT_SECRET)
        if not client_id or not secret:
            raise Paused("no_reddit_key")
        if self._reddit:
            return self._reddit(client_id, secret, cancel)
        from rpf.sources.reddit_api import RedditReader

        return RedditReader(client_id, secret, cancel)

    def _steps(self, job: Job) -> tuple[str, dict[str, Any] | None]:
        run = job.run
        self._refetch_if_purged(job)
        for name in STEPS:
            job.step = name
            if run.value("SELECT status FROM steps WHERE name=?", (name,)) == "done":
                continue
            run.execute(
                "INSERT INTO steps(name,status,started) VALUES(?,'running',?) "
                "ON CONFLICT(name) DO UPDATE SET status='running', started=excluded.started",
                (name, time.time()),
            )
            job.progress(0, force=True)
            started = time.monotonic()
            try:
                job.stop_if_cancelled()
                if name == "report":
                    self._write(job, build(job))
                else:
                    WORK[name](job)
            except Cancelled:
                self._time(job, name, "stopped", started)
                self._partial(job, name)
                return ("interrupted" if self._closing else "cancelled"), None
            except Paused as stop:
                self._time(job, name, "stopped", started)
                self._partial(job, name)
                return "paused", {"code": stop.reason, "step": name, **stop.details}
            except Exception as exc:
                log.exception("Step %s failed", name)
                self._time(job, name, "failed", started)
                self._partial(job, name)
                return "failed", {"code": "internal", "step": name, "error": f"{type(exc).__name__}: {exc}"[:300]}
            self._time(job, name, "done", started)
        job.step = ""
        job.progress(1, force=True)
        self._tidy(job)
        return "done", None

    @staticmethod
    def _time(job: Job, name: str, status: str, started: float) -> None:
        """Seconds add up over several attempts. Memory is the highest value of the whole process so far."""
        stats = json.loads(job.run.value("SELECT stats FROM steps WHERE name=?", (name,), "{}"))
        stats["seconds"] = round(stats.get("seconds", 0) + time.monotonic() - started, 2)
        stats["memory_mb"] = peak_memory_mb()
        job.run.execute(
            "UPDATE steps SET status=?, finished=?, stats=? WHERE name=?",
            (status, time.time(), json.dumps(stats), name),
        )

    @staticmethod
    def _write(job: Job, report: Report) -> None:
        write_private(run_dir(job.run_id) / "report.json", report.model_dump_json(indent=1))

    def _partial(self, job: Job, step: str) -> None:
        """Show what there is so far, clearly marked. Never stands in the way of resuming."""
        done = {r[0] for r in job.run.query("SELECT name FROM steps WHERE status='done'")}
        if "clean" not in done:
            return
        try:
            if "group" not in done:
                group_locally(job)
                job.notice("partial", step=step)
            if "rank" not in done:
                if not job.run.value("SELECT COUNT(*) FROM problems", default=0):
                    return
                rank(job)
            self._write(job, build(job, complete=False))
        except Exception:
            log.exception("No partial report for %s", job.run_id)
        finally:
            job.drop_notice("partial")

    @staticmethod
    def _refetch_if_purged(job: Job) -> None:
        """Fetched data may have been deleted while an analysis was paused. Then it has to be fetched again."""
        own = job.run.get("api_dataset")
        if own and not job.app.one("SELECT 1 FROM datasets WHERE id=?", (own,)):
            job.run.execute(
                "DELETE FROM kv WHERE key LIKE 'api!_%' ESCAPE '!' "
                "OR key IN ('scored','reading','mention_tally','grouping','overall')"
            )
            for table in ("mentions", "problems", "docs"):
                job.run.execute(f"DELETE FROM {table}")
            job.run.execute("DELETE FROM steps WHERE name NOT IN ('plan','subreddits')")

    @staticmethod
    def _tidy(job: Job) -> None:
        """Keep what the report rests on and drop the rest of the copied texts."""
        job.run.execute("DELETE FROM docs WHERE picked=0")
        if not job.settings.keep_texts:
            job.run.execute(
                "UPDATE docs SET title=NULL, body=NULL, context=NULL "
                "WHERE n NOT IN (SELECT n FROM mentions WHERE dropped IS NULL)"
            )
        job.run.execute("VACUUM")


def peak_memory_mb() -> int:
    """The most memory this process has used so far. 0 where the system does not tell (Windows)."""
    try:
        import resource
    except ImportError:
        return 0
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(used / (1024 * 1024 if sys.platform == "darwin" else 1024))
