"""A stand-in for a language model that knows the answers to the made-up demo texts, and nothing else.

It makes the demo free and keyless, and lets the tests run the whole chain. It never calls anything and never
sees real data: a text that is not in the demo gets the label "other".
"""

from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from typing import Any

import yaml

from rpf.llm.gateway import ModelRef
from rpf.llm.providers import LLMReply, LLMRequest
from rpf.llm.registry import Model, Provider
from rpf.paths import resource
from rpf.text.clean import tidy

SEVERITY = {
    "t": "time", "m": "money", "p": "productivity", "h": "harm", "g": "goal", "f": "frustration",
    "r": "recurrence", "d": "duration", "n": "no_solution",
}  # fmt: skip
KIND = {"o": "observation", "i": "interpretation", "h": "hypothesis"}
ADJACENT = ("overtime", "slow")


def demo_ref() -> ModelRef:
    model = Model(name="Demo", price_in=0, price_out=0, context=1_000_000, max_out=100_000)
    provider = Provider(name="Demo", kind="simulated", bulk="demo", strong="demo", models={"demo": model})
    return ModelRef("demo", "demo", provider, model)


@lru_cache(maxsize=1)
def answers() -> dict[str, Any]:
    return yaml.safe_load(resource("demo/analysis.yaml").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def demo_threads() -> list[dict[str, Any]]:
    """All demo texts, flat and in order. Comments carry the index of their post in `post`."""
    out = []
    for thread in yaml.safe_load(resource("demo/threads.yaml").read_text(encoding="utf-8")):
        replies = thread.pop("re", [])
        post = len(out)
        for item in [thread, *replies]:
            quote = re.search(r"\{(.+?)\}", item.get("b", ""))
            out.append({
                **item, "sub": thread["sub"], "m": thread["m"], "post": post, "is_post": item is thread,
                "b": item.get("b", "").replace("{", "").replace("}", ""), "quote": quote.group(1) if quote else "",
            })  # fmt: skip
    return out


def _key(text: str) -> str:
    return re.sub(r"\W+", " ", tidy(text).lower()).strip()


@lru_cache(maxsize=1)
def _by_text() -> dict[str, dict[str, Any]]:
    return {_key(f"{t.get('t', '')}\n{t['b']}"): t for t in demo_threads()}


@lru_cache(maxsize=1)
def _by_statement() -> dict[str, dict[str, Any]]:
    return {t["s"]: t for t in demo_threads() if t.get("s")}


def _facet(text: dict[str, Any]) -> str:
    """Which form of the double documentation problem a text shows, for the validation demo."""
    facets = answers()["facets"]
    if text["by"] in facets["care"]["by"]:
        return "care"
    if text["l"] == "C" or (text["by"] in facets["paper"]["by"] and re.search(r"paper|papper", text["b"])):
        return "paper"
    return "systems"


class SimulatedAdapter:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()

    def close(self) -> None:
        pass

    def check_key(self) -> bool:
        return True

    def complete(self, model_id: str, model: Model, request: LLMRequest) -> LLMReply:
        self.calls[request.task] += 1
        answer = getattr(self, f"_{request.task}")(request.context, request.system)
        return LLMReply(json.dumps(answer, ensure_ascii=False), "stop", cost=0.0)

    @staticmethod
    def _plan(context: dict[str, Any], _: str) -> dict[str, Any]:
        request, plan = context["request"], answers()["plan"]
        at = 0 if request.report_language == "sv" else 1
        own = plan[request.mode]
        return {
            "title": own["title"][at], "interpretation": own["interpretation"][at],
            "area": plan["area"], "audience": plan["audience"],
            "purpose_profile": "general", "topic_phrases": plan["topic_phrases"],
            "problem_phrases": plan["problem_phrases"], "search_queries": plan["search_queries"],
            "subreddits": [
                {"name": name, "size": size, "why": why[at]} for name, (size, *why) in plan["subreddits"].items()
            ],
            "questions": [q[at] for q in own["questions"]], "exclude": plan["exclude"],
        }  # fmt: skip

    @staticmethod
    def _extract(context: dict[str, Any], system: str) -> dict[str, Any]:
        validate = "Investigate this problem" in system
        labels, mentions = [], []
        for text in context["texts"]:
            known = _by_text().get(_key(text["text"]))
            labels.append({"i": text["i"], "label": known["l"] if known else "X"})
            if not known or known["l"] not in ("P", "C"):
                continue
            problem = known["p"]
            fit = "core"
            if validate and problem != "double":
                fit = "adjacent" if problem in ADJACENT else "off"
            opposite = known["l"] == "C"
            mentions.append({
                "i": text["i"], "kind": "opposite" if opposite else "problem", "fit": fit, "statement": known["s"],
                "quote": known["quote"] or re.split(r"(?<=[.!?])\s", known["b"])[0], "holder": "self",
                "direct": not known.get("i"), "who": known.get("w"), "situation": None,
                "consequence": known.get("c"), "cause": known.get("k"), "solution": known.get("o"),
                "shortcoming": known.get("x"), "emotion": known.get("e", "neutral"),
                "severity": [{"dim": SEVERITY[v[0]], "level": int(v[1])} for v in known.get("v", "").split()],
            })  # fmt: skip
        return {"labels": labels, "mentions": mentions}

    @staticmethod
    def _bucket(statement: str, validate: bool) -> str:
        """The problem (or form of the problem) that a statement from the demo belongs to."""
        text = _by_statement().get(statement)
        if text is None:
            return ""
        return _facet(text) if validate and text["p"] == "double" else text["p"]

    def _group(self, context: dict[str, Any], system: str) -> dict[str, Any]:
        validate = "Investigate this problem" in system
        at = 0 if "in Swedish" in system else 1
        found: dict[str, list[str]] = {}
        unrelated = []
        for group in context["groups"]:
            keys = Counter(self._bucket(s, validate) for s in group["statements"])
            key = keys.most_common(1)[0][0]
            if key:
                found.setdefault(key, []).append(group["id"])
            else:
                unrelated.append(group["id"])
        texts = {**answers()["problems"], **answers()["facets"]}
        known = {p["title"]: p["id"] for p in context["known"]}
        return {
            "problems": [
                {
                    "existing": known.get(texts[key]["title"][at]), "title": texts[key]["title"][at],
                    "definition": texts[key]["definition"][at],
                    "kind": "adjacent" if validate and key in ADJACENT else "core", "groups": groups,
                }
                for key, groups in found.items()
            ],
            "unrelated": unrelated,
        }  # fmt: skip

    @staticmethod
    def _titles() -> dict[str, str]:
        texts = {**answers()["problems"], **answers()["facets"]}
        return {title: key for key, item in texts.items() for title in item["title"]}

    def _members(self, context: dict[str, Any], _: str) -> dict[str, Any]:
        titles = self._titles()
        checks = []
        for problem in context["problems"]:
            key = titles.get(problem["title"])
            if key is None:
                # A group that was named after one of its sentences, since the grouping had failed.
                checks.append({"problem": problem["id"], "wrong": []})
                continue
            validate = key in answers()["facets"]
            wrong = [n for n, s in problem["statements"] if self._bucket(s, validate) != key]
            checks.append({"problem": problem["id"], "wrong": wrong})
        return {"checks": checks}

    def _deep(self, context: dict[str, Any], _: str) -> dict[str, Any]:
        at = 0 if context["language"] == "sv" else 1
        key = self._titles().get(context["problem"]["title"], "double")
        key = key if key in answers()["problems"] else "double"
        source = answers()["problems"][key]
        evidence = {item["statement"]: item["id"] for item in context["evidence"]}
        by: dict[str, list[str | None]] = {}
        for statement, row in _by_statement().items():
            if row["p"] == key:
                by.setdefault(row["by"], []).append(evidence.get(statement))
        claims = []
        for section, kind, authors, *texts in source["claims"]:
            # A name stands for the writer's first text about the problem, and a name with a plus for all of them.
            cited = [by.get(a.rstrip("+"), [])[: None if a.endswith("+") else 1] for a in authors.split()]
            ids = [i for some in cited for i in some if i]
            if ids:
                claims.append({"section": section, "text": texts[at], "evidence": ids, "kind": KIND[kind[0]]})
        return {"claims": claims, "missing": [m[at] for m in source["missing"]]}

    @staticmethod
    def _partly() -> set[str]:
        rows = [c for p in answers()["problems"].values() for c in p["claims"]]
        rows += [c for part in answers()["overall"].values() for c in part["claims"]]
        return {text for row in rows if row[1].endswith("*") for text in row[3:]}

    def _support(self, context: dict[str, Any], _: str) -> dict[str, Any]:
        partly = self._partly()
        return {
            "verdicts": [
                {"n": c["n"], "verdict": "partly" if c["text"] in partly else "supported"} for c in context["claims"]
            ]
        }

    def _overall(self, context: dict[str, Any], _: str) -> dict[str, Any]:
        at = 0 if context["language"] == "sv" else 1
        titles = self._titles()
        whole = next((p["id"] for p in context["problems"] if p["kind"] == "main"), None)
        ids = {"main": whole} if whole else {}
        source = answers()["overall"]["validate" if ids else "discover"]
        for problem in context["problems"]:
            if key := titles.get(problem["title"]):
                ids.setdefault(key, problem["id"])
        out = []
        for section, kind, keys, *texts in source["claims"]:
            cited = [ids[k] for k in keys.split() if k in ids]
            if cited:
                out.append({"section": section, "text": texts[at], "evidence": cited, "kind": KIND[kind[0]]})
        replies = []
        for number, (level, keys, *texts) in enumerate(source["answers"][: len(context["questions"])], 1):
            level = {True: "yes", False: "no"}.get(level, level)
            cited = [ids[k] for k in keys.split() if k in ids]
            replies.append({"n": number, "answered": level, "text": texts[at], "evidence": cited})
        return {"claims": out, "answers": replies}
