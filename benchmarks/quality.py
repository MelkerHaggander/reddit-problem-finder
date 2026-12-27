"""How good are the free, local steps? Compares the chosen methods with simpler ones on texts with known answers.

    python benchmarks/quality.py detection
    python benchmarks/quality.py order
    python benchmarks/quality.py long
    python benchmarks/quality.py severity
    python benchmarks/quality.py sites
    python benchmarks/quality.py grouping banking77_train.csv

detection  Does a text describe a problem? 284 made-up texts from nine areas. Two areas were written after the word
           lists were finished and are only used for scoring, never for fitting.
order      Are the right texts read first? The same texts, short and joined to long posts, in one mixed pool.
long       Is the problem still there when a long post has been shortened? One problem hidden in posts of many texts.
severity   The severity formula against 30 examples that were judged before the formula was tuned.
sites      Does the adjustment between large and small sites come closer to the truth? Simulated, so the truth is known.
grouping   Real customer questions with known groups: Banking77 (PolyAI, CC BY 4.0). The file is not included. It is
           a CSV with the columns text and category.

The texts, labels and judgements are made up by the AI assistant that built the tool. No independent person has
checked them. They are in src/rpf/resources/benchmark and src/rpf/resources/demo, so you can correct them.

`rpf benchmark` measures the AI models, which costs a little. Nothing here does. The detection comparison also needs
`pip install fastembed`, for the models that were not chosen.
"""

from __future__ import annotations

import argparse
import csv
import random
import re
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np
import yaml

from rpf import paths
from rpf.embed import get_embedder, unit
from rpf.llm.simulated import answers
from rpf.pipeline.clean import TOPIC_WEIGHT, TopicWords
from rpf.pipeline.detect import SCORED_PER_READ, TEXT_CHARS, USUAL
from rpf.text.signals import Case, ProblemModel, ReadingOrder, Standard, features, load_cases, topic_score

BLIND = ("restaurants", "students")
MODELS = {"bge-small (English)": "sentence", "MiniLM (50 languages)": "sentence-multi"}
OTHERS = {
    "potion-base-8M": "minishlab/potion-base-8M",
    "potion-multilingual": "minishlab/potion-multilingual-128M",
    "bge-small, not compressed": "BAAI/bge-small-en-v1.5",
    "MiniLM, not compressed": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
}


class Other:
    """A model that is only compared and not used by the program. Needs `pip install fastembed`."""

    def __init__(self, name: str):
        from fastembed import TextEmbedding

        self.name = name
        self.model = TextEmbedding(name, cache_dir=str(paths.private_dir(paths.home() / "models")))

    def embed(self, texts: list[str]) -> np.ndarray:
        return unit(np.array(list(self.model.embed(texts, batch_size=32))))


def auc(score: np.ndarray, right: np.ndarray) -> float:
    """The chance that a problem gets a higher score than another text. 0.5 is a coin toss."""
    better = (score[right][:, None] > score[~right][None]).mean()
    return float(better + 0.5 * (score[right][:, None] == score[~right][None]).mean())


def recall(score: np.ndarray, right: np.ndarray, share: float) -> float:
    """Share of all problems found among the best scored texts."""
    first = np.argsort(-score, kind="stable")[: round(len(score) * share)]
    return float(right[first].sum() / right.sum())


# Detection ---------------------------------------------------------------------------------------------------


def nursing_texts() -> list[dict]:
    """The demo discussions, with their titles, in the shape the program sees them."""
    from rpf.llm.simulated import demo_threads

    threads = demo_threads()
    out = []
    for text in threads:
        out.append({
            "text": f"{text.get('t', '')}\n{text['b']}".strip(), "title": threads[text["post"]]["t"],
            "problem": text["l"] == "P", "indirect": bool(text.get("i")), "key": text.get("p"),
        })  # fmt: skip
    return out


def old_gate(texts: list[str]) -> dict[str, np.ndarray]:
    """Which texts the first version kept, step by step."""
    old = yaml.safe_load((Path(__file__).parent / "old_gate.yaml").read_text(encoding="utf-8"))
    groups = [(g["weight"], [re.compile(p, re.I) for p in g["patterns"]]) for g in old["classes"].values()]
    strong = [re.compile(p, re.I) for p in old["strong"]]

    def words(text: str) -> bool:
        hits = sum(weight * len(p.findall(text)) for weight, patterns in groups for p in patterns)
        return 100 * hits / max(len(text.split()), 1) >= 0.8 or any(p.search(text) for p in strong)

    model = Other("sentence-transformers/all-MiniLM-L6-v2")
    listed = np.array([words(t) for t in texts])
    alike = (model.embed(texts) @ model.embed(old["seeds"]).T).max(1) >= 0.45
    return {"word list": listed, "likeness to 20 sentences": alike, "both, as it was used": listed & alike}


