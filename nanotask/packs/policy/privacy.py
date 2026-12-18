"""Bidirectional privacy & secret redaction boundary (regex + Shannon entropy)."""

from __future__ import annotations

import math
import re

from nanotask.core import (
    BaseHook,
    ContentPart,
    HookDecision,
    RunState,
    TextPart,
    ToolCall,
    ToolResult,
)
from nanotask.platform import SecretRedactor

_TOKEN_CANDIDATE_RE = re.compile(r"\b[A-Za-z0-9_\-/+=]{32,}\b")


def shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    length = len(text)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def redact_high_entropy(text: str, *, min_entropy: float = 4.6) -> str:
    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        # Skip common paths / hex sha digests without mixed character classes
        has_upper = any(c.isupper() for c in token)
        has_lower = any(c.islower() for c in token)
        has_digit = any(c.isdigit() for c in token)
        if has_upper and has_lower and has_digit and shannon_entropy(token) >= min_entropy:
            return "[REDACTED_HIGH_ENTROPY]"
        return token

    return _TOKEN_CANDIDATE_RE.sub(_replace, text)


class PrivacyHook(BaseHook):
    name = "privacy_boundary"
    priority = 25

    def __init__(
        self,
        *,
        known_secrets: tuple[str, ...] = (),
        entropy_scan: bool = True,
    ) -> None:
        self.redactor = SecretRedactor(known_secrets=known_secrets)
        self.entropy_scan = entropy_scan

    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision:
        changed = False
        cleaned_parts: list[ContentPart] = []
        for part in result.parts:
            if isinstance(part, TextPart):
                scrubbed = self.redactor.redact_text(part.text)
                if self.entropy_scan:
                    scrubbed = redact_high_entropy(scrubbed)
                if scrubbed != part.text:
                    changed = True
                cleaned_parts.append(TextPart(scrubbed))
            else:
                cleaned_parts.append(part)
        if not changed:
            return HookDecision.allow()
        updated = ToolResult(
            call_id=result.call_id,
            name=result.name,
            parts=tuple(cleaned_parts),
            artifacts=result.artifacts,
            is_error=result.is_error,
            metadata={**result.metadata, "redacted": True},
        )
        return HookDecision.modify(updated, reason="redacted secrets from tool output")
