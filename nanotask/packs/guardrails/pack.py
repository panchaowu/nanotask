"""GuardrailPack: anti-thrash / stall detection + ExitVerifier wiring for long autonomous runs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from nanotask.core import (
    BaseHook,
    ExitVerifier,
    HookDecision,
    PackRegistrar,
    PromptContext,
    RunState,
    ToolCall,
    ToolResult,
)


class AntiThrashHook(BaseHook):
    """Detects repetitive identical tool calls or consecutive error streaks in long autonomous runs."""

    name = "anti_thrash"
    priority = 55

    def __init__(
        self,
        *,
        max_repeat_actions: int = 4,
        max_consecutive_errors: int = 5,
        stagnation_nudge_turns: int = 14,
    ) -> None:
        self.max_repeat_actions = max(2, max_repeat_actions)
        self.max_consecutive_errors = max(2, max_consecutive_errors)
        self.stagnation_nudge_turns = max(0, stagnation_nudge_turns)

    async def before_model(self, state: RunState, ctx: PromptContext) -> HookDecision:
        tracker = state.pack_data.get("guardrails")
        if isinstance(tracker, dict):
            nudge = tracker.pop("pending_nudge", "")
            if nudge:
                ctx.ephemeral_tail.append(str(nudge))
        if self.stagnation_nudge_turns > 0 and state.turn >= self.stagnation_nudge_turns:
            last_sync = int(state.pack_data.get("last_mission_turn", 0))
            last_nudged = int(state.pack_data.get("last_stagnation_nudge_turn", 0))
            if (
                state.turn - last_sync >= self.stagnation_nudge_turns
                and state.turn - last_nudged >= self.stagnation_nudge_turns
            ):
                state.pack_data["last_stagnation_nudge_turn"] = state.turn
                ctx.ephemeral_tail.append(
                    f"[Progress Check] {state.turn - last_sync} turns since last Mission Board update. "
                    "Synthesize your verified discoveries & dead ends via `mission_update`, dynamically adjust "
                    "upcoming phases if needed, and set `fold_completed_phase=True` if a phase is complete."
                )
        return HookDecision.allow()

    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision:
        tracker: dict[str, Any] = state.pack_data.setdefault(
            "guardrails",
            {"last_sig": "", "repeat_count": 0, "error_streak": 0, "pending_nudge": ""},
        )
        sig = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"
        if sig == tracker["last_sig"]:
            tracker["repeat_count"] = int(tracker["repeat_count"]) + 1
        else:
            tracker["last_sig"] = sig
            tracker["repeat_count"] = 1

        if result.is_error:
            tracker["error_streak"] = int(tracker["error_streak"]) + 1
        else:
            tracker["error_streak"] = 0

        repeats = int(tracker["repeat_count"])
        err_streak = int(tracker["error_streak"])

        if repeats == self.max_repeat_actions - 1:
            tracker["pending_nudge"] = (
                f"[Guardrail] You have repeated '{call.name}' with identical arguments {repeats} times. "
                "Stop and change strategy or request human assistance."
            )
        elif err_streak == self.max_consecutive_errors - 1:
            tracker["pending_nudge"] = (
                f"[Guardrail] {err_streak} consecutive tool errors occurred. "
                "Inspect the failure cause carefully before retrying."
            )
        return HookDecision.allow()

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        tracker = state.pack_data.get("guardrails")
        if not isinstance(tracker, dict):
            return HookDecision.allow()
        repeats = int(tracker.get("repeat_count", 0))
        err_streak = int(tracker.get("error_streak", 0))
        sig = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"

        if sig == tracker.get("last_sig") and repeats >= self.max_repeat_actions:
            return HookDecision.need_human(
                f"Agent repeated '{call.name}' with identical arguments {repeats} times without progress."
            )
        if err_streak >= self.max_consecutive_errors:
            return HookDecision.need_human(
                f"Agent encountered {err_streak} consecutive tool errors; human intervention requested."
            )
        return HookDecision.allow()


class GuardrailPack:
    name = "guardrails"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        max_repeat_actions: int = 4,
        max_consecutive_errors: int = 5,
        verifiers: Sequence[ExitVerifier] = (),
    ) -> None:
        self.max_repeat_actions = max_repeat_actions
        self.max_consecutive_errors = max_consecutive_errors
        self.verifiers = tuple(verifiers)

    def register(self, registrar: PackRegistrar) -> None:
        registrar.add_hook(
            AntiThrashHook(
                max_repeat_actions=self.max_repeat_actions,
                max_consecutive_errors=self.max_consecutive_errors,
            )
        )
        for verifier in self.verifiers:
            registrar.add_verifier(verifier)
