"""Context window and output token limits registry with user override support."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelLimits:
    context_window: int
    max_output_tokens: int


_DEFAULT_LIMITS = ModelLimits(context_window=128_000, max_output_tokens=16_384)

_PREFIX_TABLE: tuple[tuple[str, ModelLimits], ...] = (
    ("gpt-6", ModelLimits(context_window=400_000, max_output_tokens=64_000)),
    ("gpt-5", ModelLimits(context_window=400_000, max_output_tokens=64_000)),
    ("gpt-4.1", ModelLimits(context_window=1_000_000, max_output_tokens=32_768)),
    ("gpt-4o", ModelLimits(context_window=128_000, max_output_tokens=16_384)),
    ("o3", ModelLimits(context_window=200_000, max_output_tokens=100_000)),
    ("o4", ModelLimits(context_window=200_000, max_output_tokens=100_000)),
    ("claude-opus-5", ModelLimits(context_window=200_000, max_output_tokens=32_000)),
    ("claude-sonnet-5", ModelLimits(context_window=200_000, max_output_tokens=32_000)),
    ("claude-", ModelLimits(context_window=200_000, max_output_tokens=16_384)),
    ("gemini-4", ModelLimits(context_window=1_000_000, max_output_tokens=65_536)),
    ("gemini-2.5", ModelLimits(context_window=1_000_000, max_output_tokens=65_536)),
    ("deepseek-", ModelLimits(context_window=128_000, max_output_tokens=16_384)),
    ("qwen", ModelLimits(context_window=131_072, max_output_tokens=16_384)),
)


def lookup_model_limits(
    model: str,
    *,
    overrides: Mapping[str, int] | None = None,
) -> ModelLimits:
    if overrides and model in overrides:
        return ModelLimits(context_window=overrides[model], max_output_tokens=16_384)
    lowered = model.casefold().split("/")[-1]
    for prefix, limits in _PREFIX_TABLE:
        if lowered.startswith(prefix):
            return limits
    return _DEFAULT_LIMITS
