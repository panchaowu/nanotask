"""ContextPack: wires CacheFirstContextAssembler + L1 Offloading Hook + optional self-manage tools."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from nanotask.core import (
    BaseHook,
    HookDecision,
    PackRegistrar,
    RunState,
    ToolCall,
    ToolContext,
    ToolResult,
    tool,
)
from nanotask.packs.context.compaction import build_structured_handoff
from nanotask.packs.context.layout import CacheFirstContextAssembler
from nanotask.packs.context.offload import OutputOffloader


class _OffloadHook(BaseHook):
    name = "context_offload"
    priority = 40

    def __init__(self, offloader: OutputOffloader) -> None:
        self._offloader = offloader

    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision:
        offloaded = self._offloader.offload_if_needed(state.run_id, result)
        if offloaded is result:
            return HookDecision.allow()
        return HookDecision.modify(offloaded, reason="offloaded oversized output to artifact file")


class ContextPack:
    name = "context"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        artifacts_dir: str | Path | None = None,
        context_window_tokens: int = 128_000,
        soft_clear_ratio: float = 0.65,
        hard_handoff_ratio: float = 0.82,
        offload_threshold_chars: int = 12_000,
        media_retention_turns: int = 3,
        tail_turns: int = 3,
        extra_slots: Sequence[str] = (),
        allow_self_manage: bool = True,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir is not None else None
        self.offload_threshold_chars = offload_threshold_chars
        self.extra_slots = tuple(extra_slots)
        self.tail_turns = tail_turns
        self.allow_self_manage = allow_self_manage
        self.assembler = CacheFirstContextAssembler(
            context_window_tokens=context_window_tokens,
            soft_clear_ratio=soft_clear_ratio,
            hard_handoff_ratio=hard_handoff_ratio,
            media_retention_turns=media_retention_turns,
            tail_turns=tail_turns,
            extra_slots=self.extra_slots,
        )

    def register(self, registrar: PackRegistrar) -> None:
        registrar.set_context_assembler(self.assembler)

        if self.artifacts_dir is not None:
            offloader = OutputOffloader(
                self.artifacts_dir,
                threshold_chars=self.offload_threshold_chars,
            )
            registrar.add_hook(_OffloadHook(offloader))

        if not self.allow_self_manage:
            return

        extra_slots = self.extra_slots
        tail_turns = self.tail_turns

        @tool(name="pin_fact", description="Pin a verified critical fact so it is never lost across context handoffs.")
        async def pin_fact(fact: str, ctx: ToolContext) -> str:
            cleaned = fact.strip()
            if cleaned and cleaned not in ctx.state.pinned_facts:
                ctx.state.pinned_facts.append(cleaned)
            return f"Pinned fact ({len(ctx.state.pinned_facts)} total)."

        @tool(
            name="context_checkpoint",
            description="Proactively fold earlier exploratory history into a structured anti-amnesia checkpoint.",
        )
        async def context_checkpoint(summary: str, ctx: ToolContext) -> str:
            before = len(ctx.state.messages)
            ctx.state.messages = build_structured_handoff(
                ctx.state.messages,
                pinned_facts=ctx.state.pinned_facts,
                extra_slots=extra_slots,
                custom_summary=summary,
                tail_turns=tail_turns,
            )
            return f"Folded context from {before} to {len(ctx.state.messages)} messages."

        registrar.add_tool(pin_fact)
        registrar.add_tool(context_checkpoint)
