"""Small helpers shared across pipeline steps."""

from __future__ import annotations

from pathlib import Path


def require_input(path: Path, prev_command: str) -> None:
    """Fail early with a friendly message if a step's input is missing.

    Steps read the previous stage's Parquet; running them out of order would
    otherwise surface a raw library traceback. This points at the fix instead.
    """
    if not Path(path).exists():
        raise FileNotFoundError(
            f"Missing pipeline input: {path}\n"
            f"Run `rpf {prev_command}` first (or `rpf run-all`)."
        )
