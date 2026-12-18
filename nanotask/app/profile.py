"""HarnessProfile: SDK-first domain overlay bundling prompt, bootstrap probe, tools, and verifiers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from nanotask.core import Artifact, ContentPart, ExitVerifier, Hook, RunState, Tool


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    """Initial deterministic observations injected into Turn 0 before the first model call."""

    text: str = ""
    parts: tuple[ContentPart, ...] = ()
    pinned_facts: tuple[str, ...] = ()
    artifacts: tuple[Artifact, ...] = ()


BootstrapCallback = Callable[[RunState], Awaitable[BootstrapResult] | BootstrapResult]


@dataclass(frozen=True, slots=True)
class HarnessProfile:
    """Reusable domain customization passed into HarnessBuilder.with_profile(...)."""

    name: str
    system_prompt: str = ""
    on_bootstrap: BootstrapCallback | None = None
    tools: Sequence[Tool] = field(default_factory=tuple)
    hooks: Sequence[Hook] = field(default_factory=tuple)
    verifiers: Sequence[ExitVerifier] = field(default_factory=tuple)
    context_extra_slots: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