def detection() -> None:
    cases, demo = load_cases(), nursing_texts()
    texts = [c.text for c in cases] + [d["text"] for d in demo]
    right = np.array([c.problem for c in cases] + [d["problem"] for d in demo])
    indirect = np.array([c.label == "P1" for c in cases] + [d["indirect"] for d in demo])
    print(f"{len(texts)} texts, {right.sum()} problems, {indirect.sum()} of them indirect\n")
    print("The first version's filter: texts it kept, and the share of the problems among them")
    print(f"  {'':<28}{'kept':>6}{'precision':>11}{'recall':>8}{'direct':>8}{'indirect':>10}")
    for name, kept in old_gate(texts).items():
        precise = f"{right[kept].mean():.2f}" if kept.any() else "none"
        print(f"  {name:<28}{kept.sum():>6}{precise:>11}{kept[right].mean():>8.2f}"
              f"{kept[right & ~indirect].mean():>8.2f}{kept[indirect].mean():>10.2f}")  # fmt: skip

    open_cases = tuple(c for c in cases if c.domain not in BLIND)
    areas = sorted({c.domain for c in open_cases})
    known = np.concatenate([[c.problem for c in open_cases if c.domain == a] for a in areas]).astype(bool)
    blind = [c for c in cases if c.domain in BLIND]
    truth, hidden = np.array([c.problem for c in blind]), np.array([c.label == "P1" for c in blind])
    some = hidden | ~truth
    print(
        f"\nThe new order: {len(open_cases)} open texts, one area at a time left out of the fitting, and {len(blind)}"
    )
    print(f"texts from two areas that were never used for fitting. {truth.sum()} of these are problems.")
    print(f"  {'':<34}{'AUC open':>10}{'AUC blind':>11}{'indirect':>10}{'found in best 50 %':>20}{'70 %':>6}")
    models = {"words only": None}
    models |= {f"{name} + words": Other(model) for name, model in OTHERS.items()}
    models |= {f"{name} + words": get_embedder(kind) for name, kind in MODELS.items()}
    for name, embedder in models.items():
        parts = [_score(embedder, [c for c in open_cases if c.domain != a], [c for c in open_cases if c.domain == a])
                 for a in areas]  # fmt: skip
        score = _score(embedder, list(open_cases), blind)
        used = "  chosen" if name.split(" + ")[0] in MODELS else ""
        print(f"  {name:<34}{auc(np.concatenate(parts), known):>10.3f}{auc(score, truth):>11.3f}"
              f"{auc(score[some], truth[some]):>10.3f}{recall(score, truth, 0.5):>20.2f}"
              f"{recall(score, truth, 0.7):>6.2f}{used}")  # fmt: skip


def _score(embedder, train: list[Case], test: list[Case]) -> np.ndarray:
    model = ProblemModel(embedder, tuple(train))
    rows = np.array([features(c.text) for c in test])
    return model.by_words(rows) if embedder is None else model.by_meaning(embedder.embed([c.text for c in test]), rows)


# Order -------------------------------------------------------------------------------------------------------


