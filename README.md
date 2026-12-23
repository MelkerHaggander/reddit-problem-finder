# Reddit Problem Finder (Generalized)

[![Tests](https://github.com/MelkerHaggander/reddit-problem-finder-generalized/actions/workflows/tests.yml/badge.svg)](https://github.com/MelkerHaggander/reddit-problem-finder-generalized/actions/workflows/tests.yml)

Identifies the most painful, recurring problems expressed in a set of
subreddits — a discovery and prioritization tool producing a ranked problem
list with evidence (quotes, frequency, severity, segment, root cause).

**Industry-agnostic:** the pipeline is not tied to any domain. Point it at the
subreddits for *any* niche — B2B software, a hobby, a profession, a consumer
category — and it runs the same way. You configure *what* to analyze; the
method is identical everywhere.

**Output is a qualified hypothesis ranking, not proof of market demand.**
Forum users are not the whole market; engagement is a pain proxy, not a
measurement; willingness to pay requires separate validation.

## Pipeline (funnel principle)

```
config -> ingest (zstd bulk dumps) -> normalize + pseudonymize -> filter cascade
(structural -> lexicon -> semantic) -> pain scoring -> clustering (UMAP+HDBSCAN)
-> LLM synthesis ON CLUSTER REPRESENTATIVES -> ranking -> report.md + problems.json
```

The LLM never reads raw data — only a few hundred cluster summaries. That is
what keeps a run within the (default $5) budget cap.

Look at an [example report](docs/example-report.md). The posts in it are made up. The filtering, the clusters, the
scores and the order come from a real run.

## Setup

```powershell
python -m venv .venv ; .venv\Scripts\Activate.ps1   # optional but recommended
pip install -e ".[dev,lang]"      # core + tests + language detection
pip install -e ".[ml]"            # embeddings + clustering (torch, ~large)
pip install -e ".[llm]"           # provider SDKs (only configured provider used)
```

## Targeting an industry

Everything domain-specific lives in `config/`. To analyze a new niche, edit
`config/config.yaml`:

- **`industry`** — a free-text label for the run (appears in the report only).
- **`subreddits`** — the communities to analyze.
- **`data_dir`** — where this run's dumps and outputs live (use a distinct
  directory per industry to keep runs separate, e.g. `data_saas`, `data_diy`).
- **`config/seeds.yaml`** — ships with *industry-agnostic* problem seeds that
  capture the universal shape of a painful, software-solvable problem. They work
  as-is for any domain; optionally add a few seeds phrased in your niche's own
  words for sharper level-3 precision.
- **`config/lexicon.yaml`** — generic problem-signal patterns; industry-agnostic,
  rarely needs changes.

`config/config.example.yaml` is the fully annotated template.

API key for synthesis (default provider Gemini): set `GEMINI_API_KEY`.
(OpenAI: `OPENAI_API_KEY`, Anthropic: `ANTHROPIC_API_KEY`.)

## Getting data (step 1 input — required, never fabricated)

Place ndjson dumps in `<data_dir>/raw/dumps/` (the default config uses
`data/raw/dumps/`). Recognized names:

- per subreddit: `<subreddit>_submissions.zst`, `<subreddit>_comments.zst`
  — from the [Arctic Shift download tool](https://arctic-shift.photon-reddit.com/download-tool)
  or per-subreddit Pushshift dumps via Academic Torrents
- monthly: `RS_YYYY-MM.zst` / `RC_YYYY-MM.zst` (filtered on subreddit while streaming)

If no dumps match the configured subreddits the pipeline stops with an error.
Coverage is community-driven (no SLA) — verify your subreddits and window exist.

## Running

```powershell
rpf run-all                  # entire pipeline
rpf status                   # manifest: per-step rows + LLM cost
# or step by step:
rpf init ; rpf ingest ; rpf normalize ; rpf filter-structural
rpf filter-lexicon ; rpf filter-semantic ; rpf score ; rpf cluster
rpf synthesize ; rpf rank ; rpf report
# ad-hoc exploration over stage parquet files:
rpf sql "SELECT subreddit, count(*) FROM canonical GROUP BY 1"
```

**Dry run (no cost):** set `RPF_KILL_SWITCH=1` — all external LLM calls are
blocked; synthesis writes clearly marked `[DRY RUN]` placeholders so steps
6–7 can be exercised.

**Budget:** `llm.budget_cap_usd` is a hard cap. Tokens are counted *before*
every call; a call that would exceed the cap is blocked, partial results are
saved, and the run aborts. ⚠ Model prices in config were verified 2026-06-10
— re-verify before running, the market moves monthly.

**Resilience & resume:** transient provider errors (429 / 5xx / network) are
retried with exponential backoff (`llm.api_max_retries`). If synthesis still
aborts (budget cap or fatal error), completed clusters are saved — just re-run
`rpf synthesize` to resume; already-done clusters are skipped, not paid for
again.

**Calibrating per industry:** after the first run, read the logged similarity
distribution and adjust `semantic.keep_threshold` — lower keeps more (more
clusters, higher LLM cost), higher gives a tighter, more problem-specific set.
Candidate embeddings are cached, so re-tuning the threshold is seconds.

**Speed lever:** for an all-English corpus set `structural.detect_language:
false` to skip language detection (the slowest level-1 step on millions of rows).

## GDPR

- Authors are hashed (SHA-256 + secret salt) at normalize time; **no plaintext
  author exists in any pipeline output** — enforced by `tests/test_pseudonymization.py`.
- Salt: env `RPF_AUTHOR_SALT`, else auto-generated to `data/secrets/author_salt.txt`
  (gitignored). Keep it secret and stable across runs.
- Quotes are scrubbed of `u/...` mentions and e-mails before reaching reports.
- "Who" is self-disclosed context only — never inferred demographics.
- Document a legitimate-interest assessment (LIA) before production use; this
  is not legal advice.

## Tests

```powershell
python -m pytest -q                      # unit tests (fast, no network)
python -m pytest tests/test_e2e.py -q   # e2e smoke (downloads embedding model)
```

GitHub runs the unit tests on every push. It also runs the end-to-end test when the pipeline changes.

## Deviations from the build spec (flagged per rule 2)

| Spec said | Built | Why |
|---|---|---|
| `hdbscan` package | `sklearn.cluster.HDBSCAN` | same algorithm, reliable wheels on Windows/Py3.13 |
| `faiss-cpu` for seed matching | numpy cosine (chunked) | seed set is tiny; faiss is overkill + fragile on Windows |
| Batch API (-50%) | synchronous calls | isolated in `llm/client.py`; add batch there without touching pipeline. Budget estimates err expensive. |
| Bot filter in structural (level 1) | in `normalize.py` | bot names are plaintext authors, which only exist before hashing |

## Roadmap (later)

Real-time monitoring, scheduling, web UI, willingness-to-pay measurement,
multi-industry parallel runs, PRAW/fresh-data complement.

## License

[MIT](LICENSE). The files in `.specify/` come from [Spec Kit](https://github.com/github/spec-kit) and keep their own
license.
