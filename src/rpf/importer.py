"""Imports files in the background, one at a time, and keeps the user informed about progress."""

from __future__ import annotations

import errno
import logging
import shutil
import threading
import time
from pathlib import Path

from rpf import paths
from rpf.db import Db, delete_db_file
from rpf.sources.datasets import create_dataset, dataset_path, delete_dataset, import_files, update_dataset
from rpf.sources.files import UnreadableFile

log = logging.getLogger("rpf")


def incoming() -> Path:
    """Files that the browser has sent and that are not imported yet."""
    return paths.private_dir(paths.home() / "incoming")


class Importer:
    def __init__(self, app: Db):
        self.app = app
        self._turn = threading.Lock()
        self._stops: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}
        # Leftovers from a session that was closed during an import.
        for row in app.query("SELECT id FROM datasets WHERE status='importing'"):
            update_dataset(app, row["id"], "failed", {}, "interrupted")
            delete_db_file(dataset_path(row["id"]))
        shutil.rmtree(incoming(), ignore_errors=True)

    def start(self, files: list[tuple[Path, str]], subs: list[str] | None = None, own: bool = False) -> str:
        """Import (path, name) pairs as one data set. `own` files are the app's copies and are removed afterwards."""
        name = files[0][1] if len(files) == 1 else f"{files[0][1]} + {len(files) - 1}"
        dataset_id = create_dataset(self.app, name[:200], "files")
        self._stops[dataset_id] = threading.Event()
        thread = threading.Thread(target=self._run, args=(dataset_id, files, subs or [], own), daemon=True)
        self._threads[dataset_id] = thread
        thread.start()
        return dataset_id

    def _run(self, dataset_id: str, files: list[tuple[Path, str]], subs: list[str], own: bool) -> None:
        stop, shown = self._stops[dataset_id], 0.0

        def progress(share: float) -> None:
            nonlocal shown
            if time.monotonic() - shown > 0.5:
                shown = time.monotonic()
                update_dataset(self.app, dataset_id, "importing", {"share": round(share, 3)})

        try:
            with self._turn:
                stats = import_files(self.app, dataset_id, files, subs, progress=progress, stop=stop.is_set)
            if stats.posts + stats.comments:
                update_dataset(self.app, dataset_id, "ready", stats.as_dict())
            else:
                self._fail(dataset_id, "no_texts", stats.as_dict())
        except UnreadableFile as exc:
            self._fail(dataset_id, str(exc))
        except OSError as exc:
            log.warning("Import failed: %s", exc)
            self._fail(dataset_id, "disk_full" if exc.errno == errno.ENOSPC else "file_not_opened")
        except Exception:
            log.exception("Import failed")
            self._fail(dataset_id, "internal")
        finally:
            if own:
                for path, _ in files:
                    path.unlink(missing_ok=True)

    def _fail(self, dataset_id: str, code: str, stats: dict | None = None) -> None:
        update_dataset(self.app, dataset_id, "failed", stats or {}, code)
        delete_db_file(dataset_path(dataset_id))

    def wait(self, dataset_id: str, timeout: float = 600) -> None:
        if thread := self._threads.get(dataset_id):
            thread.join(timeout)

    def delete(self, dataset_id: str) -> None:
        if stop := self._stops.get(dataset_id):
            stop.set()
            self.wait(dataset_id, 30)
        delete_dataset(self.app, dataset_id)