def long_posts(
    cases: tuple[Case, ...], demo: list[dict], count: int = 1500
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Posts of three to seven texts from one area. In three of ten posts, one part is a problem."""
    draw = random.Random(5)
    areas = {
        area: ([c.text for c in cases if c.domain == area and c.problem == bad] for bad in (True, False))
        for area in sorted({c.domain for c in cases})
    }
    areas = {area: tuple(parts) for area, parts in areas.items()}
    nurses = ([d["text"] for d in demo if d["problem"]], [d["text"] for d in demo if not d["problem"]])
    texts, nursing, problem = [], [], []
    for number in range(count):
        mine = number % 3 == 0
        problems, others = nurses if mine else areas[draw.choice(list(areas))]
        parts = draw.sample(others, min(draw.randint(2, 6), len(others)))
        if bad := draw.random() < 0.3:
            parts.insert(draw.randint(0, len(parts)), draw.choice(problems))
        texts.append("\n\n".join(parts))
        nursing.append(mine)
        problem.append(bad)
    return texts, np.array(nursing), np.array(problem)


def order() -> None:
    cases, demo = load_cases(), nursing_texts()
    double = [
        "nurses have to document the same information twice", "I write the same vitals on paper and in the computer",
        "entering the same data in several systems", "double charting", "samma uppgifter skrivs in i flera system",
    ]  # fmt: skip
    plan = answers()["plan"]
    whole = [*plan["problem_phrases"], *plan["topic_phrases"]]
    short = [d["text"] for d in demo] + [c.text for c in cases]
    titles = [d["title"] for d in demo] + [""] * len(cases)
    bad = np.array([d["problem"] for d in demo] + [False] * len(cases))
    twice = np.array([d["problem"] and d["key"] == "double" for d in demo] + [False] * len(cases))
    posts, nursing, problem = long_posts(cases, demo)
    print("Nursing is the area asked about and is never used for fitting. The last columns show how many of the wanted")
    print("texts are found when only the best 5, 10 or 20 % are read.")
    for name, kind in MODELS.items():
        embedder = get_embedder(kind)
        one = signals(embedder, short, titles, whole), signals(embedder, short, titles, double)
        joined = signals(embedder, posts, [""] * len(posts), whole)
        print(f"\n  {name:<34}{'':<28}{'AUC':>6}{'5 %':>7}{'10 %':>7}{'20 %':>7}")
        for title, found, mode, wanted in (
            (f"{len(short)} short texts, all problems", one[0], "discover", bad),
            (f"{len(short)} short texts, one problem", one[1], "validate", twice),
            (f"{len(posts)} long posts, all problems", joined, "discover", nursing & problem),
            (f"{nursing.sum()} long posts, only nursing", joined[nursing], "discover", problem[nursing]),
        ):
            for way, score in reading_orders(found, TOPIC_WEIGHT[mode]).items():
                shares = "".join(f"{recall(score, wanted, s):>7.2f}" for s in (0.05, 0.1, 0.2))
                print(f"  {title if way == 'words only' else '':<34}{way:<28}{auc(score, wanted):>6.3f}{shares}")


def signals(embedder, texts: list[str], titles: list[str], wish: list[str]) -> np.ndarray:
    """What rpf.pipeline.clean and rpf.pipeline.detect know about each text.

    Columns: problem by meaning, topic by meaning, topic by words, problem by words.
    """
    model, words, phrases = ProblemModel(embedder), TopicWords(wish, texts), embedder.embed(wish)
    best = [model.best_passage("", t) for t in texts]
    vectors = embedder.embed([passage for passage, _, _ in best])
    problem = model.by_meaning(vectors, np.array([row for _, row, _ in best]))
    about, named = topic_score(vectors, phrases), np.array([words(t) for t in texts])
    has = np.array([bool(t) for t in titles])
    if has.any():
        about = np.maximum(about, np.where(has, topic_score(embedder.embed(titles), phrases), -1))
        named = np.maximum(named, [0.7 * words(t) for t in titles])
    return np.c_[problem, about, named, [score for _, _, score in best]]


def reading_orders(found: np.ndarray, weight: float) -> dict[str, np.ndarray]:
    """The same signals put together in different ways."""
    by_words, by_meaning = found[:, [3, 2]], found[:, :2]
    prior = Standard(by_words)(by_words) @ [1 - weight, weight]
    drawn = np.random.default_rng(0).permutation(len(found))[:USUAL]
    both = ReadingOrder(found[drawn, :3], weight)(found[:, :3])
    out = {
        "words only": prior,
        "meaning only": Standard(by_meaning)(by_meaning) @ [1 - weight, weight],
        "words and meaning (used)": both,
    }
    if len(found) > 1000:
        # With much material, only the best by words are compared by meaning. Here: four times what 5 % holds.
        some = np.argsort(-prior, kind="stable")[: round(len(found) * 0.05) * SCORED_PER_READ]
        partly = prior - 1000
        partly[some] = both[some]
        out["  the same, best 20 % only"] = partly
    return out


# Long posts ------------------------------------------------------------------------------------------------


def long() -> None:
    demo = nursing_texts()
    calm = [c.text for c in load_cases() if not c.problem] + [d["text"] for d in demo if not d["problem"]]
    problems = [d["text"] for d in demo if d["problem"] and 30 < len(d["text"]) < 300]
    by_words, by_meaning = ProblemModel(), ProblemModel(get_embedder("sentence"))
    ways = {
        "1,800 characters, by words": (by_words, 1800),
        f"{TEXT_CHARS:,} characters, by words": (by_words, TEXT_CHARS),
        f"{TEXT_CHARS:,} characters, by meaning (used)": (by_meaning, TEXT_CHARS),
    }
    print("One problem among other texts in the same post. How often it is still there in what is sent to the model:")
    print(f"  {'post':>17}" + "".join(f"{way:>40}" for way in ways))
    for size, count in ((3000, 60), (6000, 60), (12000, 30)):
        draw, found = random.Random(size), Counter()
        for _ in range(count):
            parts: list[str] = []
            while sum(map(len, parts)) < size:
                parts.append(" ".join(draw.sample(calm, draw.randint(1, 4))))
            problem = draw.choice(problems)
            parts.insert(draw.randrange(len(parts) + 1), problem)
            for way, (model, room) in ways.items():
                sent = " ".join(model.shorten("\n\n".join(parts), room).split())
                found[way] += " ".join(problem.split())[:50] in sent
        print(f"  {size:>6,} characters" + "".join(f"{found[way] / count:>40.2f}" for way in ways))


# Severity ----------------------------------------------------------------------------------------------------


def severity() -> None:
    from scipy.stats import kendalltau, spearmanr

    from rpf.llm.simulated import SEVERITY
    from rpf.paths import resource
    from rpf.pipeline.rank import IMPACT, severity_word
    from rpf.pipeline.rank import severity as formula

    rows = yaml.safe_load(resource("benchmark/severity.yaml").read_text(encoding="utf-8"))
    people = [[{SEVERITY[p[0]]: int(p[1]) for p in person.split()} for person in r["people"]] for r in rows]
    judged = [r["judged"] for r in rows]
    methods: dict[str, Callable] = {
        "the formula": lambda ps: formula(ps)["score"],
        "highest stated impact": lambda ps: max((v for p in ps for k, v in p.items() if k in IMPACT), default=0),
        "sum of levels per person": lambda ps: np.mean([sum(p.values()) for p in ps]),
        "mean of all levels": lambda ps: np.mean([v for p in ps for v in p.values()]),
        "tone only (frustration)": lambda ps: np.mean([p.get("frustration", 0) for p in ps]),
    }
    print(f"{len(rows)} examples judged beforehand from 1 to 5\n  {'':<28}{'Spearman':>9}{'Kendall':>9}")
    for name, method in methods.items():
        scores = [method(p) for p in people]
        print(f"  {name:<28}{spearmanr(scores, judged)[0]:>9.3f}{kendalltau(scores, judged)[0]:>9.3f}")
    word = {1: "low", 2: "low", 3: "moderate", 4: "high", 5: "very_high"}
    same = sum(severity_word(formula(p)["score"]) == word[j] for p, j in zip(people, judged, strict=True))
    print(f"  The word in the report agrees with the judgement for {same} of {len(rows)}")


# Large and small sites ----------------------------------------------------------------------------------------


def sites() -> None:
    """Twelve problems that are more common on some sites than on others, and sites where more or fewer texts are read.
    The truth is how many people there would be if equally many texts were read on every site."""
    from rpf.pipeline.rank import balanced, frequency

    rng = np.random.default_rng(7)
    methods: dict[str, Callable] = {
        "people as counted": lambda found, read: float(found.sum()),
        "same rate, no caution": lambda found, read: read.sum() * (found / read).mean(),
        "the adjustment": lambda found, read: balanced(int(found.sum()), dict(enumerate(found)), dict(enumerate(read))),
    }
    print("Mean error of the frequency score (0 to 100), and pairs of problems in the right order")
    for sizes in ([300, 300, 300], [1200, 100], [2000, 300, 60, 25], [5000, 400, 40, 10, 5]):
        read = np.array(sizes)
        error: dict[str, list[float]] = {name: [] for name in methods}
        right: dict[str, list[float]] = {name: [] for name in methods}
        for _ in range(400):
            common = rng.gamma(1.2, 0.012, 12)
            share = common[:, None] * rng.gamma(2.0, 0.5, (12, len(read)))
            found = rng.poisson(share * read)
            seen = found.sum(1) > 0
            truth, found = (share.mean(1) * read.sum())[seen], found[seen]
            a, b = np.triu_indices(len(truth), 1)
            for name, method in methods.items():
                got = np.array([method(row, read) for row in found])
                off = [
                    abs(frequency(g, truth.max()) - frequency(t, truth.max())) for g, t in zip(got, truth, strict=True)
                ]
                error[name].append(float(np.mean(off)))
                right[name].append(float(((got[a] > got[b]) == (truth[a] > truth[b])).mean()))
        print(f"  Texts read on each site: {', '.join(map(str, sizes))}")
        for name in methods:
            print(f"    {name:<24}{np.mean(error[name]):>6.1f}{100 * np.mean(right[name]):>8.1f} %")


# Grouping ----------------------------------------------------------------------------------------------------


def grouping(path: Path) -> None:
    from rpf.pipeline import group

    with path.open(encoding="utf-8", newline="") as file:
        rows = [(r["text"], r["category"]) for r in csv.DictReader(file)]
    texts, truth = [t for t, _ in rows], np.array([c for _, c in rows])
    names = sorted(set(truth))

    def sample(seed: int) -> np.ndarray:
        """Groups of very different sizes, as in real material: a few large and many small."""
        rng = np.random.default_rng(seed)
        count, top = [(20, 60), (40, 60), (60, 40), (30, 120)][seed % 4]
        chosen = rng.choice(names, count, replace=False)
        sizes = np.clip((top / (np.arange(1, count + 1) ** 0.6)).astype(int), 4, top)
        parts = [np.flatnonzero(truth == c) for c in chosen]
        picked = [rng.choice(p, min(n, len(p)), replace=False) for p, n in zip(parts, sizes, strict=True)]
        return rng.permutation(np.concatenate(picked))

    samples = [sample(seed) for seed in range(8)]
    print(f"8 samples from {len(rows)} texts in {len(names)} groups\n  {'':<24}{'threshold':>10}{'precision':>10}"
          f"{'recall':>8}{'F1':>7}{'lowest F1':>11}{'groups per true group':>23}")  # fmt: skip
    tried = {"bge-small (English)": (0.2, 0.225, 0.25, 0.3), "MiniLM (50 languages)": (0.35, 0.4, 0.45)}
    for name, limits in tried.items():
        embedder = get_embedder(MODELS[name])
        vectors = {i: v for i, v in zip(*_unique(samples, texts, embedder), strict=True)}
        for limit in limits:
            marks, sizes = [], []
            for chosen in samples:
                found = group.cluster(np.array([vectors[i] for i in chosen]), limit)
                marks.append(pair_marks(found, truth[chosen]))
                sizes.append(len(set(found)) / len(set(truth[chosen])))
            p, r, f = np.mean(marks, axis=0)
            # Statements are always written in English, so the English model is used whatever the language.
            used = "  chosen" if MODELS[name] == "sentence" and limit == group.THRESHOLD else ""
            print(f"  {name:<24}{limit:>10}{p:>10.3f}{r:>8.3f}{f:>7.3f}{min(m[2] for m in marks):>11.3f}"
                  f"{np.mean(sizes):>23.2f}{used}")  # fmt: skip


def _unique(samples, texts, embedder):
    ids = sorted({int(i) for s in samples for i in s})
    return ids, embedder.embed([texts[i] for i in ids])


def pair_marks(found, truth) -> tuple[float, float, float]:
    """Of all pairs placed together, how many belong together, and the other way round."""

    def pairs(counts) -> int:
        return sum(n * (n - 1) // 2 for n in counts)

    both = pairs(Counter(zip(found, truth, strict=True)).values())
    p, r = both / max(pairs(Counter(found).values()), 1), both / pairs(Counter(truth).values())
    return p, r, 2 * p * r / (p + r) if p + r else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["detection", "order", "long", "severity", "sites", "grouping"])
    parser.add_argument("file", nargs="?", type=Path)
    args = parser.parse_args()
    if args.what == "grouping":
        if not args.file:
            sys.exit("grouping needs the path to the Banking77 CSV file")
        grouping(args.file)
    else:
        {"detection": detection, "order": order, "long": long, "severity": severity, "sites": sites}[args.what]()


if __name__ == "__main__":
    main()
