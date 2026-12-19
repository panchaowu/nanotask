"""Prompt-Cache-first 3-Block Context Assembler with real token metering."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from nanotask.core import ImagePart, Message, PromptContext, Provider, RunState, ToolSpec
from nanotask.packs.context.compaction import (
    build_structured_handoff,
    clear_old_tool_observations,
    semantic_compact_with_provider,
)
from nanotask.packs.context.mission import (
    MissionLedger,
    render_mission_summary,
    save_mission_ledger,
)
from nanotask.packs.context.offload import decay_old_images


def estimate_message_tokens(msg: Message) -> int:
    """Estimate tokens ONLY for newly added incremental messages (calibrated for mixed CJK/code)."""
    text_chars = len(msg.plain_text())
    # CJK characters cost ~1-1.5 tokens; ASCII/code averages ~3.5 chars/token.
    cjk_chars = sum(1 for ch in msg.plain_text() if "\u4e00" <= ch <= "\u9fff")
    ascii_chars = max(0, text_chars - cjk_chars)
    img_tokens = sum(1_200 for p in msg.parts if isinstance(p, ImagePart))
    call_chars = sum(len(c.name) + len(str(c.arguments)) for c in msg.tool_calls)
    return int(cjk_chars * 1.2 + (ascii_chars + call_chars) / 3.5) + img_tokens + 8


class CacheFirstContextAssembler:
    """Assembles [Block 0 Static Prefix | Block 1 Append-Only Transcript | Block 2 Ephemeral Tail]."""

    def __init__(
        self,
        *,
        context_window_tokens: int = 128_000,
        soft_clear_ratio: float = 0.65,
        hard_handoff_ratio: float = 0.82,
        media_retention_turns: int = 3,
        tail_turns: int = 3,
        extra_slots: Sequence[str] = (),
        artifacts_dir: Path | None = None,
        compaction_provider: Provider | None = None,
    ) -> None:
        self.context_window_tokens = context_window_tokens
        self.soft_clear_ratio = soft_clear_ratio
        self.hard_handoff_ratio = hard_handoff_ratio
        self.media_retention_turns = media_retention_turns
        self.tail_turns = tail_turns
        self.extra_slots = tuple(extra_slots)
        self.artifacts_dir = artifacts_dir
        self.compaction_provider = compaction_provider

    async def build(self, state: RunState, tool_specs: Sequence[ToolSpec]) -> PromptContext:
        # Step 1 (L1 media decay): strip pixels of old images FIRST so old screenshots
        # never trigger premature L2/L3 text compaction!
        decayed_messages, decayed_images = decay_old_images(
            state.messages,
            current_turn=state.turn,
            retention_turns=self.media_retention_turns,
        )
        if decayed_images > 0:
            state.messages = decayed_messages

        # Step 2: Estimate occupancy anchored on provider's real last_input_tokens when available.
        estimated_tokens = self._estimate_occupancy_tokens(state)
        occupancy = estimated_tokens / max(1, self.context_window_tokens)

        l2_cleared = 0
        l3_folded = False

        # Step 3 (L2): Block observation clearing at soft threshold
        if occupancy >= self.soft_clear_ratio and occupancy < self.hard_handoff_ratio:
            target_release_chars = max(24_000, math.ceil((estimated_tokens - 0.48 * self.context_window_tokens) * 3.5))
            updated, l2_cleared, released = clear_old_tool_observations(
                state.messages,
                keep_recent_turns=self.tail_turns,
                target_release_chars=target_release_chars,
            )
            if l2_cleared > 0:
                state.messages = updated
                estimated_tokens = max(0, estimated_tokens - int(released / 3.5))
                occupancy = estimated_tokens / max(1, self.context_window_tokens)

        # Step 4 (L3): Active-model semantic compaction (with deterministic fallback) at hard threshold
        mission = MissionLedger.from_dict(state.pack_data.get("mission"))
        if occupancy >= self.hard_handoff_ratio:
            before = state.messages
            if self.compaction_provider is not None:
                folded, _ = await semantic_compact_with_provider(
                    self.compaction_provider,
                    state.messages,
                    mission=mission,
                    pinned_facts=state.pinned_facts,
                    extra_slots=self.extra_slots,
                    tail_turns=self.tail_turns,
                    artifacts_dir=self.artifacts_dir,
                    run_id=state.run_id,
                    current_turn=state.turn,
                )
                state.messages = folded
                if not mission.is_empty():
                    state.pack_data["mission"] = mission.to_dict()
                    save_mission_ledger(self.artifacts_dir, state.run_id, mission)
            else:
                state.messages = build_structured_handoff(
                    state.messages,
                    pinned_facts=state.pinned_facts,
                    extra_slots=self.extra_slots,
                    tail_turns=self.tail_turns,
                    mission=mission,
                    artifacts_dir=self.artifacts_dir,
                    run_id=state.run_id,
                    current_turn=state.turn,
                )
            l3_folded = state.messages != before
            estimated_tokens = self._estimate_occupancy_tokens(state, force_recount=True)
            occupancy = estimated_tokens / max(1, self.context_window_tokens)

        rendered_messages = list(state.messages)

        # Block 0 stays byte-stable; Mission Ledger & pinned facts go in Block 2 ephemeral tail!
        ephemeral_tail: list[str] = []
        mission_md = render_mission_summary(mission)
        if mission_md:
            ephemeral_tail.append(mission_md)
        if state.pinned_facts:
            ephemeral_tail.append(
                "[Pinned Facts]\n" + "\n".join(f"- {fact}" for fact in state.pinned_facts)
            )
        if state.metadata.get("read_only") and state.turn >= 30:
            ephemeral_tail.append(
                "[Read-only task] Before folding a phase, record key file paths and line-number evidence in "
                "mission_update(add_discoveries=...). Avoid rereading the same files; once the core evidence is "
                "sufficient, give the complete conclusion rather than continuing to explore."
            )

        manifest = {
            "turn": state.turn,
            "estimated_tokens": estimated_tokens,
            "context_window_tokens": self.context_window_tokens,
            "last_real_input_tokens": state.last_input_tokens,
            "last_cached_tokens": state.last_cached_tokens,
            "occupancy_pct": round(occupancy * 100.0, 1),
            "message_count": len(rendered_messages),
            "decayed_images": decayed_images,
            "l2_cleared": l2_cleared,
            "l3_folded": l3_folded,
            "pinned_facts": list(state.pinned_facts),
        }
        return PromptContext(
            system_prompt=state.system_prompt,
            messages=rendered_messages,
            tool_specs=list(tool_specs),
            ephemeral_tail=ephemeral_tail,
            manifest=manifest,
        )

    def _estimate_occupancy_tokens(self, state: RunState, *, force_recount: bool = False) -> int:
        if not force_recount and state.last_input_tokens > 0:
            # Add incremental messages from the latest turn onto real provider token count.
            delta = sum(estimate_message_tokens(m) for m in state.messages if m.turn >= state.turn)
            return state.last_input_tokens + delta
        base = len(state.system_prompt) // 3
        return base + sum(estimate_message_tokens(m) for m in state.messages)
