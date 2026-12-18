"""Turn, wall-clock time, and real token usage budget enforcement and metering."""

from __future__ import annotations

import time
from dataclasses import dataclass

from nanotask.core.types import TokenUsage


class BudgetExceededError(RuntimeError):
    """Raised when a run exceeds its configured turn, time, or token budget."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind} budget exceeded: {detail}")
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True, slots=True)
class RunBudget:
    max_turns: int = 40
    max_seconds: float = 0.0
    max_total_tokens: int = 0
    context_window_tokens: int = 128_000


class BudgetTracker:
    """Tracks real model usage, cache hit ratio, turns, and wall-clock elapsed seconds."""

    def __init__(self, budget: RunBudget | None = None) -> None:
        self.budget = budget or RunBudget()
        self._started = time.monotonic()
        self.turns = 0
        self.usage = TokenUsage()
        self.last_input_tokens = 0
        self.last_cached_tokens = 0

    @property
    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._started)

    @property
    def cache_hit_ratio(self) -> float:
        if self.last_input_tokens <= 0:
            return 0.0
        return min(1.0, self.last_cached_tokens / self.last_input_tokens)

    @property
    def context_occupancy(self) -> float:
        if self.budget.context_window_tokens <= 0:
            return 0.0
        return self.last_input_tokens / self.budget.context_window_tokens

    def check_before_turn(self, next_turn: int) -> None:
        if self.budget.max_turns > 0 and next_turn > self.budget.max_turns:
            raise BudgetExceededError("turn", f"{next_turn} > {self.budget.max_turns}")
        if self.budget.max_seconds > 0 and self.elapsed_seconds > self.budget.max_seconds:
            raise BudgetExceededError(
                "time",
                f"{self.elapsed_seconds:.1f}s > {self.budget.max_seconds:.1f}s",
            )
        if self.budget.max_total_tokens > 0 and self.usage.total_tokens > self.budget.max_total_tokens:
            raise BudgetExceededError(
                "token",
                f"{self.usage.total_tokens} > {self.budget.max_total_tokens}",
            )

    def record_turn(self, turn: int, usage: TokenUsage) -> None:
        self.turns = turn
        self.usage = self.usage.add(usage)
        if usage.input_tokens > 0:
            self.last_input_tokens = usage.input_tokens
            self.last_cached_tokens = usage.cached_tokens

    def meter_line(self) -> str:
        window = self.budget.context_window_tokens
        pct = self.context_occupancy * 100.0
        cache_pct = self.cache_hit_ratio * 100.0
        turn_cap = f"/{self.budget.max_turns}" if self.budget.max_turns > 0 else ""
        return (
            f"[Meter: context {self.last_input_tokens}/{window} ({pct:.0f}%) "
            f"| cache {cache_pct:.0f}% | turn {self.turns}{turn_cap} "
            f"| elapsed {self.elapsed_seconds:.1f}s]"
        )
