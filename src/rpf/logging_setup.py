"""structlog configuration: console output + JSONL file per data dir."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import structlog


def setup_logging(data_dir: Path | None = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if data_dir is not None:
        log_dir = data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_dir / "run.jsonl", encoding="utf-8"))

    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(message)s")

    # Quiet third-party per-call chatter (httpx "HTTP Request: POST...",
    # google-genai "AFC is enabled..."). Our own structured logs stay at INFO.
    for noisy in ("httpx", "httpcore", "google_genai", "google.genai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.KeyValueRenderer(key_order=["event"]),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
