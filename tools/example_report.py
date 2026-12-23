"""Write an example report from the made-up posts in tests/test_e2e.py.

    python tools/example_report.py docs/example-report.md

The whole pipeline runs, but with the LLM switched off. The report shows the format, never an analysis of real posts.
Needs the [ml] extras and downloads the embedding model on the first run.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

NOTE = """\
> **This is an example of the format, not an analysis.** The posts are made up: they are the test data in
> [`tests/test_e2e.py`](../tests/test_e2e.py). No real Reddit post and no real person is quoted. The LLM was switched
> off, so names and descriptions are placeholders. The clusters, scores, trends and quotes come from a real run.

"""


def main(target: str) -> None:
    os.environ["RPF_KILL_SWITCH"] = "1"
    os.environ["RPF_AUTHOR_SALT"] = "example-report"
    from tests.test_e2e import _e2e_config, _run_pipeline

    with tempfile.TemporaryDirectory() as folder:
        data_dir = Path(folder)
        _run_pipeline(data_dir)
        report = _e2e_config(data_dir).report_md_path.read_text(encoding="utf-8")
    title, rest = report.split("\n", 1)
    Path(target).write_text(f"{title}\n\n{NOTE}{rest.lstrip()}", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
