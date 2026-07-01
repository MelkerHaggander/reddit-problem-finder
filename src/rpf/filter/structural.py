"""Filter cascade level 1 - structural cleaning (free, rules only).

Removes: deleted/removed bodies, empty and link-/image-only posts, too-short
and extreme-length posts, non-target languages, exact + near duplicates.
(Bot accounts are removed in normalize, pre-hashing — see normalize.py.)

Every sub-step's reduction is logged (step 3 AK).
"""

from __future__ import annotations

import hashlib
import re

import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()

_URL_RE = re.compile(r"https?://\S+")
_DELETED_BODIES = {"[deleted]", "[removed]", "[deleted by user]"}

# Tiny English stopword set for the fallback language heuristic (used only if
# lingua is not installed). UNCERTAIN: crude; install the `lang` extra for
# real detection.
_EN_STOPWORDS = {
    "the", "and", "to", "of", "a", "i", "is", "it", "in", "that", "for",
    "you", "my", "with", "this", "have", "but", "not", "are", "was", "on",
}


def _combined_text() -> pl.Expr:
    return (
        pl.col("title").fill_null("").str.strip_chars() + pl.lit("\n") + pl.col("body").fill_null("")
    ).str.strip_chars()


def _detect_lang_lingua(texts: list[str], confidence: float, target: str) -> list[str | None]:
    from lingua import Language, LanguageDetectorBuilder

    langs = [
        Language.ENGLISH, Language.SWEDISH, Language.GERMAN, Language.FRENCH,
        Language.SPANISH, Language.PORTUGUESE, Language.DUTCH, Language.ITALIAN,
    ]
    detector = LanguageDetectorBuilder.from_languages(*langs).build()
    # Parallel batch detection — multi-core, deterministic, ~Nx faster than the
    # previous per-text loop (the slowest level-1 step on millions of rows).
    samples = [t[:300] for t in texts]
    results = detector.compute_language_confidence_values_in_parallel(samples)
    out: list[str | None] = []
    for values in results:
        if not values:
            out.append(None)
            continue
        best = values[0]
        code = best.language.iso_code_639_1.name.lower()
        out.append(code if best.value >= confidence else None)
    return out


def _detect_lang_fallback(texts: list[str]) -> list[str | None]:
    """Crude stopword-share heuristic for English. Only used without lingua."""
    out: list[str | None] = []
    for t in texts:
        words = re.findall(r"[a-z']+", t[:300].lower())
        if not words:
            out.append(None)
            continue
        share = sum(w in _EN_STOPWORDS for w in words) / len(words)
        out.append("en" if share >= 0.12 else None)
    return out


def detect_languages(texts: list[str], cfg: AppConfig) -> list[str | None]:
    try:
        return _detect_lang_lingua(texts, cfg.structural.lang_confidence, cfg.language)
    except ImportError:
        log.warning(
            "lingua_not_installed",
            note="Falling back to crude stopword heuristic. pip install .[lang] for accuracy.",
        )
        return _detect_lang_fallback(texts)


def _near_dup_ids(df: pl.DataFrame, cfg: AppConfig) -> set[str]:
    """MinHash/LSH near-duplicate detection. Returns ids to DROP (keeps first)."""
    from datasketch import MinHash, MinHashLSH

    nd = cfg.structural.near_dup
    lsh = MinHashLSH(threshold=nd.threshold, num_perm=nd.num_perm)
    drop: set[str] = set()
    for row in df.select("id", "text").iter_rows():
        rid, text = row
        words = text.lower().split()
        shingles = {
            " ".join(words[i : i + nd.shingle_size])
            for i in range(max(1, len(words) - nd.shingle_size + 1))
        }
        mh = MinHash(num_perm=nd.num_perm)
        for sh in shingles:
            mh.update(sh.encode("utf-8"))
        if lsh.query(mh):
            drop.add(rid)
        else:
            lsh.insert(rid, mh)
    return drop


def run_structural(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("filter_structural")
    require_input(cfg.canonical_path, "normalize")
    df = pl.read_parquet(cfg.canonical_path)
    rows_in = df.height
    reductions: dict[str, int] = {}

    def track(name: str, new_df: pl.DataFrame, old_height: int) -> pl.DataFrame:
        reductions[name] = old_height - new_df.height
        log.info("structural_substep", substep=name, dropped=old_height - new_df.height,
                 remaining=new_df.height)
        return new_df

    df = df.with_columns(_combined_text().alias("text"))

    # 1. deleted/removed + empty
    h = df.height
    df = track(
        "deleted_empty",
        df.filter(
            ~pl.col("body").str.strip_chars().str.to_lowercase().is_in(list(_DELETED_BODIES))
            & (pl.col("text").str.len_chars() > 0)
        ),
        h,
    )

    # 2. link-/image-only (text without URLs is empty)
    if cfg.structural.drop_url_only:
        h = df.height
        df = track(
            "url_only",
            df.filter(
                pl.col("text").str.replace_all(_URL_RE.pattern, "").str.strip_chars().str.len_chars()
                > 0
            ),
            h,
        )

    # 3. length: too short / extreme outliers
    h = df.height
    df = df.with_columns(pl.col("text").str.split(" ").list.len().alias("n_tokens"))
    df = track(
        "length",
        df.filter(
            (pl.col("n_tokens") >= cfg.structural.min_tokens)
            & (pl.col("text").str.len_chars() <= cfg.structural.max_chars)
        ),
        h,
    )

    # 4. language filter (keep target language)
    if cfg.structural.detect_language:
        h = df.height
        langs = detect_languages(df.get_column("text").to_list(), cfg)
        df = df.with_columns(pl.Series("lang", langs, dtype=pl.Utf8))
        df = track("language", df.filter(pl.col("lang") == cfg.language), h)
    else:
        # Monolingual corpus: skip detection, tag everything as the target lang.
        log.info("structural_language_detection_skipped", language=cfg.language)
        df = df.with_columns(pl.lit(cfg.language, dtype=pl.Utf8).alias("lang"))
        reductions["language"] = 0

    # 5. exact dedup (normalized text hash; keep highest score)
    h = df.height
    df = df.with_columns(
        pl.col("text")
        .str.to_lowercase()
        .str.replace_all(r"\s+", " ")
        .map_elements(lambda t: hashlib.sha256(t.encode()).hexdigest(), return_dtype=pl.Utf8)
        .alias("_text_hash")
    )
    # Deterministic survivor choice: highest score wins, id breaks ties, and
    # maintain_order keeps the frame order stable (unordered unique() made
    # near-dup survivor selection nondeterministic run-to-run).
    df = track(
        "exact_dup",
        df.sort(["score", "id"], descending=[True, False])
        .unique(subset="_text_hash", keep="first", maintain_order=True)
        .drop("_text_hash"),
        h,
    )

    # 6. near-dup (MinHash/LSH); df is sorted score desc, so the kept member
    # of each near-dup pair is deterministically the highest-engagement one.
    if cfg.structural.near_dup.enabled:
        h = df.height
        drop_ids = _near_dup_ids(df, cfg)
        df = track("near_dup", df.filter(~pl.col("id").is_in(list(drop_ids))), h)

    df = df.drop("text", "n_tokens", strict=False)
    cfg.structural_path.parent.mkdir(parents=True, exist_ok=True)
    df = df.sort("id")  # deterministic output order
    df.write_parquet(cfg.structural_path)
    manifest.step_finish("filter_structural", rows_in=rows_in, rows_out=df.height,
                         reductions=reductions)
    log.info("structural_done", rows_in=rows_in, rows_out=df.height,
             kept_pct=round(100 * df.height / max(rows_in, 1), 1))
