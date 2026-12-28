"""The made-up demo texts as a data set, spread over the last twelve months."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fpf.db import Db
from fpf.llm.simulated import answers, demo_threads
from fpf.models import AnalysisRequest, Lang, Mode, default_period
from fpf.sources.datasets import DatasetWriter, create_dataset, open_dataset, update_dataset


def add_demo_data(app: Db) -> str:
    start, end = default_period()
    first = datetime(start.year, start.month, start.day, 9, tzinfo=UTC)
    month = (end - start).days / 12
    dataset_id = create_dataset(app, "Demo", "demo")
    with open_dataset(dataset_id) as db:
        writer = DatasetWriter(db)
        for number, text in enumerate(demo_threads()):
            days = (text["m"] - 1) * month + 2 + (text["post"] * 7) % 24
            thread = f"{text['sub']}/t/{text['post'] + 1}"
            at = first + timedelta(days=days, hours=number - text["post"])
            writer.add({
                "is_post": text["is_post"], "id": thread if text["is_post"] else f"{thread}/{number}",
                "sub": text["sub"], "author": f"demo_{text['by']}", "created": int(at.timestamp()),
                "title": text.get("t", ""),
                "body": text["b"], "score": 1, "comments": None, "post_id": thread,
                "parent": "" if text["is_post"] else thread, "xpost": "", "gone": False,
            })  # fmt: skip
        writer.flush()
        update_dataset(app, dataset_id, "ready", writer.stats.as_dict())
    return dataset_id


def demo_request(mode: Mode, language: Lang) -> AnalysisRequest:
    """The request that goes with the demo texts, filled in as a user would do it."""
    at = 0 if language == "sv" else 1
    texts = answers()["request"]
    start, end = default_period()
    return AnalysisRequest(
        mode=mode, area=texts["area"][at], audience=texts["audience"][at], start=start, end=end, source="demo",
        problem=texts["problem"][at] if mode == "validate" else "", depth="quick", report_language=language,
    )  # fmt: skip
