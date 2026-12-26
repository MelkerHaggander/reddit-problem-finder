"""Does the app open the right discussions on Hacker News? Needs internet: about 800 calls, 8 minutes the first time.

    python benchmarks/discussions.py FOLDER

A search knows of far more discussions than there is time to open. For each question, discussions are drawn at random
among those and read in full, so that every way to choose can be judged on the same draw. What counts is how many
answers name the subject, by a list of words, and were not already found by the search. 100 % is the best choice that
could be made. What is fetched is kept in FOLDER, so the next time takes a few seconds. Delete it when you are done.

The way to choose was picked with other draws for the first three questions. The last two were written afterwards.
"""

from __future__ import annotations

import json
import random
import re
import shutil
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import yaml

from rpf.db import DATASET_SCHEMA, Db
from rpf.embed import get_embedder
from rpf.models import AnalysisRequest, default_period
from rpf.sources import forums
from rpf.sources.datasets import DatasetWriter
from rpf.sources.hacker_news import HackerNews
from rpf.sources.places import HACKER_NEWS
from rpf.sources.reader import Need
from rpf.sources.web import Web
from rpf.text.clean import scrub

DRAWN = 110
PARTS = {"a tenth": 10, "a fifth": 5, "a third": 3}
QUESTIONS = yaml.safe_load(Path(__file__).with_suffix(".yaml").read_text(encoding="utf-8"))


def fetch(name: str, question: dict, folder: Path, reader: HackerNews, need: Need) -> None:
    """What the search knows of, and a random draw of those discussions with all their answers."""
    known, answers = folder / f"{name}.db", folder / f"{name}.json"
    if answers.exists():
        return
    known.unlink(missing_ok=True)
    with Db(known, DATASET_SCHEMA) as db:
        writer = DatasetWriter(db, (), need.start, need.end)
        for kind, query in reader.parts(HACKER_NEWS, need):
            writer.add_all(reader.read(HACKER_NEWS, kind, query, need))
        writer.flush()
        rows = db.query("SELECT id FROM heads WHERE comments>4 UNION SELECT id FROM docs WHERE kind=0 AND comments>4")
        drawn = random.Random(11).sample(sorted(r["id"] for r in rows), min(DRAWN, len(rows)))
    print(f"{name}: {len(rows)} discussions known, {len(drawn)} drawn", flush=True)
    got = {post: [scrub(r["body"] or "").strip() for r in reader.replies(HACKER_NEWS, post, need)] for post in drawn}
    answers.write_text(json.dumps(got), encoding="utf-8")


def judge(name: str, question: dict, folder: Path, need: Need) -> dict[str, list[float]]:
    answers = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    job = SimpleNamespace(
        plan=SimpleNamespace(topic_phrases=question["topic"], problem_phrases=question["problems"]),
        embedder=lambda: get_embedder("sentence"),
    )
    known, bare = folder / f"{name}.db", folder / f"{name} titles.db"
    shutil.copy(known, bare)
    with Db(known, DATASET_SCHEMA) as db:
        found = {row["body"] for row in db.query("SELECT body FROM docs WHERE kind=1")}
        used = [post for _, post in forums.best_discussions(job, db, [HACKER_NEWS], need, 10**6)]
    with Db(bare, DATASET_SCHEMA) as db:
        # Without what the search found in them, the app goes by the headline.
        db.execute("DELETE FROM docs WHERE kind=1")
        headline = [post for _, post in forums.best_discussions(job, db, [HACKER_NEWS], need, 10**6)]
    bare.unlink()
    named = re.compile(question["names"], re.I)
    worth = {post: sum(bool(named.search(b)) and b not in found for b in bodies) for post, bodies in answers.items()}
    best = sorted(worth.values(), reverse=True)

    def share(order: list[str]) -> list[float]:
        order = [post for post in order if post in worth]
        order += [post for post in worth if post not in set(order)]
        tops = [max(len(worth) // part, 1) for part in PARTS.values()]
        return [sum(worth[post] for post in order[:top]) / max(sum(best[:top]), 1) for top in tops]

    draw = random.Random(3)
    chance = np.mean([share(draw.sample(sorted(worth), len(worth))) for _ in range(300)], axis=0)
    return {"By chance": list(chance), "Headline only": share(headline), "Used": share(used)}


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    start, end = default_period()
    results = []
    with closing(Web()) as web:
        for name, question in QUESTIONS.items():
            request = AnalysisRequest(mode="discover", area=name, start=start, end=end)
            need = Need("standard", request.start_ts, request.end_ts, question["search"], comments=True)
            fetch(name, question, folder, HackerNews(web), need)
            results.append(judge(name, question, folder, need))
    groups = {name: [result] for name, result in zip(QUESTIONS, results, strict=True)}
    groups |= {"Mean of the first three": results[:3], "Mean of the last two": results[3:], "Mean of all": results}
    print(f"\nShare of the best possible when this part is opened: {', '.join(PARTS)}")
    for title, chosen in groups.items():
        print(title)
        for way in results[0]:
            print(f"  {way:14s}", " ".join(f"{x:5.0%}" for x in np.mean([r[way] for r in chosen], axis=0)))


if __name__ == "__main__":
    main()
