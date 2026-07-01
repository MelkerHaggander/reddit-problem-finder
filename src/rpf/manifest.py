"""Run manifest: reproducibility + cost tracking (step 0 / section 10).

One JSON file per data directory. Every pipeline step records row counts and
extras; every LLM call records estimated cost. The budget guard reads the
accumulated cost from here, so the cap holds across resumed runs too.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StepRecord(BaseModel):
    started_at: str
    finished_at: str | None = None
    rows_in: int | None = None
    rows_out: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class LLMCallRecord(BaseModel):
    at: str
    level: str  # "A" | "B"
    model: str
    est_input_tokens: int
    max_output_tokens: int
    est_cost_usd: float
    purpose: str


class RunManifest(BaseModel):
    run_id: str
    created_at: str
    config_hash: str
    seed: int
    industry: str
    steps: dict[str, StepRecord] = Field(default_factory=dict)
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
    llm_cost_usd: float = 0.0

    # --- lifecycle ---
    @classmethod
    def create(cls, config_dump: dict[str, Any], seed: int, industry: str) -> "RunManifest":
        cfg_json = json.dumps(config_dump, sort_keys=True, default=str)
        config_hash = hashlib.sha256(cfg_json.encode()).hexdigest()[:16]
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        return cls(
            run_id=f"{ts}-{config_hash[:8]}",
            created_at=_now(),
            config_hash=config_hash,
            seed=seed,
            industry=industry,
        )

    @classmethod
    def load(cls, path: Path) -> "RunManifest":
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    @classmethod
    def load_or_create(
        cls, path: Path, config_dump: dict[str, Any], seed: int, industry: str
    ) -> "RunManifest":
        if path.exists():
            m = cls.load(path)
            # New config -> new run identity, but keep accumulated LLM cost
            # only if the config is unchanged (cost cap is per run).
            cfg_json = json.dumps(config_dump, sort_keys=True, default=str)
            if m.config_hash == hashlib.sha256(cfg_json.encode()).hexdigest()[:16]:
                return m
        return cls.create(config_dump, seed, industry)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    # --- step tracking ---
    def step_start(self, name: str) -> None:
        self.steps[name] = StepRecord(started_at=_now())

    def step_finish(
        self,
        name: str,
        rows_in: int | None = None,
        rows_out: int | None = None,
        **extra: Any,
    ) -> None:
        rec = self.steps.get(name) or StepRecord(started_at=_now())
        rec.finished_at = _now()
        rec.rows_in = rows_in
        rec.rows_out = rows_out
        rec.extra.update(extra)
        self.steps[name] = rec

    # --- cost tracking ---
    def record_llm_call(self, rec: LLMCallRecord) -> None:
        self.llm_calls.append(rec)
        self.llm_cost_usd = round(self.llm_cost_usd + rec.est_cost_usd, 6)
