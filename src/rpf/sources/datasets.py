"""Data sets on disk: importing files and reading them back for an analysis."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rpf import paths
from rpf.db import DATASET_SCHEMA, Db, delete_db_file
from rpf.settings import local_secret
from rpf.sources.files import normalise, read_records
from rpf.text import clean

POST, COMMENT = 0, 1
BATCH = 5000


def dataset_path(dataset_id: str) -> Path:
    return paths.home() / "datasets" / f"{dataset_id}.db"


def open_dataset(dataset_id: str) -> Db:
    return Db(dataset_path(dataset_id), DATASET_SCHEMA)


@dataclass
class ImportStats:
    read: int = 0
    unreadable: int = 0
    posts: int = 0
    comments: int = 0
    removed: int = 0
    bots: int = 0
    empty: int = 0
    skipped: int = 0
    duplicates: int = 0
    first: int = 0
    last: int = 0
    subs: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in self.__dict__.items() if k != "subs"}
        out["subs"] = dict(self.subs.most_common(500))
        out["sub_count"] = len(self.subs)
        return out


class DatasetWriter:
    """Turns raw records into stored rows: no names, no removed texts, no bots."""

    def __init__(self, db: Db, subs: Iterable[str] = (), after: int = 0, before: int = 0):
        self.db = db
        self.salt = local_secret("author_salt")
        self.only = {s.lower() for s in subs}
        self.after, self.before = after, before
        self.stats = ImportStats()
        self._rows: list[tuple[Any, ...]] = []
        self._heads: list[tuple[Any, ...]] = []

    def add(self, record: dict[str, Any]) -> None:
        stats = self.stats
        if not record["sub"] or (self.only and record["sub"].lower() not in self.only):
            stats.skipped += 1
            return
        created = record["created"]
        if record["body"] is None:
            if (title := clean.scrub(record["title"]).strip()) and not clean.is_removed(title):
                self._heads.append((record["id"], record["sub"], title, created, record["comments"]))
            return
        if (self.after and created < self.after) or (self.before and created > self.before):
            stats.skipped += 1
            return
        title, body = record["title"], record["body"]
        author = record["author"]
        if record["gone"] or clean.is_removed(body) or clean.is_removed(title):
            stats.removed += 1
            return
        if clean.is_bot(author, body):
            stats.bots += 1
            return
        title, body = clean.scrub(title).strip(), clean.scrub(body).strip()
        if not title and not body:
            stats.empty += 1
            return
        if "/" in record["id"] or record["id"].startswith("x_"):
            # The address of a text outside Reddit, or the mark that it has none. See places.py.
            doc_id = record["id"]
        elif record["id"]:
            doc_id = ("t3_" if record["is_post"] else "t1_") + record["id"]
        else:
            # Without an id the text can be analysed but not linked to. The x_ prefix marks that.
            doc_id = "x_" + hashlib.sha256(f"{record['sub']}|{created}|{title}|{body}".encode()).hexdigest()[:16]
        post_id = record["post_id"]
        if post_id and "/" not in post_id and not post_id.startswith("x_"):
            post_id = "t3_" + post_id
        self._rows.append((
            doc_id, POST if record["is_post"] else COMMENT, record["sub"],
            clean.author_code(author, self.salt, record.get("site", "")),
            created, title, body, record["score"], record["comments"], post_id or doc_id, record["parent"], 0,
            "t3_" + record["xpost"] if record["xpost"] else "",
        ))  # fmt: skip
        if len(self._rows) >= BATCH:
            self.flush()

    def add_all(self, records: Iterable[dict[str, Any]]) -> None:
        for record in records:
            self.add(record)

    def flush(self) -> None:
        if self._heads:
            self.db.many("INSERT OR REPLACE INTO heads VALUES(?,?,?,?,?)", self._heads)
            self._heads.clear()
        if not self._rows:
            return
        with self.db.tx() as con:
            for row in self._rows:
                if con.execute(
                    "INSERT OR IGNORE INTO docs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", row
                ).rowcount:  # fmt: skip
                    self._count(row)
                else:
                    self.stats.duplicates += 1
        self._rows.clear()

    def _count(self, row: tuple[Any, ...]) -> None:
        stats, created = self.stats, row[4]
        stats.subs[row[2]] += 1
        if row[1] == POST:
            stats.posts += 1
        else:
            stats.comments += 1
        if created:
            stats.first = min(stats.first or created, created)
            stats.last = max(stats.last, created)


def title_of(db: Db, post_id: str) -> str:
    """The title of a discussion, whether or not its first text is part of the material."""
    return db.value(
        "SELECT title FROM docs WHERE id=? UNION ALL SELECT title FROM heads WHERE id=? LIMIT 1", (post_id, post_id), ""
    )


def create_dataset(app: Db, name: str, kind: str) -> str:
    dataset_id = uuid.uuid4().hex[:12]
    app.execute(
        "INSERT INTO datasets(id,created,name,kind,status) VALUES(?,?,?,?,'importing')",
        (dataset_id, time.time(), name, kind),
    )
    return dataset_id


def update_dataset(app: Db, dataset_id: str, status: str, stats: dict[str, Any], notice: str | None = None) -> None:
    app.execute(
        "UPDATE datasets SET status=?, stats=?, notice=? WHERE id=?",
        (status, json.dumps(stats, ensure_ascii=False), notice, dataset_id),
    )


def describe(db: Db) -> dict[str, Any]:
    """The same numbers as an import gives, counted from what is stored."""
    stats = ImportStats()
    for row in db.query(
        "SELECT sub, kind, COUNT(*) n, MIN(NULLIF(created,0)) first, MAX(created) last FROM docs GROUP BY 1, 2"
    ):
        stats.subs[row["sub"]] += row["n"]
        if row["kind"] == POST:
            stats.posts += row["n"]
        else:
            stats.comments += row["n"]
        if row["first"]:
            stats.first = min(stats.first or row["first"], row["first"])
            stats.last = max(stats.last, row["last"])
    return stats.as_dict()


def import_files(
    app: Db,
    dataset_id: str,
    files: list[tuple[Path, str]],
    subs: Iterable[str] = (),
    after: int = 0,
    before: int = 0,
    progress: Callable[[float], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> ImportStats:
    """Import (path, original name) pairs into one data set. Raises UnreadableFile for unknown formats."""
    with open_dataset(dataset_id) as db:
        writer = DatasetWriter(db, subs, after, before)
        for index, (path, name) in enumerate(files):

            def report(share: float, index: int = index) -> None:
                if progress:
                    progress((index + share) / len(files))

            for record in read_records(path, report):
                writer.stats.read += 1
                if record is None:
                    writer.stats.unreadable += 1
                    continue
                writer.add(normalise(record, name))
                if stop and writer.stats.read % 5000 == 0 and stop():
                    writer.flush()
                    return writer.stats
            writer.flush()
        db.execute("ANALYZE")
    return writer.stats


def delete_dataset(app: Db, dataset_id: str) -> None:
    # The file first. If that fails, the list still shows it and it can be tried again.
    delete_db_file(dataset_path(dataset_id))
    app.execute("DELETE FROM datasets WHERE id=?", (dataset_id,))
