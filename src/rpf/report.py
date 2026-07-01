"""Step 7 - Report: report.md + problems.json (spec section 14).

Per problem: rank, name, description, frequency, severity, trend, segment
(who), root cause (why), solvability, >=5 pseudonymized quotes, source
subreddits. Problems that cannot show min_quotes quotes are excluded and
logged (spec success criterion 3).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import polars as pl
import structlog

from rpf.config import AppConfig
from rpf.manifest import RunManifest
from rpf.stages import require_input

log = structlog.get_logger()

DISCLAIMER = """\
> **Method note / assumptions.** Frequency in forum text is a proxy for how
> widespread a problem is (forum users are not the whole market); engagement +
> emotional intensity is a proxy for pain. This report is a qualified
> hypothesis ranking for discovery and prioritization — not proof of market
> demand or willingness to pay. "Who" is based solely on self-disclosed
> context in quotes, never inferred demographics. All quotes are pseudonymized.
"""


def run_report(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.step_start("report")
    require_input(cfg.ranked_path, "rank")
    ranked = pl.read_parquet(cfg.ranked_path)
    quotes = pl.read_parquet(cfg.quotes_path)

    problems: list[dict] = []
    excluded = 0
    for row in ranked.head(cfg.report.max_problems).iter_rows(named=True):
        members = json.loads(row["member_cluster_ids"])
        q = (
            quotes.filter(pl.col("cluster_id").is_in(members))
            .sort(["rank", "cluster_id"])
            .head(max(cfg.report.quotes_in_report, cfg.report.min_quotes))
        )
        if q.height < cfg.report.min_quotes:
            excluded += 1
            log.warning(
                "report_problem_excluded_too_few_quotes",
                problem=row["problem_name"], quotes=q.height, required=cfg.report.min_quotes,
            )
            continue
        problems.append(
            {
                "rank": len(problems) + 1,
                "problem_id": row["problem_id"],
                "problem_name": row["problem_name"],
                "description": row["description"],
                "frequency": int(row["frequency"]),
                "severity_score": round(row["severity"], 4),
                "severity_rationale": row["severity_rationale"],
                "trend": row["trend"],
                "who": row["who"],
                "why_root_cause": row["why_root_cause"],
                "solvable_by_software": row["solvable_by_software"],
                "confidence": row["confidence"],
                "final_score": round(row["final_score"], 4),
                "subreddits": json.loads(row["subreddits"]),
                "dry_run": row["dry_run"],
                "quotes": [
                    {"subreddit": r["subreddit"], "quote": r["quote"]}
                    for r in q.iter_rows(named=True)
                ],
            }
        )

    if not problems:
        raise RuntimeError(
            "No problems satisfied the report requirements "
            f"(>= {cfg.report.min_quotes} quotes). Check cluster sizes."
        )

    dry = any(p["dry_run"] for p in problems)

    # --- problems.json (machine-readable) ---
    payload = {
        "industry": cfg.industry,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": manifest.run_id,
        "seed": cfg.seed,
        "llm_cost_usd": manifest.llm_cost_usd,
        "dry_run": dry,
        "problems": problems,
    }
    cfg.problems_json_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.problems_json_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # --- report.md (human-readable) ---
    lines = [
        f"# Problem Report - {cfg.industry}",
        "",
        f"Run `{manifest.run_id}` | generated {payload['generated_at'][:16]}Z | "
        f"LLM cost ${manifest.llm_cost_usd:.4f} (cap ${cfg.llm.budget_cap_usd:.2f}) | seed {cfg.seed}",
        "",
    ]
    if dry:
        lines += [
            "> ⚠ **DRY RUN** - LLM synthesis was skipped (kill switch). Problem names",
            "> and descriptions are placeholders, NOT real analysis.",
            "",
        ]
    lines += [DISCLAIMER, ""]

    for p in problems:
        lines += [
            f"## {p['rank']}. {p['problem_name']}",
            "",
            f"**Score {p['final_score']}** | frequency {p['frequency']} posts | "
            f"severity {p['severity_score']} | trend {p['trend']} | confidence {p['confidence']}",
            "",
            f"{p['description']}",
            "",
            f"- **Who (self-disclosed):** {p['who']}",
            f"- **Why / root cause:** {p['why_root_cause']}",
            f"- **Why painful:** {p['severity_rationale']}",
            f"- **Solvable by software:** {p['solvable_by_software']}",
            f"- **Source subreddits:** {', '.join('r/' + s for s in p['subreddits'])}",
            "",
            "**Representative quotes (pseudonymized):**",
            "",
        ]
        for q in p["quotes"]:
            snippet = q["quote"][:400].replace("\n", " ")
            lines.append(f"> [r/{q['subreddit']}] {snippet}")
            lines.append(">")
        lines.append("")

    cfg.report_md_path.write_text("\n".join(lines), encoding="utf-8")
    manifest.step_finish("report", rows_in=ranked.height, rows_out=len(problems),
                         excluded_too_few_quotes=excluded)
    log.info("report_done", problems=len(problems), excluded=excluded,
             report=str(cfg.report_md_path), json=str(cfg.problems_json_path))
