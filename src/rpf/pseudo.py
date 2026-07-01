"""Pseudonymization (GDPR, section 11). NOT optional.

- Authors are hashed SHA-256(salt + author) at normalize time; plaintext is
  never written to any pipeline output (enforced by tests/test_pseudonymization.py).
- Quote text is scrubbed of u/username mentions and e-mail addresses before
  it can appear in reports.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
from pathlib import Path

import structlog

log = structlog.get_logger()

SALT_ENV_VAR = "RPF_AUTHOR_SALT"

_USER_MENTION_RE = re.compile(r"(?<![\w/])/?u/[A-Za-z0-9_-]+")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def resolve_salt(salt_file: Path) -> str:
    """Secret salt resolution: env var > local secret file > generate+persist.

    The salt must stay stable across runs so author hashes join consistently,
    and must stay secret so hashes cannot be reversed by dictionary attack.
    """
    env = os.environ.get(SALT_ENV_VAR)
    if env:
        return env
    if salt_file.exists():
        return salt_file.read_text(encoding="utf-8").strip()
    salt = secrets.token_hex(32)
    salt_file.parent.mkdir(parents=True, exist_ok=True)
    salt_file.write_text(salt, encoding="utf-8")
    log.warning(
        "generated_new_author_salt",
        path=str(salt_file),
        note=f"Keep this file secret and gitignored, or set {SALT_ENV_VAR}.",
    )
    return salt


def hash_value(value: str, salt: str) -> str:
    return hashlib.sha256((salt + value).encode("utf-8")).hexdigest()


def scrub_text(text: str) -> str:
    """Remove direct identifiers from text destined for reports/quotes."""
    text = _USER_MENTION_RE.sub("u/[redacted]", text)
    text = _EMAIL_RE.sub("[email redacted]", text)
    return text
