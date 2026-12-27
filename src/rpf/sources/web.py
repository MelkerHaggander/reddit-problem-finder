"""One careful way out to the forums' open interfaces.

It tells who it is, keeps a distance between calls to the same site, waits when a site asks for it, and gives up
instead of trying another way in.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from rpf import __version__
from rpf.llm.gateway import Cancelled
from rpf.sources.places import is_host

log = logging.getLogger("rpf")

AGENT_ENV = "RPF_USER_AGENT"
AGENT = f"reddit-problem-finder/{__version__}"
# The least number of seconds between the start of two calls to the same site.
DISTANCE = 1.0
TRIES = 4
# A site that wants a longer pause than this is left alone for this time.
LONGEST_WAIT = 120
LARGEST_ANSWER = 30 * 1024 * 1024


class Closed(Exception):
    """This place does not exist or may not be read. The argument is a short code for the reason."""

    def __init__(self, reason: str = "closed"):
        super().__init__(reason)
        self.reason = reason


class Down(Exception):
    """The site does not answer, or has had enough of us for now. The argument is a short code for the reason."""

    def __init__(self, reason: str = "down"):
        super().__init__(reason)
        self.reason = reason


def _only_open_web(request: httpx.Request) -> None:
    """Every address, also after a redirect, must be encrypted and lie outside this computer and its network."""
    if request.url.scheme != "https" or not is_host(request.url.host):
        raise Closed("address")


def _wait_asked(response: httpx.Response) -> float | None:
    """The seconds a site asks us to wait, if it does."""
    headers = response.headers
    if value := headers.get("retry-after", "").strip():
        try:
            return max(float(value), 0.0)
        except ValueError:
            pass
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        return max((when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp() - time.time(), 0.0)
    if "x-github-request-id" in headers and response.status_code in (403, 429):
        # GitHub says when its count starts again. Without that, its rule is to wait for a minute.
        if headers.get("x-ratelimit-remaining") == "0" and headers.get("x-ratelimit-reset", "").isdigit():
            return max(int(headers["x-ratelimit-reset"]) - time.time(), 0.0) + 1
        return 60.0
    return None


class Web:
    """Shared by every source in one analysis, and safe to use from several threads."""

    def __init__(
        self,
        cancel: threading.Event | None = None,
        transport: httpx.BaseTransport | None = None,
        wait: Callable[[float], None] | None = None,
        tries: int = TRIES,
    ):
        self.cancel = cancel or threading.Event()
        self.tries = tries
        self._wait = wait or self._really_wait
        self._client = httpx.Client(
            headers={"User-Agent": os.environ.get(AGENT_ENV, "").strip() or AGENT},
            timeout=httpx.Timeout(30, connect=15),
            follow_redirects=True,
            max_redirects=5,
            transport=transport,
            event_hooks={"request": [_only_open_web]},
        )
        self._lock = threading.Lock()
        self._sites: dict[str, threading.Lock] = {}
        self._next: dict[str, float] = {}

    def close(self) -> None:
        self._client.close()

    def _really_wait(self, seconds: float) -> None:
        if self.cancel.wait(seconds):
            raise Cancelled

    def _take_turn(self, site: str, distance: float) -> None:
        with self._lock:
            turn = self._sites.setdefault(site, threading.Lock())
        with turn:
            left = self._next.get(site, 0.0) - time.monotonic()
            if left > 0:
                self._wait(left)
            self._next[site] = time.monotonic() + distance

    def json(self, url: str, params: Any = None, headers: dict[str, str] | None = None, **pace: Any) -> Any:
        """The answer as data. Raises Closed when the place may not be read and Down when the site does not answer."""
        body = self.text(url, params, headers or {"Accept": "application/json"}, **pace)
        try:
            return json.loads(body)
        except ValueError:
            # A wall for programs, or a page where data should be.
            raise Closed("not_data") from None

    def text(
        self,
        url: str,
        params: Any = None,
        headers: dict[str, str] | None = None,
        distance: float = DISTANCE,
        lane: str = "",
    ) -> str:
        """`lane` keeps calls apart that the same site counts separately."""
        site = urlsplit(url).netloc
        reason = "down"
        for attempt in range(self.tries):
            if self.cancel.is_set():
                raise Cancelled
            self._take_turn(site + lane, distance)
            pause = 2.0 * 3**attempt
            try:
                status, body, asked = self._ask(url, params, headers)
            except httpx.HTTPError as exc:
                log.warning("No answer from %s: %s", site, type(exc).__name__)
                status, asked = 0, None
            else:
                if status == 200:
                    return body
                log.warning("%s answered %s", site, status)
                if status == 401:
                    raise Closed("key")
                if 400 <= status < 500 and status not in (408, 425, 429) and asked is None:
                    raise Closed("missing" if status in (404, 410, 422) else "closed")
            reason = "limit" if status in (403, 429) else "down"
            pause = pause if asked is None else asked
            if attempt == self.tries - 1 or pause > LONGEST_WAIT:
                break
            self._wait(pause)
        raise Down(reason)

    def _ask(self, url: str, params: Any, headers: dict[str, str] | None) -> tuple[int, str, float | None]:
        with self._client.stream("GET", url, params=params, headers=headers) as response:
            size, parts = 0, []
            for part in response.iter_bytes():
                size += len(part)
                if size > LARGEST_ANSWER:
                    raise Closed("too_large")
                parts.append(part)
            body = b"".join(parts).decode(response.charset_encoding or "utf-8", "replace")
            return response.status_code, body, _wait_asked(response)
