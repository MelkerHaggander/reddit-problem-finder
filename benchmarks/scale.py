"""Time, memory, calls and tokens for different amounts of material.

    python benchmarks/scale.py --texts 100000 --depth standard

The material is made up and the model is simulated, so nothing is sent anywhere and nothing costs money. The waiting
time for a real provider is therefore missing. Tokens are counted roughly (characters / 3.6) from the real prompts
and from answers of a realistic length. Hidden reasoning, which providers bill as output, cannot be measured here.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import random
import re
import tempfile
import threading
import time
import zlib
from collections import defaultdict
from pathlib import Path

import zstandard

from rpf import paths

PLACES = [
    "the surgical ward", "a night shift", "the emergency room", "a small clinic", "the third floor", "home care",
    "intensive care", "the maternity ward", "a rural hospital", "the oncology unit", "a rehab centre", "day surgery",
    "the children's ward", "a nursing home", "psychiatry", "the dialysis unit", "a teaching hospital", "outpatients",
    "the stroke unit", "a county hospital", "cardiology", "the float pool", "a private practice", "orthopaedics",
]  # fmt: skip
FILLER = [
    "I have worked at {p} for {n} years now.", "We are {n} people on a normal day.", "It was a {d} when it happened.",
    "My colleague from {p} told me the same thing.", "Thanks for reading all of this.", "Not sure what others think.",
    "The coffee machine at {p} is new since {d}.", "I started on a {d} in spring.", "There were {n} of us in the room.",
    "Our manager is on leave until {d}.", "I moved here from {p} about {n} months ago.", "Anyway, that is my story.",
    "Edit: spelling.", "Someone asked about {p} last {d} too.", "We had {n} new students start on {d}.",
    "I like the people here a lot.", "It has been raining since {d}.", "The parking outside {p} is fine.",
    "I will ask again on {d}.", "For context, {p} has around {n} beds.", "Happy {d} everyone!",
]  # fmt: skip
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def write_material(path: Path, count: int, seed: int = 1) -> None:
    """A made-up archive: discussions in 60 subreddits, one text in 16 with a problem from the demo."""
    from rpf.llm.simulated import demo_threads
    from rpf.text.signals import load_cases

    rng = random.Random(seed)
    problems = [t["b"].replace("\n", " ") for t in demo_threads() if t["l"] == "P"]
    others = [c.text.replace("\n", " ") for c in load_cases()]
    subs = [f"nursing_{i}" if i < 20 else f"other_{i}" for i in range(60)]
    now = int(time.time()) - 86400

    def body(words: int) -> str:
        out, size = [], 0
        while size < words:
            line = rng.choice(FILLER).format(p=rng.choice(PLACES), n=rng.randint(2, 90), d=rng.choice(DAYS))
            out.append(line)
            size += len(line.split())
        lines = [" ".join(out[i : i + 4]) for i in range(0, len(out), 4)]
        chance = rng.random()
        if chance < 1 / 16:
            lines.insert(rng.randint(0, len(lines)), rng.choice(problems))
        elif chance < 1 / 8:
            lines.insert(rng.randint(0, len(lines)), rng.choice(others))
        return "\n\n".join(lines)

    with (
        path.open("wb") as raw,
        zstandard.ZstdCompressor().stream_writer(raw) as packed,
        io.TextIOWrapper(packed, encoding="utf-8") as out,
    ):
        number = 0
        while number < count:
            sub, at = rng.choice(subs), now - rng.randint(0, 360 * 86400)
            post = f"p{number:07x}"
            size = min(int(rng.paretovariate(0.9)), 400, count - number)
            for place in range(size):
                record = {
                    "id": f"c{number:07x}" if place else post, "subreddit": sub, "created_utc": at + place * 60,
                    "author": f"writer_{rng.randint(0, count // 3)}", "score": rng.randint(0, 50),
                }  # fmt: skip
                # Most texts are short and a few are very long, as on Reddit.
                words = min(int(rng.lognormvariate(3.5 if place else 4.5, 0.8)), 1500)
                if place:
                    record |= {"body": body(words), "link_id": f"t3_{post}", "parent_id": f"t3_{post}"}
                else:
                    record |= {"title": body(4).split("\n")[0][:90], "selftext": body(words), "num_comments": size}
                out.write(json.dumps(record) + "\n")
                number += 1


def reader():
    """The simulated model, taught to find the demo sentences inside longer texts and to word each finding anew."""
    from rpf.llm.providers import LLMReply, rough_tokens
    from rpf.llm.simulated import KIND, SEVERITY, SimulatedAdapter, answers, demo_threads

    def key(text: str) -> str:
        return re.sub(r"\W+", " ", text.lower()).strip()

    known = {key(t["b"]): t for t in demo_threads() if t["l"] == "P"}
    placed: dict[str, str] = {}

    class Reader(SimulatedAdapter):
        def complete(self, model_id, model, request):
            answer = getattr(self, f"_{request.task}")(request.context, request.system)
            text = json.dumps(answer, ensure_ascii=False)
            size = rough_tokens(request.system + request.user + json.dumps(request.schema))
            return LLMReply(text, "stop", tokens_in=size, tokens_out=rough_tokens(text), cost=0.0)

        def _extract(self, context, _):
            labels, mentions = [], []
            for text in context["texts"]:
                hit = next((known[k] for k in map(key, text["text"].split("\n")) if k in known), None)
                labels.append({"i": text["i"], "label": "P" if hit else "X"})
                if not hit:
                    continue
                where = PLACES[zlib.crc32(text["text"].encode()) % len(PLACES)]
                statement = f"{hit['s'].rstrip('.')} at {where}."
                placed[statement] = hit["p"]
                mentions.append({
                    "i": text["i"], "kind": "problem", "fit": "core", "statement": statement, "quote": hit["quote"],
                    "holder": "self", "direct": not hit.get("i"), "who": hit.get("w", "nurses"), "situation": where,
                    "consequence": hit.get("c"), "cause": hit.get("k"), "solution": hit.get("o"),
                    "shortcoming": hit.get("x"), "emotion": hit.get("e", "neutral"),
                    "severity": [{"dim": SEVERITY[v[0]], "level": int(v[1])} for v in hit.get("v", "").split()],
                })  # fmt: skip
            return {"labels": labels, "mentions": mentions}

        @staticmethod
        def _bucket(statement, validate):
            return placed.get(statement, "")

        def _deep(self, context, _):
            name = self._titles().get(context["problem"]["title"], "double")
            source = answers()["problems"][name]
            ids = [e["id"] for e in context["evidence"]]
            return {
                "claims": [
                    {"section": s, "text": texts[1], "evidence": ids[i % len(ids) :: 5][:3], "kind": KIND[kind[0]]}
                    for i, (s, kind, _, *texts) in enumerate(source["claims"])
                ],
                "missing": [m[1] for m in source["missing"]],
            }

    return Reader()


class Memory(threading.Thread):
    """The highest memory use since the last question."""

    def __init__(self):
        super().__init__(daemon=True)
        self.highest = 0.0
        self.start()

    @staticmethod
    def now() -> float:
        try:
            return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
        except (OSError, ValueError, AttributeError):
            return 0.0

    def run(self) -> None:
        while True:
            self.highest = max(self.highest, self.now())
            time.sleep(0.02)

    def take(self) -> int:
        highest, self.highest = max(self.highest, self.now()), 0.0
        return round(highest)


def measure(count: int, depth: str, mode: str, language: str, folder: Path) -> dict:
    from rpf.cli import open_db
    from rpf.engine import Engine
    from rpf.importer import Importer
    from rpf.pipeline.estimate import available_texts, estimate, usage
    from rpf.settings import KeyStore, load_settings, save_settings
    from rpf.sources.datasets import dataset_path
    from rpf.sources.demo import demo_request

    source = folder / "material.jsonl.zst"
    write_material(source, count)
    memory, steps = Memory(), []
    result = {"texts": count, "depth": depth, "mode": mode, "file_mb": round(source.stat().st_size / 1e6)}
    with open_db() as app:
        settings = load_settings(app)
        settings.consents[settings.provider] = time.time()
        save_settings(app, settings)
        os.environ[KeyStore.env_name(settings.provider)] = "simulated"
        importer = Importer(app)
        memory.take()
        started = time.perf_counter()
        dataset_id = importer.start([(source, source.name)])
        importer.wait(dataset_id, 3600)
        steps.append(("import", time.perf_counter() - started, memory.take()))
        result["database_mb"] = round(dataset_path(dataset_id).stat().st_size / 1e6)

        demo = demo_request(mode, "en").model_dump()
        changes = {
            "source": "files",
            "datasets": [dataset_id],
            "depth": depth,
            "budget_usd": 1000,
            "language": language,
        }
        from rpf.models import AnalysisRequest, default_period

        start, end = default_period()
        request = AnalysisRequest.model_validate({**demo, **changes, "start": start, "end": end})
        # Before the start, as the user sees it. Afterwards it would rest on the averages of this very run.
        guess = estimate(app, settings, request, available_texts(request))
        result["estimate"] = {s["step"]: s["cost"] for s in guess["steps"]} | {"total": guess["cost"]}
        model = reader()
        engine = Engine(app, adapters=lambda s, k: lambda provider: model)
        run_id = engine.create(request)
        engine.start(run_id)
        seen, last = "", time.perf_counter()
        while engine.status(run_id) in ("queued", "running", "new"):
            state = json.loads(app.value("SELECT progress FROM runs WHERE id=?", (run_id,)) or "{}")
            if (step := state.get("step", "")) != seen:
                if seen:
                    steps.append((seen, time.perf_counter() - last, memory.take()))
                seen, last = step, time.perf_counter()
            time.sleep(0.02)
        steps.append((seen, time.perf_counter() - last, memory.take()))
        result["status"] = engine.status(run_id)
        report = engine.report(run_id)
        counts = report.method["counts"]
        result["counts"] = {k: counts.get(k) for k in ("kept", "scored", "read", "mentions", "problems")}
        result["steps"] = [{"step": s, "seconds": round(t, 1), "memory_mb": m} for s, t, m in steps]
        calls = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0})
        for row in usage(app, run_id)["steps"]:
            role = "bulk" if row["model"] == settings.model_ref("bulk").model_id else "strong"
            part = calls[row["step"]]
            price = settings.model_ref(role).model
            part["calls"] += row["calls"]
            part["tokens_in"] += row["tokens_in"]
            part["tokens_out"] += row["tokens_out"]
            each = (row["tokens_in"] / max(row["calls"], 1), row["tokens_out"] / max(row["calls"], 1))
            part["cost"] = round(part["cost"] + row["calls"] * price.cost(*map(round, each)), 4)
        result["calls"] = dict(calls)
        engine.close()
    return result


def show(result: dict) -> str:
    counts = result["counts"]
    lines = [
        f"{result['texts']:,} texts, {result['depth']}, {result['mode']}, {result['status']}. "
        f"File {result['file_mb']} MB, database {result['database_mb']} MB.",
        ", ".join(f"{name} {value:,}" for name, value in counts.items() if value is not None),
        f"{'step':<10}{'seconds':>9}{'memory MB':>11}",
        *(f"{s['step']:<10}{s['seconds']:>9.1f}{s['memory_mb']:>11}" for s in result["steps"]),
        f"{'total':<10}{sum(s['seconds'] for s in result['steps']):>9.1f}"
        f"{max(s['memory_mb'] for s in result['steps']):>11}",
        f"{'calls for':<10}{'calls':>7}{'tokens in':>11}{'tokens out':>12}{'USD':>9}{'estimate':>10}",
    ]
    for name, part in result["calls"].items():
        guess = result["estimate"].get(name, 0.0)
        lines.append(_row(name, part, guess))
    total = {k: sum(p[k] for p in result["calls"].values()) for k in ("calls", "tokens_in", "tokens_out", "cost")}
    return "\n".join([*lines, _row("total", total, result["estimate"]["total"])])


def _row(name: str, part: dict, guess: float) -> str:
    tokens = f"{part['tokens_in']:>11,}{part['tokens_out']:>12,}"
    return f"{name:<10}{part['calls']:>7}{tokens}{part['cost']:>9.3f}{guess:>10.3f}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--texts", type=int, default=10_000)
    parser.add_argument("--depth", choices=["quick", "standard", "deep"], default="standard")
    parser.add_argument("--mode", choices=["discover", "validate"], default="discover")
    parser.add_argument("--language", choices=["en", "all"], default="en", help="en uses the smaller sentence model")
    parser.add_argument("--json", type=Path, help="also save the result here")
    parser.add_argument("--folder", type=Path, help="keep the material and the databases in this new folder")
    args = parser.parse_args()
    # The sentence models are large, so the ones that are already downloaded are used.
    models = paths.private_dir(paths.home() / "models")
    if args.folder:
        args.folder.mkdir(parents=True)
    keep = contextlib.nullcontext(args.folder)
    with keep if args.folder else tempfile.TemporaryDirectory(prefix="rpf-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        os.environ[paths.HOME_ENV] = str(folder / "home")
        (paths.home() / "models").symlink_to(models, target_is_directory=True)
        result = measure(args.texts, args.depth, args.mode, args.language, folder)
    print(show(result))
    if args.json:
        args.json.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
