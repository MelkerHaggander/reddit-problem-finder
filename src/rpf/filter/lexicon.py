"""Filter cascade level 2 - problem-signal detection (lexicon + patterns, free).

Recall-oriented: keep everything that shows signs of a problem. The lexicon
(config/lexicon.yaml) has three signal classes with weights; the score is the
weighted hit density per 100 tokens. Strong patterns keep a row outright.
"""

from __future__ import annotations

import re
from pathlib import Path

import polars as pl
import structlog
import yaml

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()


class Lexicon:
    def __init__(self, classes: dict[str, tuple[float, list[re.Pattern]]], strong: list[re.Pattern]):
        self.classes = classes
        self.strong = strong

    @classmethod
    def load(cls, path: Path) -> "Lexicon":
        with path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        classes: dict[str, tuple[float, list[re.Pattern]]] = {}
        for name, spec in raw["classes"].items():
            patterns = [re.compile(p, re.IGNORECASE) for p in spec["patterns"]]
            classes[name] = (float(spec.get("weight", 1.0)), patterns)
        strong = [re.compile(p, re.IGNORECASE) for p in raw.get("strong", [])]
        return cls(classes, strong)

    def score(self, text: str) -> tuple[float, bool]:
        """Return (weighted hits per 100 tokens, strong_match)."""
        n_tokens = max(len(text.split()), 1)
        weighted_hits = 0.0
        for weight, patterns in self.classes.values():
            for pat in patterns:
                weighted_hits += weight * len(pat.findall(text))
        strong = any(p.search(text) for p in self.strong)
        return (100.0 * weighted_hits / n_tokens, strong)


def run_lexicon(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("filter_lexicon")
    require_input(cfg.structural_path, "filter-structural")
    df = pl.read_parquet(cfg.structural_path)
    rows_in = df.height
    lex = Lexicon.load(cfg.lexicon.path)

    texts = (
        df.select(
            (pl.col("title").fill_null("") + pl.lit("\n") + pl.col("body").fill_null(""))
            .str.strip_chars()
            .alias("text")
        )
        .get_column("text")
        .to_list()
    )
    scores: list[float] = []
    strongs: list[bool] = []
    for t in texts:
        s, st = lex.score(t)
        scores.append(s)
        strongs.append(st)

    df = df.with_columns(
        pl.Series("problem_signal_score", scores, dtype=pl.Float64),
        pl.Series("_strong", strongs, dtype=pl.Boolean),
    )
    keep = pl.col("problem_signal_score") >= cfg.lexicon.keep_threshold
    if cfg.lexicon.strong_match_keeps:
        keep = keep | pl.col("_strong")
    df = df.with_columns(keep.alias("is_problem_candidate"))

    kept = df.filter(pl.col("is_problem_candidate")).drop("_strong")
    cfg.candidates_path.parent.mkdir(parents=True, exist_ok=True)
    kept.sort("id").write_parquet(cfg.candidates_path)

    kept_pct = round(100 * kept.height / max(rows_in, 1), 1)
    manifest.step_finish(
        "filter_lexicon", rows_in=rows_in, rows_out=kept.height, kept_pct=kept_pct,
        strong_matches=int(sum(strongs)),
    )
    log.info("lexicon_done", rows_in=rows_in, rows_out=kept.height, kept_pct=kept_pct)
    # Spec guideline: expect to keep ~10-30%. Warn outside a generous band —
    # the thresholds are heuristics, not guarantees (spec section 16).
    if kept_pct > 50 or kept_pct < 2:
        log.warning("lexicon_kept_share_unusual", kept_pct=kept_pct,
                    note="Expected roughly 10-30%; consider tuning lexicon.keep_threshold.")
