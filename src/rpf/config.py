"""Pydantic configuration models + loading (step 0).

Everything marked [PARAMETER] in the build spec lives here and in
config/config.yaml. Architecture decisions marked [FAST] are code, not config.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class WindowConfig(BaseModel):
    """Collection time window [PARAMETER]."""

    start_date: date = date(2023, 1, 1)
    # "Still relevant" window used for trend/recency scoring.
    recency_months: int = 12


class NearDupConfig(BaseModel):
    enabled: bool = True
    # MinHash/LSH Jaccard threshold; pairs above are considered duplicates.
    threshold: float = 0.9
    num_perm: int = 64
    shingle_size: int = 3


class StructuralConfig(BaseModel):
    """Filter cascade level 1 [PARAMETER]s."""

    min_tokens: int = 8
    max_chars: int = 20_000
    drop_url_only: bool = True
    # Language detection is the slowest level-1 step. Set false for a corpus you
    # know is monolingual in `language` (e.g. all-English subreddits) to skip it
    # entirely — every row is then treated as the target language.
    detect_language: bool = True
    # Known bot accounts (checked pre-hashing, in normalize, since plaintext
    # authors do not exist after pseudonymization).
    bot_names: list[str] = Field(
        default_factory=lambda: [
            "AutoModerator",
            "VisualMod",
            "sneakpeekbot",
            "RemindMeBot",
            "B0tRank",
            "WikiSummarizerBot",
            "savevideo",
        ]
    )
    bot_name_regex: str = r"(?i)(bot|auto.?mod(erator)?)$"
    near_dup: NearDupConfig = NearDupConfig()
    # Language detection confidence floor (lingua). UNCERTAIN: not empirically
    # calibrated; 0.7 is a conservative default for short forum texts.
    lang_confidence: float = 0.7


class LexiconConfig(BaseModel):
    """Filter cascade level 2 [PARAMETER]s."""

    path: Path = Path("config/lexicon.yaml")
    # Keep rows with problem_signal_score >= threshold (hits per 100 tokens,
    # weighted). UNCERTAIN: recall-oriented default, calibrate on real data.
    keep_threshold: float = 0.8
    # Rows matching a "strong" pattern are kept regardless of score.
    strong_match_keeps: bool = True


class LLMBorderlineConfig(BaseModel):
    """Optional level-A LLM pass for borderline semantic cases."""

    enabled: bool = False
    batch_size: int = 50


class SemanticConfig(BaseModel):
    """Filter cascade level 3 [PARAMETER]s."""

    model_config = ConfigDict(protected_namespaces=())

    enabled: bool = True
    # ⚠ Pick a current MTEB-leading model at build/run time; MiniLM is a small,
    # fast, well-tested default good enough for V1 clustering.
    model_name: str = "sentence-transformers/all-MiniLM-L6-v2"
    seeds_path: Path = Path("config/seeds.yaml")
    # Max cosine similarity vs seed set required to keep a candidate.
    # UNCERTAIN: not empirically validated; calibrate against labeled samples.
    keep_threshold: float = 0.45
    # Band [borderline_low, keep_threshold) may go to level-A LLM if enabled.
    borderline_low: float = 0.35
    llm_borderline: LLMBorderlineConfig = LLMBorderlineConfig()
    embed_batch_size: int = 256


class PainWeights(BaseModel):
    """pain_score component weights w1..w5 [PARAMETER]."""

    w1_engagement: float = 0.25
    w2_emotional: float = 0.20
    w3_problem_signal: float = 0.25
    w4_specificity: float = 0.15
    w5_recency: float = 0.15


class ClusterConfig(BaseModel):
    """Step 4 clustering [PARAMETER]s."""

    use_umap: bool = True
    umap_n_components: int = 15
    umap_n_neighbors: int = 15
    min_cluster_size: int = 15
    min_samples: int | None = None
    # Representative quotes stored per cluster (closest to centroid AND
    # highest pain), spec suggests 10-30.
    representative_quotes: int = 20


class LLMModelConfig(BaseModel):
    provider: str  # "gemini" | "openai" | "anthropic"
    model: str
    # ⚠ Prices verified 2026-06-10; re-verify at run time. USD per 1M tokens.
    price_in_per_m: float
    price_out_per_m: float
    context_limit: int
    max_output_tokens: int = 2048


class LLMConfig(BaseModel):
    """Step 5 [PARAMETER]s + budget guard settings."""

    # Level A: cheap volume classification (borderline cases only).
    level_a: LLMModelConfig = LLMModelConfig(
        provider="gemini",
        model="gemini-2.5-flash-lite",
        price_in_per_m=0.10,
        price_out_per_m=0.40,
        context_limit=1_000_000,
        max_output_tokens=2048,
    )
    # Level B: capable synthesis on cluster summaries.
    # max_output_tokens must leave headroom for 2.5-pro thinking tokens on top
    # of the small JSON output, or responses come back empty (MAX_TOKENS).
    level_b: LLMModelConfig = LLMModelConfig(
        provider="gemini",
        model="gemini-2.5-pro",
        price_in_per_m=1.25,
        price_out_per_m=10.0,  # ⚠ verify; output price assumed, spec only gave input
        context_limit=1_000_000,
        max_output_tokens=4096,
    )
    # Transient-error resilience for provider calls (429 / 5xx / network).
    # Retried with exponential backoff before giving up on a cluster.
    api_max_retries: int = 5
    api_backoff_seconds: float = 2.0
    # Hard budget cap in USD per run [PARAMETER]. Calls that would exceed it
    # are blocked BEFORE being sent.
    budget_cap_usd: float = 5.0
    # Input per call must be <= context_limit * context_margin [PARAMETER].
    context_margin: float = 0.6
    # Token estimation heuristic (chars per token) used pre-call. UNCERTAIN:
    # ~4 chars/token holds for English; we also add a 10% safety factor.
    chars_per_token: float = 4.0
    token_safety_factor: float = 1.1
    temperature: float = 0.0
    max_retries: int = 2


class RankWeights(BaseModel):
    """final_score component weights a1..a5 [PARAMETER]."""

    a1_frequency: float = 0.30
    a2_severity: float = 0.30
    a3_trend: float = 0.15
    a4_breadth: float = 0.15
    a5_solvability: float = 0.10


class ReportConfig(BaseModel):
    # Spec requires >= 5 pseudonymized quotes per reported problem.
    min_quotes: int = 5
    quotes_in_report: int = 8
    max_problems: int = 50


class AppConfig(BaseModel):
    industry: str
    subreddits: list[str]
    language: str = "en"  # [PARAMETER] target analysis language
    seed: int = 42  # reproducibility: same input + seed => same ranking
    data_dir: Path = Path("data")

    window: WindowConfig = WindowConfig()
    structural: StructuralConfig = StructuralConfig()
    lexicon: LexiconConfig = LexiconConfig()
    semantic: SemanticConfig = SemanticConfig()
    pain_weights: PainWeights = PainWeights()
    cluster: ClusterConfig = ClusterConfig()
    llm: LLMConfig = LLMConfig()
    rank_weights: RankWeights = RankWeights()
    report: ReportConfig = ReportConfig()

    @field_validator("subreddits")
    @classmethod
    def _non_empty_subreddits(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("subreddits must not be empty")
        return [s.removeprefix("r/").strip() for s in v]

    @model_validator(mode="after")
    def _validate_thresholds(self) -> "AppConfig":
        if not (0 < self.llm.context_margin <= 1):
            raise ValueError("llm.context_margin must be in (0, 1]")
        if self.llm.budget_cap_usd <= 0:
            raise ValueError("llm.budget_cap_usd must be > 0")
        if self.semantic.borderline_low > self.semantic.keep_threshold:
            raise ValueError("semantic.borderline_low must be <= keep_threshold")
        if self.report.min_quotes < 5:
            raise ValueError("report.min_quotes must be >= 5 (spec section 1.5)")
        return self

    # --- Derived paths (stable stage outputs between pipeline steps) ---
    @property
    def dumps_dir(self) -> Path:
        return self.data_dir / "raw" / "dumps"

    @property
    def raw_parquet_dir(self) -> Path:
        return self.data_dir / "interim" / "raw"

    @property
    def canonical_path(self) -> Path:
        return self.data_dir / "interim" / "canonical.parquet"

    @property
    def structural_path(self) -> Path:
        return self.data_dir / "interim" / "structural.parquet"

    @property
    def candidates_path(self) -> Path:
        return self.data_dir / "interim" / "candidates.parquet"

    @property
    def semantic_path(self) -> Path:
        return self.data_dir / "interim" / "semantic.parquet"

    @property
    def scored_path(self) -> Path:
        return self.data_dir / "interim" / "scored.parquet"

    @property
    def embeddings_path(self) -> Path:
        return self.data_dir / "interim" / "embeddings.npy"

    @property
    def embedding_ids_path(self) -> Path:
        return self.data_dir / "interim" / "embedding_ids.parquet"

    # Embeddings for ALL lexicon candidates (cached so that re-tuning the
    # semantic keep_threshold does not require re-embedding).
    @property
    def candidate_embeddings_path(self) -> Path:
        return self.data_dir / "interim" / "candidate_embeddings.npy"

    @property
    def candidate_embedding_ids_path(self) -> Path:
        return self.data_dir / "interim" / "candidate_embedding_ids.parquet"

    @property
    def clusters_path(self) -> Path:
        return self.data_dir / "interim" / "clusters.parquet"

    @property
    def cluster_months_path(self) -> Path:
        return self.data_dir / "interim" / "cluster_months.parquet"

    @property
    def quotes_path(self) -> Path:
        return self.data_dir / "interim" / "cluster_quotes.parquet"

    @property
    def synthesis_path(self) -> Path:
        return self.data_dir / "interim" / "synthesis.parquet"

    @property
    def ranked_path(self) -> Path:
        return self.data_dir / "output" / "ranked_problems.parquet"

    @property
    def report_md_path(self) -> Path:
        return self.data_dir / "output" / "report.md"

    @property
    def problems_json_path(self) -> Path:
        return self.data_dir / "output" / "problems.json"

    @property
    def manifest_path(self) -> Path:
        return self.data_dir / "run_manifest.json"

    @property
    def salt_file(self) -> Path:
        return self.data_dir / "secrets" / "author_salt.txt"


def load_config(path: str | Path = "config/config.yaml") -> AppConfig:
    """Load + validate config. Invalid config aborts the run (step 0 AK)."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"Config file not found: {p}. Copy config/config.example.yaml "
            f"to {p} and fill in your industry + subreddits."
        )
    with p.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"Config file {p} is empty or not a mapping")
    return AppConfig.model_validate(raw)
