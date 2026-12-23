"""Write the example report in docs/ from the made-up posts in tools/example_data.yaml.

    python tools/example_report.py docs/example-report.md

Every step of the pipeline runs, except the call to the LLM: the answers are written by hand in the data file. The
tool stops if a cluster mixes two of the problems, so an answer can never describe the wrong posts.
Needs the [ml] extras and downloads the embedding model on the first run.
"""

from __future__ import annotations

import json
import os
import random
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import yaml
import zstandard

DATA = Path(__file__).with_name("example_data.yaml")
NOTE = """\
> **This is a made-up example.** It shows what a report looks like, not what people think. The posts, the subreddits
> and the texts about each problem are [written by hand](../tools/example_data.yaml). The filtering, the clusters, the
> scores, the trends and the order come from a real run.

"""


def _posts(data: dict) -> list[dict]:
    """The made-up posts as Reddit rows. An id such as p2-5 says which problem the post belongs to."""
    rng = random.Random(7)
    groups = [(f"p{n}", p["posts"]) for n, p in enumerate(data["problems"])] + [("other", data["other_posts"])]
    rows = []
    for name, posts in groups:
        for i, (month, title, body) in enumerate(posts):
            when = datetime.strptime(f"{month}-{rng.randint(1, 28)}", "%Y-%m-%d").replace(tzinfo=timezone.utc)
            subreddit = data["subreddits"][i % 2]
            rows.append({
                "id": f"{name}-{i}", "subreddit": subreddit, "author": f"made_up_{name}_{i}",
                "created_utc": int(when.timestamp()), "title": title, "selftext": body,
                "score": rng.randint(3, 120), "num_comments": rng.randint(1, 40),
                "permalink": f"/r/{subreddit}/comments/{name}-{i}/",
            })
    return rows


def _config(data: dict, folder: Path):
    from rpf.config import AppConfig

    cfg = AppConfig(industry=data["industry"], subreddits=data["subreddits"], data_dir=folder)
    # The defaults are set for thousands of posts. These fit about fifty.
    cfg.semantic.keep_threshold = 0.15
    cfg.cluster.min_cluster_size = 5
    cfg.cluster.umap_n_components = 5
    cfg.cluster.umap_n_neighbors = 10
    cfg.report.quotes_in_report = 5
    return cfg


def _answers(cfg, data: dict) -> dict[int, dict]:
    """Cluster id -> the answer for the problem that its posts belong to."""
    found: dict[int, set[str]] = {}
    for cluster, post in pl.read_parquet(cfg.scored_path).select("cluster_id", "id").iter_rows():
        if cluster >= 0:
            found.setdefault(cluster, set()).add(post.split("-")[0])
    mixed = {c: sorted(names) for c, names in found.items() if len(names) > 1 or "other" in names}
    if mixed:
        raise SystemExit(f"These clusters mix posts about different things: {mixed}")
    name = {c: names.pop() for c, names in found.items()}
    return {
        c: data["problems"][int(n[1:])]["answer"]
        | {"merge_with_cluster_ids": [other for other, m in name.items() if m == n and other != c]}
        for c, n in name.items()
    }


def main(target: str) -> None:
    from rpf.cluster import run_cluster
    from rpf.filter.lexicon import run_lexicon
    from rpf.filter.semantic import run_semantic
    from rpf.filter.structural import run_structural
    from rpf.ingest import run_ingest
    from rpf.llm import synthesize
    from rpf.manifest import RunManifest
    from rpf.normalize import run_normalize
    from rpf.rank import run_rank
    from rpf.report import run_report
    from rpf.score import run_score

    os.environ["RPF_AUTHOR_SALT"] = "example-report"
    os.environ.pop("RPF_KILL_SWITCH", None)
    data = yaml.safe_load(DATA.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as folder:
        cfg = _config(data, Path(folder))
        cfg.dumps_dir.mkdir(parents=True, exist_ok=True)
        rows = "\n".join(json.dumps(row) for row in _posts(data)).encode()
        (cfg.dumps_dir / f"{data['subreddits'][0]}_submissions.zst").write_bytes(zstandard.compress(rows))

        class HandWritten:
            """Stands in for the LLM client: no call leaves the machine."""

            def __init__(self, *_):
                self.answers = _answers(cfg, data)

            def generate_json(self, _system: str, _user: str, purpose: str) -> dict:
                return self.answers[int(purpose.removeprefix("synthesis_c"))]

        synthesize.LLMClient = HandWritten
        manifest = RunManifest.create(cfg.model_dump(mode="json"), cfg.seed, cfg.industry)
        for step in [
            run_ingest, run_normalize, run_structural, run_lexicon, run_semantic, run_score,
            run_cluster, synthesize.run_synthesize, run_rank, run_report,
        ]:
            step(cfg, manifest)
        title, rest = cfg.report_md_path.read_text(encoding="utf-8").split("\n", 1)
    Path(target).write_text(f"{title}\n\n{NOTE}{rest.strip()}\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1])
