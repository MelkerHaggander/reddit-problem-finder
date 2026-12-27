"""SQLite storage. One app database, one file per imported data set and one per analysis.

Separate files keep analyses resumable and make deletion real: removing a data set or an
analysis removes its file.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from rpf.paths import private_dir

KV = "CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);"

APP_SCHEMA = (
    KV
    + """
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, created REAL NOT NULL, updated REAL NOT NULL, mode TEXT NOT NULL,
  title TEXT NOT NULL, status TEXT NOT NULL, request TEXT NOT NULL, demo INTEGER NOT NULL DEFAULT 0,
  progress TEXT NOT NULL DEFAULT '{}', notice TEXT);
CREATE TABLE IF NOT EXISTS datasets(
  id TEXT PRIMARY KEY, created REAL NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
  status TEXT NOT NULL, stats TEXT NOT NULL DEFAULT '{}', notice TEXT);
CREATE TABLE IF NOT EXISTS llm_cache(
  key TEXT PRIMARY KEY, run_id TEXT NOT NULL, created REAL NOT NULL, text TEXT NOT NULL, usage TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS llm_cache_run ON llm_cache(run_id);
CREATE TABLE IF NOT EXISTS llm_usage(
  id INTEGER PRIMARY KEY, at REAL NOT NULL, run_id TEXT NOT NULL, step TEXT NOT NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL, input INTEGER NOT NULL, output INTEGER NOT NULL,
  cached_input INTEGER NOT NULL DEFAULT 0, reasoning INTEGER NOT NULL DEFAULT 0,
  cost REAL NOT NULL, items INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
  from_cache INTEGER NOT NULL DEFAULT 0, estimated INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS llm_usage_run ON llm_usage(run_id);
CREATE INDEX IF NOT EXISTS llm_usage_at ON llm_usage(provider, model, at);
"""
)

DATASET_SCHEMA = (
    KV
    + """
CREATE TABLE IF NOT EXISTS docs(
  id TEXT PRIMARY KEY, kind INTEGER NOT NULL, sub TEXT NOT NULL COLLATE NOCASE, author TEXT NOT NULL,
  created INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, score INTEGER, comments INTEGER,
  post_id TEXT NOT NULL, parent_id TEXT NOT NULL, flags INTEGER NOT NULL DEFAULT 0, xpost TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS docs_sub ON docs(sub, created);
-- Discussions of which only the title is known. They are not part of the material.
CREATE TABLE IF NOT EXISTS heads(
  id TEXT PRIMARY KEY, sub TEXT NOT NULL COLLATE NOCASE, title TEXT NOT NULL, created INTEGER NOT NULL,
  comments INTEGER);
"""
)

RUN_SCHEMA = (
    KV
    + """
CREATE TABLE IF NOT EXISTS steps(
  name TEXT PRIMARY KEY, status TEXT NOT NULL, started REAL, finished REAL, stats TEXT NOT NULL DEFAULT '{}');
-- One row per text in the material. The text itself is copied here only when a model is to read it (picked > 0).
CREATE TABLE IF NOT EXISTS docs(
  n INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, dataset TEXT NOT NULL, kind INTEGER NOT NULL, sub TEXT NOT NULL,
  author TEXT NOT NULL, created INTEGER NOT NULL, post_id TEXT NOT NULL, parent_id TEXT NOT NULL,
  thread TEXT NOT NULL, hash INTEGER, topic REAL NOT NULL DEFAULT 0, prior REAL NOT NULL DEFAULT 0, score REAL,
  picked INTEGER NOT NULL DEFAULT 0, probe INTEGER NOT NULL DEFAULT 0, label TEXT, title TEXT, body TEXT,
  context TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS docs_hash ON docs(hash) WHERE hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS docs_prior ON docs(prior);
CREATE INDEX IF NOT EXISTS docs_score ON docs(score) WHERE score IS NOT NULL;
CREATE INDEX IF NOT EXISTS docs_picked ON docs(picked) WHERE picked > 0;
CREATE TABLE IF NOT EXISTS mentions(
  id INTEGER PRIMARY KEY, n INTEGER NOT NULL, kind TEXT NOT NULL, fit TEXT NOT NULL, holder TEXT NOT NULL,
  explicit INTEGER NOT NULL, statement TEXT NOT NULL, quote TEXT NOT NULL, data TEXT NOT NULL,
  problem INTEGER, dropped TEXT);
CREATE INDEX IF NOT EXISTS mentions_n ON mentions(n);
CREATE INDEX IF NOT EXISTS mentions_problem ON mentions(problem);
CREATE TABLE IF NOT EXISTS problems(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, definition TEXT NOT NULL,
  measures TEXT NOT NULL DEFAULT '{}', rank INTEGER, deep TEXT, checked TEXT);
"""
)


class Db:
    """One SQLite file, one connection, one lock. Safe to share between threads."""

    def __init__(self, path: Path, schema: str = ""):
        self.path = path
        private_dir(path.parent)
        self._lock = threading.RLock()
        self._con = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.execute("PRAGMA secure_delete=ON")
        if schema:
            self._con.executescript(schema)

    def __enter__(self) -> Db:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._con.close()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._con.execute(sql, tuple(params)).fetchall()

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._con.execute(sql, tuple(params)).fetchone()

    def value(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        row = self.one(sql, params)
        return default if row is None or row[0] is None else row[0]

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._lock:
            return self._con.execute(sql, tuple(params)).rowcount

    def many(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self.tx():
            self._con.executemany(sql, rows)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """All or nothing. Nested use joins the outer transaction."""
        with self._lock:
            if self._con.in_transaction:
                yield self._con
                return
            self._con.execute("BEGIN IMMEDIATE")
            try:
                yield self._con
            except BaseException:
                self._con.execute("ROLLBACK")
                raise
            self._con.execute("COMMIT")

    def pages(self, sql: str, params: tuple[Any, ...], key: str, size: int = 5000) -> Iterator[list[sqlite3.Row]]:
        """Read a large result in pages. `sql` must contain `{key} > ?` as its last parameter and order by it."""
        last: Any = -1
        while True:
            rows = self.query(f"{sql} LIMIT {int(size)}", (*params, last))
            if not rows:
                return
            yield rows
            last = rows[-1][key]

    def get(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return default if row is None else json.loads(row[0])

    def set(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )


def delete_db_file(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)
