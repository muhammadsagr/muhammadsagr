"""Runtime settings, read from environment variables with sensible defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# USD per 1M tokens: (input, output). Cache reads bill at 10% of input,
# cache writes at 125%.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "mock": (0.0, 0.0),
}

APPROVAL_MODES = ("cli", "dashboard", "auto-approve", "auto-deny")


@dataclass
class Settings:
    backend: str = "anthropic"  # "anthropic" or "mock"
    model: str = "claude-opus-5-5"
    home: Path = field(default_factory=lambda: Path(".ai_company"))
    max_cost_usd: float = 5.0
    max_turns_per_agent: int = 12
    max_depth: int = 4
    parallel_workers: int = 3
    approval_mode: str = "cli"
    approval_timeout_s: float = 300.0
    result_char_limit: int = 6000

    @property
    def db_path(self) -> Path:
        return self.home / "company.db"

    @property
    def workspace(self) -> Path:
        return self.home / "workspace"

    @classmethod
    def from_env(cls) -> "Settings":
        s = cls()
        env = os.environ
        s.backend = env.get("AI_COMPANY_BACKEND", s.backend)
        s.model = env.get("AI_COMPANY_MODEL", s.model)
        s.home = Path(env.get("AI_COMPANY_HOME", str(s.home)))
        s.max_cost_usd = float(env.get("AI_COMPANY_MAX_COST_USD", s.max_cost_usd))
        s.max_turns_per_agent = int(env.get("AI_COMPANY_MAX_TURNS", s.max_turns_per_agent))
        s.max_depth = int(env.get("AI_COMPANY_MAX_DEPTH", s.max_depth))
        s.parallel_workers = int(env.get("AI_COMPANY_PARALLEL", s.parallel_workers))
        s.approval_mode = env.get("AI_COMPANY_APPROVAL", s.approval_mode)
        return s

    def validate(self) -> None:
        if self.backend not in ("anthropic", "mock"):
            raise ValueError(f"unknown backend: {self.backend}")
        if self.approval_mode not in APPROVAL_MODES:
            raise ValueError(f"approval_mode must be one of {APPROVAL_MODES}")
        if self.max_cost_usd <= 0:
            raise ValueError("max_cost_usd must be positive")


def estimate_cost(model: str, input_tokens: int, output_tokens: int,
                  cache_read: int = 0, cache_write: int = 0) -> float:
    pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
    return (
        input_tokens * pin
        + cache_read * pin * 0.10
        + cache_write * pin * 1.25
        + output_tokens * pout
    ) / 1_000_000
