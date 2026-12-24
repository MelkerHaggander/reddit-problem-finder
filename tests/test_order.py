"""Which texts are read first, and how much of a long text is sent."""

from __future__ import annotations

import contextlib
import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from rpf.db import RUN_SCHEMA, Db
from rpf.embed import HashEmbedder
from rpf.importer import Importer
from rpf.llm.simulated import demo_threads
from rpf.pipeline import plan
from rpf.pipeline.detect import DEPTH, SCORED_PER_READ, TEXT_CHARS, draw
from rpf.pipeline.job import run_dir
from rpf.text.signals import PASSAGE_WORDS, ProblemModel, ReadingOrder, load_cases
from tests.helpers import Model, demo_records, file_request, ready_for_files, run, start_engine


def test_a_score_does_not_depend_on_the_other_texts():
    found = np.random.default_rng(1).normal(size=(500, 3)) * [1, 5, 0.1] + [0, 2, 7]
    order = ReadingOrder(found[:300], 0.5)
    assert np.allclose(order(found[300:]), order(found)[300:])
    # Each part counts as much whatever its scale.
    scaled = found * [10, 0.2, 3] - 1
    assert np.allclose(ReadingOrder(scaled[:300], 0.5)(scaled), order(found))


@pytest.mark.parametrize(("weight", "winner"), [(0.0, 0), (1.0, 1)])
def test_the_weight_decides_between_problem_and_topic(weight, winner):
    usual = np.random.default_rng(1).normal(size=(300, 3))
    problem, topic = [3.0, 0.0, 0.0], [0.0, 3.0, 3.0]
    assert ReadingOrder(usual, weight)(np.array([problem, topic])).argmax() == winner


@pytest.fixture
def texts(tmp_path):
    db = Db(tmp_path / "run.db", RUN_SCHEMA)
    db.many(
        "INSERT INTO docs(n,id,dataset,kind,sub,author,created,post_id,parent_id,thread,picked) "
        "VALUES(?,?,'d',0,'s','',0,'p','','t',?)",
        [(n, f"t3_{n}", int(n % 4 == 0)) for n in range(1, 1001)],
    )
    yield SimpleNamespace(run=db)
    db.close()


def test_texts_are_drawn_fairly_and_the_same_every_time(texts):
    first = draw(texts, 100, seed=1)
    assert first == draw(texts, 100, seed=1) == sorted(set(first)) and len(first) == 100
    assert first != draw(texts, 100, seed=2)
    unread = draw(texts, 2000, seed=1, unread=True)
    assert len(unread) == 750 and all(n % 4 for n in unread)
    # Every text has the same chance: over many draws they come from the whole material.
    many = [n for seed in range(40) for n in draw(texts, 50, seed)]
    assert 470 < np.mean(many) < 530


def test_a_long_text_is_sent_with_its_beginning_and_its_problem():
    problem = "I waste an hour every day\ntyping the same numbers twice, and I still make mistakes."
    calm = [
        f"Lunch number {n} was soup by the window.\n\nThe sun was out on day {n} and the park was green."
        for n in range(200)
    ]
    for place in (30, 100, 199):
        body = "\n\n".join(["Hello from the start.", *calm[:place], problem, *calm[place:]])
        sent = ProblemModel().shorten(body, TEXT_CHARS)
        assert 0.9 * TEXT_CHARS < len(sent) <= TEXT_CHARS + 10 < len(body) / 3
        assert sent.startswith("Hello from the start.") and "[...]" in sent
        assert "I waste an hour every day" in sent and "typing the same numbers twice" in sent
        # Everything sent stands in the text, in the same order.
        at, flat = 0, " ".join(body.split())
        for piece in " ".join(sent.split()).split("[...]"):
            at = flat.index(piece.strip(), at)
    assert ProblemModel().shorten(problem, TEXT_CHARS) == problem


def test_a_text_without_full_stops_is_judged_to_its_end():
    calm = "and then the bus went on to the next stop in the usual way "
    text = calm * 30 + "but the system keeps crashing and I have to type it all again " + calm * 3
    passage, _, _ = ProblemModel().best_passage("", text)
    assert "keeps crashing" in passage and len(passage.split()) <= PASSAGE_WORDS
    assert "keeps crashing" in ProblemModel().shorten(text, 1000)


def test_many_subreddits_share_the_same_effort(monkeypatch):
    asked = []
    monkeypatch.setattr(
        plan, "_samples", lambda job, name, wanted: asked.append(wanted) or [{"title": name, "body": "I nurse"}]
    )
    job = SimpleNamespace(
        embedder=HashEmbedder, stop_if_cancelled=lambda: None, progress=lambda share: None,
        plan=SimpleNamespace(topic_phrases=["nurse"], problem_phrases=["charting takes too long"]),
    )  # fmt: skip
    for count in (3, 40, 80):
        asked.clear()
        found = plan._measure(job, [f"sub{n}" for n in range(count)])
        assert len(found) == count and sum(asked) <= plan.SAMPLE_TOTAL
        assert min(asked) >= plan.SAMPLE_TEXTS_MIN


def test_the_right_texts_are_read_first_in_a_large_material(app_db, tmp_path):
    """The demo texts among 3,000 others in the same subreddits. A quick analysis reads one in eight."""
    records, draws = demo_records(), random.Random(7)
    subs = sorted({r["subreddit"] for r in records})
    calm = [c.text for c in load_cases() if not c.problem]
    for number in range(3000):
        records.append({
            "id": f"x{number:04d}", "subreddit": draws.choice(subs), "author": f"other_{number}", "title": "",
            "selftext": " ".join(draws.sample(calm, 3)), "created_utc": records[0]["created_utc"] + number, "score": 1,
        })  # fmt: skip
    path = tmp_path / "large.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    importer = Importer(app_db)
    dataset = importer.start([(path, path.name)], [])
    importer.wait(dataset)
    ready_for_files(app_db)
    engine = start_engine(app_db, Model())
    run_id, status = run(engine, file_request(dataset, depth="quick"))
    assert status == "done"
    with contextlib.closing(Db(run_dir(run_id) / "run.db", RUN_SCHEMA)) as db:
        counts = db.get("counts")
    engine.close()
    most = DEPTH["quick"]["read"]
    assert counts["kept"] > 3000 and counts["read"] == most and counts["scored"] == most * SCORED_PER_READ
    problems = sum(t["l"] == "P" for t in demo_threads())
    assert counts["labels"]["P"] >= 0.9 * problems
