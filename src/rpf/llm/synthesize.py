"""Step 5 - LLM synthesis ON CLUSTER REPRESENTATIVES (never raw data) [FAST].

Per cluster, the level-B model receives frequency, pain stats, subreddit
spread and representative quotes, and must return strict JSON (spec 9.2).
Invalid JSON is retried with the validation error appended; persistent
failures are recorded and skipped, never silently invented.

Dry run: with RPF_KILL_SWITCH=1 every cluster gets an explicitly marked
placeholder (dry_run=true, problem_name="[DRY RUN] ...") so steps 6-7 can be
exercised without cost. Placeholders are clearly labeled — no fabricated
analysis is presented as real (spec rule 5).
"""

from __future__ import annotations

import json

import polars as pl
import structlog
from pydantic import BaseModel, Field, ValidationError

from rpf.config import AppConfig
from rpf.llm.client import (
    BudgetExceededError,
    EmptyResponseError,
    LLMClient,
    estimate_tokens,
    kill_switch_on,
)
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()

SYSTEM_PROMPT = """You analyze clusters of forum posts to identify recurring, painful problems.

You receive ONE cluster: statistics plus representative quotes (pseudonymized).
Respond with STRICT JSON, exactly these fields:
{
  "problem_name": "short plain-language name",
  "description": "what the problem is",
  "severity_rationale": "why it is painful, grounded ONLY in the quotes",
  "who": "self-disclosed segment/context from the quotes, or 'unknown'",
  "why_root_cause": "likely root cause + what users have tried",
  "merge_with_cluster_ids": [],
  "solvable_by_software": "yes|no|partly: short justification",
  "confidence": "high|medium|low"
}

Rules:
- NEVER invent context that is not present in the quotes. Demographics are
  unknowable here; "who" must come from self-disclosed statements only.
- If the evidence is weak or the cluster is incoherent, set confidence to "low".
- merge_with_cluster_ids: list other cluster ids from the provided context
  batch that describe the SAME underlying problem, else [].
- Output the JSON object only, no markdown."""


class ClusterSynthesis(BaseModel):
    problem_name: str
    description: str
    severity_rationale: str
    who: str = "unknown"
    why_root_cause: str
    merge_with_cluster_ids: list[int] = Field(default_factory=list)
    solvable_by_software: str
    confidence: str

    @property
    def solvability_value(self) -> float:
        s = self.solvable_by_software.lower()
        if s.startswith("yes") or s.startswith("ja"):
            return 1.0
        if s.startswith("part") or s.startswith("delvis"):
            return 0.5
        return 0.0


def build_cluster_summary(
    cid: int, meta_row: dict, quotes: list[dict], known_cluster_ids: list[int]
) -> str:
    lines = [
        f"CLUSTER {cid}",
        f"- posts in cluster (frequency): {meta_row['size']}",
        f"- pain score median: {meta_row['pain_median']:.3f}, p90: {meta_row['pain_p90']:.3f}",
        f"- subreddits: {', '.join(meta_row['subreddits'])} ({meta_row['n_subreddits']} distinct)",
        f"- unique authors: {meta_row['n_unique_authors']}",
        f"- other cluster ids in this run (for merge suggestions): {known_cluster_ids}",
        "",
        "REPRESENTATIVE QUOTES (pseudonymized):",
    ]
    for q in quotes:
        lines.append(f"[r/{q['subreddit']}] {q['quote']}")
        lines.append("---")
    return "\n".join(lines)


def _shrink_quotes(quotes: list[dict], factor: float = 0.7) -> list[dict]:
    """Drop trailing quotes to fit the context guarantee (spec 7.6)."""
    n = max(3, int(len(quotes) * factor))
    return quotes[:n]


def _dry_placeholder(cid: int) -> dict:
    return {
        "cluster_id": cid,
        "dry_run": True,
        "problem_name": f"[DRY RUN] cluster {cid} (no LLM analysis)",
        "description": "[DRY RUN] placeholder - pipeline exercised without LLM cost",
        "severity_rationale": "[DRY RUN]",
        "who": "unknown",
        "why_root_cause": "[DRY RUN]",
        "merge_with_cluster_ids": json.dumps([]),
        "solvable_by_software": "no: dry run",
        "solvability_value": 0.0,
        "confidence": "low",
    }


def _load_resume(cfg: AppConfig, cluster_ids: list[int]) -> dict[int, dict]:
    """Already-synthesized (non-dry) clusters from a previous run, for resume.

    Lets a budget/transient abort be re-run cheaply: completed clusters are
    skipped instead of paid for again.
    """
    if not cfg.synthesis_path.exists():
        return {}
    valid = set(cluster_ids)
    prev = pl.read_parquet(cfg.synthesis_path).filter(~pl.col("dry_run"))
    done = {r["cluster_id"]: r for r in prev.to_dicts() if r["cluster_id"] in valid}
    if done:
        log.info("synthesis_resume", completed=len(done), total=len(cluster_ids))
    return done


