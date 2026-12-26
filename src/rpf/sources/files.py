"""Read texts that the user already has: Reddit archives, API listings, Reddit's own data export, and JSON or CSV from
any forum.

Files are streamed, so size does not matter for memory. Compression is detected from the content, not the name.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import re
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

import zstandard

from rpf.sources import places

ZSTD_MAGIC, GZIP_MAGIC = b"\x28\xb5\x2f\xfd", b"\x1f\x8b"
_ID = re.compile(r"[0-9a-z]{2,13}", re.I)
_LINK_IDS = re.compile(r"/comments/([0-9a-z]+)(?:/[^/\s]*)?(?:/([0-9a-z]+))?", re.I)
_LINK_SUB = re.compile(r"(?:^|/)r/([A-Za-z0-9_]{2,40})")
_ADDRESS = re.compile(r"https?://([^\s/]+/\S*)", re.I)
# One JSON text without line breaks may be this large. Larger files must be line based.
MAX_WHOLE_JSON = 200 * 1024 * 1024


class UnreadableFile(Exception):
    """The file is not in a format the app understands. The argument is a translation key."""


def compression(path: Path) -> str:
    with path.open("rb") as fh:
        magic = fh.read(4)
    if magic == ZSTD_MAGIC:
        return "zstd"
    return "gzip" if magic[:2] == GZIP_MAGIC else "plain"


def _open(path: Path, raw: BinaryIO) -> BinaryIO:
    kind = compression(path)
    if kind == "zstd":
        # Reddit archives use a 2 GB window, which the library refuses by default.
        return zstandard.ZstdDecompressor(max_window_size=2**31).stream_reader(raw, read_across_frames=True)
    if kind == "gzip":
        return gzip.open(raw, "rb")  # type: ignore[return-value]
    return raw


def _children(node: Any) -> Iterator[dict[str, Any]]:
    """Walk Reddit listings, plain lists and nested replies."""
    if isinstance(node, list):
        for item in node:
            yield from _children(item)
    elif isinstance(node, dict):
        kind, data = node.get("kind"), node.get("data")
        if kind == "Listing" and isinstance(data, dict):
            yield from _children(data.get("children", []))
        elif kind in ("t1", "t3") and isinstance(data, dict):
            yield {**data, "kind": kind}
            yield from _children(data.get("replies") or [])
        elif kind == "more":
            return
        elif isinstance(data, list) and "id" not in node:
            yield from _children(data)
        else:
            yield node


def read_records(path: Path, progress: Callable[[float], None] | None = None) -> Iterator[dict[str, Any] | None]:
    """Yield raw records. None stands for a line that could not be read."""
    size = max(path.stat().st_size, 1)
    with path.open("rb") as raw:
        stream = _open(path, raw)
        text = io.TextIOWrapper(stream, encoding="utf-8-sig", errors="replace", newline="")
        try:
            first = ""
            for line in text:
                if line.strip():
                    first = line
                    break
            if not first:
                # A cut-off compressed file ends before its first line without raising an error.
                raise UnreadableFile("file_empty" if compression(path) == "plain" else "file_damaged")
            head = first.lstrip()
            if head[0] in "{[":
                try:
                    record = json.loads(first)
                except ValueError:
                    record = None
                if (
                    isinstance(record, dict)
                    and record.get("kind") != "Listing"
                    and not isinstance(record.get("data"), list)
                ):
                    yield from _children(record)
                    for count, line in enumerate(text):
                        if progress and count % 5000 == 0:
                            progress(min(raw.tell() / size, 1.0))
                        if not line.strip():
                            continue
                        try:
                            yield from _children(json.loads(line))
                        except ValueError:
                            yield None
                    return
                rest = first + text.read(MAX_WHOLE_JSON)
                if len(rest) >= MAX_WHOLE_JSON:
                    raise UnreadableFile("json_too_large")
                try:
                    yield from _children(json.loads(rest))
                except ValueError:
                    raise UnreadableFile("not_json") from None
                return
            yield from _read_csv(first, text, raw, size, progress)
        except (zstandard.ZstdError, gzip.BadGzipFile, EOFError):
            raise UnreadableFile("file_damaged") from None


def _read_csv(first: str, text: Any, raw: BinaryIO, size: int, progress: Any) -> Iterator[dict[str, Any] | None]:
    delimiter = max(",;\t", key=first.count)
    names = [name.strip().lower() for name in next(csv.reader([first], delimiter=delimiter))]
    if not {"title", "body", "text", "selftext", "content"} & set(names):
        raise UnreadableFile("unknown_format" if re.search(r"[\x00-\x08\ufffd]", first) else "csv_columns")
    csv.field_size_limit(min(sys.maxsize, 10_000_000))
    for count, row in enumerate(csv.DictReader(text, fieldnames=names, delimiter=delimiter)):
        if progress and count % 5000 == 0:
            progress(min(raw.tell() / size, 1.0))
        yield {k: v for k, v in row.items() if k is not None}


def _timestamp(record: dict[str, Any]) -> int:
    for name in ("created_utc", "created", "date", "created_at", "timestamp"):
        value = record.get(name)
        if value in (None, ""):
            continue
        try:
            number = float(value)
            return int(number / 1000 if number > 1e11 else number)
        except (TypeError, ValueError):
            pass
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace(" UTC", "+00:00").replace("Z", "+00:00"))
            return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp())
        except ValueError:
            continue
    return 0


def _number(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _bare_id(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = text[3:] if text[:3] in ("t1_", "t3_") else text
    return text if _ID.fullmatch(text) else ""


def _body(record: dict[str, Any], first: str) -> str:
    body = record.get(first)
    if body is None:
        body = next((record[k] for k in ("body", "selftext", "text", "content") if record.get(k)), "")
    return str(body or "")


def _elsewhere(record: dict[str, Any], forum: str) -> dict[str, Any]:
    """A text from another forum than Reddit. It is known by its own address, so that the report links to the right
    place. Without one it is known by its id, with the mark x_ that says that there is nothing to link to."""

    def key(value: Any) -> str:
        value = str(value or "").strip()
        if match := _ADDRESS.fullmatch(value):
            return match.group(1)
        return "x_" + hashlib.sha256(f"{forum}|{value}".encode()).hexdigest()[:16] if value else ""

    link = next(
        (v for k in ("permalink", "url", "link") if _ADDRESS.fullmatch(v := str(record.get(k) or "").strip())), ""
    )
    own = key(link or record.get("id"))
    thread = key(record.get("thread") or record.get("link_id"))
    is_post = not thread or thread == own
    return {
        "is_post": is_post, "id": own, "sub": forum, "site": places.site_of(forum),
        "author": str(record.get("author") or ""), "created": _timestamp(record),
        "title": str(record.get("title") or "") if is_post else "", "body": _body(record, "body"),
        "score": _number(record.get("score")), "comments": _number(record.get("num_comments")) if is_post else None,
        "post_id": thread or own, "parent": key(record.get("parent_id") or record.get("parent")), "xpost": "",
        "gone": False,
    }  # fmt: skip


def normalise(record: dict[str, Any], file_name: str) -> dict[str, Any]:
    """Map any known layout to one shape. Only the fields the analysis needs are kept."""
    if not record.get("subreddit") and record.get("forum"):
        forum = places.parse(str(record["forum"]))
        if forum and places.source_of(forum) != "reddit":
            return _elsewhere(record, forum)
    name = file_name.lower()
    raw_kind = str(record.get("kind") or record.get("name") or "")
    if raw_kind.startswith("t3") or (record.get("link_id") is None and record.get("title") not in (None, "")):
        is_post = True
    elif raw_kind.startswith("t1") or record.get("link_id") or record.get("parent_id"):
        is_post = False
    else:
        is_post = "comment" not in name and not name.startswith("rc_") and "title" in record
    link = str(record.get("permalink") or record.get("url") or record.get("link") or "")
    ids = _LINK_IDS.search(link)
    own_id = _bare_id(record.get("id"))
    if not own_id and ids:
        own_id = (ids.group(1) if is_post else ids.group(2) or "").lower()
    post_id = own_id if is_post else _bare_id(record.get("link_id")) or (ids.group(1).lower() if ids else "")
    parent = str(record.get("parent_id") or record.get("parent") or "").strip().lower()
    if parent and not parent.startswith(("t1_", "t3_")):
        parent = "t1_" + parent if _bare_id(parent) else ""
    sub = str(record.get("subreddit") or "").strip()
    sub = sub[2:] if sub.lower().startswith("r/") else sub
    if not sub and (match := _LINK_SUB.search(link)):
        sub = match.group(1)
    if not sub:
        # Archive files are often named <subreddit>_comments or r_<subreddit>_posts.
        stem = re.sub(r"\.(zst|gz|jsonl|ndjson|json|csv|txt)", "", file_name, flags=re.I)
        match = re.fullmatch(r"(?:r[_-])?([A-Za-z0-9_]{2,40}?)[_-](?:submissions|posts|comments)", stem)
        sub = match.group(1) if match else ""
    meta = record.get("_meta") if isinstance(record.get("_meta"), dict) else {}
    return {
        "is_post": is_post,
        "id": own_id,
        "sub": sub,
        "author": str(record.get("author") or ""),
        "created": _timestamp(record),
        "title": str(record.get("title") or "") if is_post else "",
        "body": _body(record, "selftext" if is_post else "body"),
        "score": _number(record.get("score")),
        "comments": _number(record.get("num_comments")) if is_post else None,
        "post_id": post_id,
        "parent": parent,
        "xpost": _bare_id(record.get("crosspost_parent")),
        "gone": bool(meta.get("was_deleted_later") or meta.get("removal_type") or record.get("removed_by_category")),
    }
