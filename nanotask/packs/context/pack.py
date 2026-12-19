"""ContextPack: CacheFirstContextAssembler + L1 Offloading + Living Mission Ledger + Phase Folding + Archive Search."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from nanotask.core import (
    Artifact,
    BaseHook,
    HookDecision,
    PackRegistrar,
    Provider,
    RunState,
    ToolCall,
    ToolContext,
    ToolResult,
    new_id,
    tool,
)
from nanotask.packs.context.compaction import (
    build_structured_handoff,
    search_archived_messages,
)
from nanotask.packs.context.layout import CacheFirstContextAssembler
from nanotask.packs.context.mission import (
    MissionLedger,
    apply_mission_update,
    save_mission_ledger,
)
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


class AskHumanHook(BaseHook):
    name = "ask_human"
    priority = 80

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        if call.name != "ask_human":
            return HookDecision.allow()
        question = call.arguments.get("question")
        options = call.arguments.get("options")
        if not isinstance(question, str) or not question.strip():
            return HookDecision.deny("A non-empty question is required.")
        if options is not None and (not isinstance(options, list) or not all(isinstance(o, str) for o in options)):
            return HookDecision.deny("options must be a list of strings.")
        reason = question.strip()
        if options:
            reason += "\n" + "\n".join(f"{i}. {option}" for i, option in enumerate(options, 1))
        return HookDecision.need_human(reason)


class ContextPack:
    name = "context"
    version = "2.1.0"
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
        legacy_tools: bool = False,
        compaction_provider: Provider | None = None,
    ) -> None:
        self.artifacts_dir = Path(artifacts_dir) if artifacts_dir is not None else None
        self.offload_threshold_chars = offload_threshold_chars
        self.extra_slots = tuple(extra_slots)
        self.tail_turns = tail_turns
        self.allow_self_manage = allow_self_manage
        self.legacy_tools = legacy_tools
        self.assembler = CacheFirstContextAssembler(
            context_window_tokens=context_window_tokens,
            soft_clear_ratio=soft_clear_ratio,
            hard_handoff_ratio=hard_handoff_ratio,
            media_retention_turns=media_retention_turns,
            tail_turns=tail_turns,
            extra_slots=self.extra_slots,
            artifacts_dir=self.artifacts_dir,
            compaction_provider=compaction_provider,
        )

    def register(self, registrar: PackRegistrar) -> None:
        registrar.set_context_assembler(self.assembler)

        @tool(name="ask_human", description="Pause for a user decision on a genuine ambiguity. Options are optional.")
        async def ask_human(question: str, options: list[str] | None = None) -> ToolResult:
            return ToolResult.error("The ask_human hook must handle this call.", name="ask_human")

        registrar.add_tool(ask_human)
        registrar.add_hook(AskHumanHook())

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
        artifacts_dir = self.artifacts_dir

        @tool(
            name="mission_update",
            description=(
                "Update the Living Mission Board (goal, dynamic phases, verified discoveries with evidence, "
                "ruled-out dead ends, open questions, replan_reason). Set fold_completed_phase=True when "
                "finishing a phase to cleanly archive & fold earlier exploratory turns while keeping full findings."
            ),
        )
        async def mission_update(
            goal: str | None = None,
            phases: list[dict[str, Any]] | str | None = None,
            add_discoveries: list[dict[str, Any]] | list[str] | str | None = None,
            add_dead_ends: list[str] | str | None = None,
            open_questions: list[str] | str | None = None,
            replan_reason: str = "",
            fold_completed_phase: bool = False,
            fold_summary: str = "",
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            if ctx is None:
                return ToolResult.error("missing ToolContext", name="mission_update")
            ledger = MissionLedger.from_dict(ctx.state.pack_data.get("mission"))
            apply_mission_update(
                ledger,
                goal=goal,
                phases=phases,
                add_discoveries=add_discoveries,
                add_dead_ends=add_dead_ends,
                open_questions=open_questions,
                replan_reason=replan_reason,
            )
            data = ledger.to_dict()
            ctx.state.pack_data["mission"] = data
            ctx.state.pack_data["last_mission_turn"] = ctx.turn
            save_mission_ledger(artifacts_dir, ctx.run_id, ledger)
            ctx.emit_artifact(
                Artifact(
                    id=new_id("mission"),
                    kind="mission",
                    title="Mission Board",
                    data=data,
                )
            )

            folded_info = ""
            folded = False
            if fold_completed_phase:
                before = ctx.state.messages
                after = build_structured_handoff(
                    before,
                    pinned_facts=ctx.state.pinned_facts,
                    extra_slots=extra_slots,
                    custom_summary=fold_summary or replan_reason,
                    tail_turns=1,
                    mission=ledger,
                    artifacts_dir=artifacts_dir,
                    run_id=ctx.run_id,
                    current_turn=ctx.turn,
                )
                folded = after != before
                if folded:
                    ctx.state.messages = after
                    _emit_compaction(ctx, source="mission_update")
                    folded_info = f"Folded phase context {len(before)} -> {len(after)} messages."

            return ToolResult.ok(
                json.dumps(
                    {
                        "ok": True,
                        "phases": len(ledger.phases),
                        "discoveries": len(ledger.discoveries),
                        "dead_ends": len(ledger.dead_ends),
                        "folded": folded,
                        "note": folded_info,
                    },
                    ensure_ascii=False,
                ),
                call_id=ctx.call_id,
                name="mission_update",
            )

        @tool(
            name="search_run_archive",
            description="Search raw earlier-phase transcripts that were archived during phase folding or semantic compaction.",
            read_only=True,
        )
        async def search_run_archive(query: str, ctx: ToolContext) -> str:
            hits = search_archived_messages(artifacts_dir, ctx.run_id, query)
            return json.dumps({"query": query, "hits": hits}, ensure_ascii=False, indent=2)

        @tool(name="pin_fact", description="Pin a verified critical fact so it is never lost across context handoffs.")
        async def pin_fact(fact: str, ctx: ToolContext) -> str:
            cleaned = fact.strip()
            if cleaned and cleaned not in ctx.state.pinned_facts:
                ctx.state.pinned_facts.append(cleaned)
                ctx.emit_artifact(
                    Artifact(id=new_id("pin"), kind="context.pinned", title="Pinned Fact", data={"fact": cleaned})
                )
            return f"Pinned fact ({len(ctx.state.pinned_facts)} total)."

        @tool(
            name="context_checkpoint",
            description="Proactively fold earlier exploratory history into a structured anti-amnesia checkpoint.",
        )
        async def context_checkpoint(summary: str, ctx: ToolContext) -> str:
            before = ctx.state.messages
            ledger = MissionLedger.from_dict(ctx.state.pack_data.get("mission"))
            after = build_structured_handoff(
                before,
                pinned_facts=ctx.state.pinned_facts,
                extra_slots=extra_slots,
                custom_summary=summary,
                tail_turns=tail_turns,
                mission=ledger,
                artifacts_dir=artifacts_dir,
                run_id=ctx.run_id,
                current_turn=ctx.turn,
            )
            if after == before:
                return "No context folded."
            ctx.state.messages = after
            _emit_compaction(ctx, source="context_checkpoint")
            return f"Folded context from {len(before)} to {len(after)} messages."

        registrar.add_tool(mission_update)
        registrar.add_tool(search_run_archive)
        if self.legacy_tools:
            registrar.add_tool(pin_fact)
            registrar.add_tool(context_checkpoint)


def _emit_compaction(ctx: ToolContext, *, source: str) -> None:
    ctx.emit_artifact(
        Artifact(id=new_id("compact"), kind="context.compacted", title="Context Compacted", data={"source": source})
    )