def run_synthesize(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("synthesize")
    require_input(cfg.clusters_path, "cluster")
    require_input(cfg.quotes_path, "cluster")
    meta = pl.read_parquet(cfg.clusters_path)
    quotes_df = pl.read_parquet(cfg.quotes_path)
    cluster_ids = meta.get_column("cluster_id").to_list()

    client = LLMClient(cfg.llm, cfg.llm.level_b, "B", manifest, cfg.manifest_path)
    context_token_budget = int(cfg.llm.level_b.context_limit * cfg.llm.context_margin)

    dry = kill_switch_on()
    if dry:
        log.warning("synthesize_dry_run", note="RPF_KILL_SWITCH set; writing marked placeholders.")

    done = {} if dry else _load_resume(cfg, cluster_ids)
    results: list[dict] = list(done.values())
    failures = 0
    aborted: str | None = None

    try:
        for cid in cluster_ids:
            if cid in done:
                continue
            meta_row = meta.filter(pl.col("cluster_id") == cid).to_dicts()[0]
            quotes = quotes_df.filter(pl.col("cluster_id") == cid).sort("rank").to_dicts()

            if dry:
                results.append(_dry_placeholder(cid))
                continue

            # Token-budget guarantee (spec 7.6): shrink quotes until the prompt fits.
            summary = build_cluster_summary(cid, meta_row, quotes, cluster_ids)
            while (
                estimate_tokens(SYSTEM_PROMPT + summary, cfg.llm.chars_per_token,
                                cfg.llm.token_safety_factor) > context_token_budget
                and len(quotes) > 3
            ):
                quotes = _shrink_quotes(quotes)
                summary = build_cluster_summary(cid, meta_row, quotes, cluster_ids)

            parsed: ClusterSynthesis | None = None
            user_msg = summary
            for attempt in range(cfg.llm.max_retries + 1):
                try:
                    data = client.generate_json(SYSTEM_PROMPT, user_msg, purpose=f"synthesis_c{cid}")
                    parsed = ClusterSynthesis.model_validate(data)
                    break
                except (ValidationError, json.JSONDecodeError, ValueError, EmptyResponseError) as e:
                    log.warning("synthesis_invalid_json", cluster=cid, attempt=attempt, error=str(e))
                    user_msg = (
                        summary
                        + "\n\nYour previous response was invalid JSON for the required schema: "
                        + str(e)[:500]
                        + "\nRespond again with ONLY the valid JSON object."
                    )
            if parsed is None:
                failures += 1
                log.error("synthesis_failed_cluster", cluster=cid)
                continue

            results.append(
                {
                    "cluster_id": cid,
                    "dry_run": False,
                    "problem_name": parsed.problem_name,
                    "description": parsed.description,
                    "severity_rationale": parsed.severity_rationale,
                    "who": parsed.who,
                    "why_root_cause": parsed.why_root_cause,
                    "merge_with_cluster_ids": json.dumps(parsed.merge_with_cluster_ids),
                    "solvable_by_software": parsed.solvable_by_software,
                    "solvability_value": parsed.solvability_value,
                    "confidence": parsed.confidence,
                }
            )
    except BudgetExceededError as e:
        aborted = "budget_cap"
        log.error("synthesis_aborted", reason="budget_cap", completed=len(results), error=str(e))
    except Exception as e:  # noqa: BLE001 - persist progress before surfacing
        aborted = "error"
        log.error("synthesis_aborted", reason="error", completed=len(results), error=repr(e))

    # Persist whatever completed, so an abort is resumable and nothing is lost.
    if results:
        _write_results(cfg, results)
    manifest.step_finish(
        "synthesize", rows_in=len(cluster_ids), rows_out=len(results),
        failures=failures, dry_run=dry, aborted=aborted, llm_cost_usd=manifest.llm_cost_usd,
    )
    manifest.save(cfg.manifest_path)

    if aborted:
        raise RuntimeError(
            f"Synthesis aborted ({aborted}) after {len(results)}/{len(cluster_ids)} clusters. "
            f"Completed work was saved to {cfg.synthesis_path}; fix the cause "
            "(e.g. raise llm.budget_cap_usd) and re-run `rpf synthesize` to resume."
        )
    if not results:
        raise RuntimeError("Synthesis produced no results; cannot rank.")
    log.info("synthesize_done", clusters=len(results), failures=failures,
             cost_usd=manifest.llm_cost_usd, dry_run=dry)


def _write_results(cfg: AppConfig, results: list[dict]) -> None:
    cfg.synthesis_path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(results).write_parquet(cfg.synthesis_path)
