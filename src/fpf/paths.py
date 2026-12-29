"""Where the app keeps its files: one private folder on the user's own computer."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

HOME_ENV = "FPF_HOME"


def _standard(name: str) -> Path:
    """Where each system wants an app to keep its files."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / name
    return Path(base) / name.replace("-", " ").title().replace(" ", "")


def _folders() -> tuple[Path, Path]:
    """The app's folder now, and until version 1.3.0, when the app was called Reddit Problem Finder."""
    return _standard("forum-problem-finder"), _standard("reddit-problem-finder")


def home() -> Path:
    if override := os.environ.get(HOME_ENV):
        return private_dir(Path(override).expanduser())
    folder, old = _folders()
    # The old folder is used where it is for as long as it could not be renamed.
    return private_dir(old if old.is_dir() and not folder.is_dir() else folder)


def take_over() -> None:
    """Bring along what was saved under the app's old name. The keys follow when they are asked for, see KeyStore."""
    for name, value in list(os.environ.items()):
        if name.startswith("RPF_"):
            os.environ.setdefault("FPF_" + name.removeprefix("RPF_"), value)
    folder, old = _folders()
    if os.environ.get(HOME_ENV) or folder.is_dir() or not old.is_dir():
        return
    with only_one() as free:
        pass
    if free:
        # Windows says no while another program has something in the folder open. Then the next start tries again.
        with contextlib.suppress(OSError):
            old.rename(folder)


def private_dir(path: Path) -> Path:
    """Create a folder that only the current user can open."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        path.chmod(0o700)
    return path


@contextmanager
def only_one() -> Iterator[bool]:
    """False when another process already uses the folder.

    An analysis that is marked as running when the app starts must have been cut off. That only holds with one
    process at a time. The system lets go of the lock when the process ends, however it ends.
    """
    with (home() / "app.lock").open("a+") as fh:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def log_file() -> Path:
    return private_dir(home() / "logs") / "app.log"


def write_private(path: Path, text: str) -> None:
    """Write a file with owner-only access from the first byte, replacing it in one step."""
    private_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def resource(name: str) -> Path:
    return Path(__file__).parent / "resources" / name
