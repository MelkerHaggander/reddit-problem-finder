"""Typer CLI: one command per pipeline step + run-all (spec section 3.2).

Usage:
    rpf init            # validate config, create run manifest
    rpf ingest          # step 1
    rpf normalize       # step 2
    rpf filter-structural / filter-lexicon / filter-semantic   # step 3
    rpf score           # step 4a
    rpf cluster         # step 4b
    rpf synthesize      # step 5 (set RPF_KILL_SWITCH=1 for a free dry run)
    rpf rank            # step 6
    rpf report          # step 7
    rpf run-all         # everything in order
    rpf status          # manifest summary
    rpf sql "SELECT..." # ad-hoc DuckDB SQL over the parquet stages
"""

from __future__ import annotations

import random

import numpy as np
import structlog
import typer

from rpf.config import AppConfig, load_config
from rpf.logging_setup import setup_logging
from rpf.manifest import RunManifest

app = typer.Typer(add_completion=False, pretty_exceptions_show_locals=False)
log = structlog.get_logger()

CONFIG_OPT = typer.Option("config/config.yaml", "--config", "-c", help="Path to config YAML")


def _setup(config_path: str) -> tuple[AppConfig, RunManifest]:
    cfg = load_config(config_path)  # invalid config aborts here (step 0 AK)
    setup_logging(cfg.data_dir)
    random.seed(cfg.seed)
    np.random.seed(cfg.seed)
    manifest = RunManifest.load_or_create(
        cfg.manifest_path, cfg.model_dump(mode="json"), cfg.seed, cfg.industry
    )
    return cfg, manifest


def _finish(cfg: AppConfig, manifest: RunManifest) -> None:
    manifest.save(cfg.manifest_path)


@app.command()
def init(config: str = CONFIG_OPT) -> None:
    """Validate config and create the run manifest (step 0)."""
    cfg, manifest = _setup(config)
    cfg.dumps_dir.mkdir(parents=True, exist_ok=True)  # where the user drops *.zst dumps
    _finish(cfg, manifest)
    typer.echo(f"Config OK. industry={cfg.industry} subreddits={cfg.subreddits}")
    typer.echo(f"Run id: {manifest.run_id} (manifest: {cfg.manifest_path})")
    typer.echo(f"Place bulk dumps (*.zst) in: {cfg.dumps_dir}")


@app.command()
def ingest(config: str = CONFIG_OPT) -> None:
    """Step 1: stream zstd bulk dumps to per-subreddit parquet."""
    cfg, manifest = _setup(config)
    from rpf.ingest import run_ingest

    run_ingest(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def normalize(config: str = CONFIG_OPT) -> None:
    """Step 2: canonical schema + pseudonymization (GDPR)."""
    cfg, manifest = _setup(config)
    from rpf.normalize import run_normalize

    run_normalize(cfg, manifest)
    _finish(cfg, manifest)


@app.command("filter-structural")
def filter_structural(config: str = CONFIG_OPT) -> None:
    """Step 3, level 1: structural cleaning."""
    cfg, manifest = _setup(config)
    from rpf.filter.structural import run_structural

    run_structural(cfg, manifest)
    _finish(cfg, manifest)


@app.command("filter-lexicon")
def filter_lexicon(config: str = CONFIG_OPT) -> None:
    """Step 3, level 2: problem-signal lexicon."""
    cfg, manifest = _setup(config)
    from rpf.filter.lexicon import run_lexicon

    run_lexicon(cfg, manifest)
    _finish(cfg, manifest)


@app.command("filter-semantic")
def filter_semantic(config: str = CONFIG_OPT) -> None:
    """Step 3, level 3: semantic seed-similarity filter."""
    cfg, manifest = _setup(config)
    from rpf.filter.semantic import run_semantic

    run_semantic(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def score(config: str = CONFIG_OPT) -> None:
    """Step 4a: composite pain scoring."""
    cfg, manifest = _setup(config)
    from rpf.score import run_score

    run_score(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def cluster(config: str = CONFIG_OPT) -> None:
    """Step 4b: embeddings + UMAP + HDBSCAN, cluster metadata + quotes."""
    cfg, manifest = _setup(config)
    from rpf.cluster import run_cluster

    run_cluster(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def synthesize(config: str = CONFIG_OPT) -> None:
    """Step 5: LLM synthesis on cluster representatives (budget-guarded)."""
    cfg, manifest = _setup(config)
    from rpf.llm.synthesize import run_synthesize

    run_synthesize(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def rank(config: str = CONFIG_OPT) -> None:
    """Step 6: merge + final_score ranking."""
    cfg, manifest = _setup(config)
    from rpf.rank import run_rank

    run_rank(cfg, manifest)
    _finish(cfg, manifest)


@app.command()
def report(config: str = CONFIG_OPT) -> None:
    """Step 7: report.md + problems.json."""
    cfg, manifest = _setup(config)
    from rpf.report import run_report

    run_report(cfg, manifest)
    _finish(cfg, manifest)


@app.command("run-all")
def run_all(config: str = CONFIG_OPT) -> None:
    """Run the whole pipeline end-to-end."""
    cfg, manifest = _setup(config)
    from rpf.cluster import run_cluster
    from rpf.filter.lexicon import run_lexicon
    from rpf.filter.semantic import run_semantic
    from rpf.filter.structural import run_structural
    from rpf.ingest import run_ingest
    from rpf.llm.synthesize import run_synthesize
    from rpf.normalize import run_normalize
    from rpf.rank import run_rank
    from rpf.report import run_report
    from rpf.score import run_score

    steps = [
        run_ingest, run_normalize, run_structural, run_lexicon,
        run_semantic, run_score, run_cluster, run_synthesize, run_rank, run_report,
    ]
    for step in steps:
        step(cfg, manifest)
        manifest.save(cfg.manifest_path)
    typer.echo(f"Done. Report: {cfg.report_md_path}")


@app.command()
def status(config: str = CONFIG_OPT) -> None:
    """Show run manifest summary (steps, rows, LLM cost)."""
    cfg, manifest = _setup(config)
    typer.echo(f"Run {manifest.run_id} | industry {manifest.industry} | seed {manifest.seed}")
    typer.echo(f"LLM cost: ${manifest.llm_cost_usd:.4f} / cap ${cfg.llm.budget_cap_usd:.2f} "
               f"({len(manifest.llm_calls)} calls)")
    for name, rec in manifest.steps.items():
        state = "done" if rec.finished_at else "started"
        typer.echo(f"  {name:20s} {state:8s} in={rec.rows_in} out={rec.rows_out} {rec.extra or ''}")


@app.command()
def sql(query: str, config: str = CONFIG_OPT) -> None:
    """Ad-hoc DuckDB SQL over stage parquet files (read-only exploration)."""
    cfg, _ = _setup(config)
    import duckdb

    con = duckdb.connect()
    for name, path in [
        ("canonical", cfg.canonical_path), ("structural", cfg.structural_path),
        ("candidates", cfg.candidates_path), ("semantic", cfg.semantic_path),
        ("scored", cfg.scored_path), ("clusters", cfg.clusters_path),
        ("quotes", cfg.quotes_path), ("synthesis", cfg.synthesis_path),
        ("ranked", cfg.ranked_path),
    ]:
        if path.exists():
            con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{path.as_posix()}')")
    result = con.execute(query)
    cols = [d[0] for d in result.description]
    typer.echo(" | ".join(cols))
    for row in result.fetchall():
        typer.echo(" | ".join(str(v) for v in row))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
