"""Deterministic 5-point HookPipeline with explicit priorities and fail-closed short-circuiting."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import (
    PromptContext,
    ProviderResponse,
    RunState,
    ToolCall,
    ToolResult,
)


class HookAction(StrEnum):
    ALLOW = "allow"
    MODIFY = "modify"
    DENY = "deny"
    PAUSE_FOR_APPROVAL = "pause_for_approval"
    RETRY_TURN = "retry_turn"
    NEED_HUMAN = "need_human"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class HookDecision:
    action: HookAction = HookAction.ALLOW
    reason: str = ""
    payload: Any = None
    hook_name: str = ""

    @classmethod
    def allow(cls) -> HookDecision:
        return cls(action=HookAction.ALLOW)

    @classmethod
    def modify(cls, payload: Any, *, reason: str = "") -> HookDecision:
        return cls(action=HookAction.MODIFY, reason=reason, payload=payload)

    @classmethod
    def deny(cls, reason: str) -> HookDecision:
        return cls(action=HookAction.DENY, reason=reason)

    @classmethod
    def pause_for_approval(cls, reason: str, *, risk: str = "medium") -> HookDecision:
        return cls(action=HookAction.PAUSE_FOR_APPROVAL, reason=reason, payload={"risk": risk})

    @classmethod
    def retry_turn(cls, feedback: str) -> HookDecision:
        return cls(action=HookAction.RETRY_TURN, reason=feedback, payload=feedback)

    @classmethod
    def need_human(cls, reason: str) -> HookDecision:
        return cls(action=HookAction.NEED_HUMAN, reason=reason)

    @classmethod
    def stop(cls, reason: str, *, outcome: str = "failure") -> HookDecision:
        return cls(action=HookAction.STOP, reason=reason, payload={"outcome": outcome})


class Hook(Protocol):
    name: str
    priority: int

    async def before_run(self, state: RunState) -> None: ...
    async def after_run(self, state: RunState) -> None: ...
    async def before_model(self, state: RunState, ctx: PromptContext) -> HookDecision: ...
    async def after_model(self, state: RunState, response: ProviderResponse) -> HookDecision: ...
    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision: ...
    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision: ...
    async def on_event(self, event: RunEvent) -> None: ...


class BaseHook:
    """Convenience base class with no-op defaults so custom hooks override only what they need."""

    name: str = "hook"
    priority: int = 50

    async def before_run(self, state: RunState) -> None:
        return None

    async def after_run(self, state: RunState) -> None:
        return None

    async def before_model(self, state: RunState, ctx: PromptContext) -> HookDecision:
        return HookDecision.allow()

    async def after_model(self, state: RunState, response: ProviderResponse) -> HookDecision:
        return HookDecision.allow()

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        return HookDecision.allow()

    async def after_tool(
        self, state: RunState, call: ToolCall, result: ToolResult
    ) -> HookDecision:
        return HookDecision.allow()

    async def on_event(self, event: RunEvent) -> None:
        return None


DecisionEmitter = Callable[[EventKind, dict[str, Any]], Awaitable[None]]


class HookPipeline:
    """Runs hooks in ascending priority order with fail-closed short-circuiting."""

    def __init__(self, hooks: list[Hook] | None = None) -> None:
        self._hooks: list[Hook] = []
        for hook in hooks or ():
            self.add(hook)

    @property
    def hooks(self) -> tuple[Hook, ...]:
        return tuple(self._hooks)

    def add(self, hook: Hook) -> None:
        self._hooks.append(hook)
        self._hooks.sort(key=lambda h: (h.priority, h.name))

    async def emit_before_run(self, state: RunState) -> None:
        for hook in self._hooks:
            await hook.before_run(state)

    async def emit_after_run(self, state: RunState) -> None:
        for hook in self._hooks:
            await hook.after_run(state)

    async def emit_event(self, event: RunEvent) -> None:
        for hook in self._hooks:
            await hook.on_event(event)

    async def run_before_model(
        self,
        state: RunState,
        ctx: PromptContext,
        *,
        emit: DecisionEmitter | None = None,
    ) -> HookDecision:
        for hook in self._hooks:
            decision = await hook.before_model(state, ctx)
            if decision.action == HookAction.ALLOW:
                continue
            stamped = HookDecision(decision.action, decision.reason, decision.payload, hook.name)
            await self._record("before_model", stamped, emit)
            if decision.action in {HookAction.STOP, HookAction.NEED_HUMAN, HookAction.DENY}:
                return stamped
        return HookDecision.allow()

    async def run_after_model(
        self,
        state: RunState,
        response: ProviderResponse,
        *,
        emit: DecisionEmitter | None = None,
    ) -> HookDecision:
        for hook in self._hooks:
            decision = await hook.after_model(state, response)
            if decision.action == HookAction.ALLOW:
                continue
            stamped = HookDecision(decision.action, decision.reason, decision.payload, hook.name)
            await self._record("after_model", stamped, emit)
            if decision.action != HookAction.MODIFY:
                return stamped
        return HookDecision.allow()

    async def run_before_tool(
        self,
        state: RunState,
        call: ToolCall,
        *,
        emit: DecisionEmitter | None = None,
        approval: tuple[str, ToolCall] | None = None,
    ) -> tuple[HookDecision, ToolCall]:
        current = call
        approved_call: ToolCall | None = None
        for hook in self._hooks:
            decision = await hook.before_tool(state, current)
            if decision.action == HookAction.ALLOW:
                continue
            if decision.action == HookAction.PAUSE_FOR_APPROVAL and approval == (hook.name, current):
                approved_call = current
                approval = None
                continue
            stamped = HookDecision(decision.action, decision.reason, decision.payload, hook.name)
            await self._record("before_tool", stamped, emit, extra={"tool": current.name})
            if decision.action == HookAction.MODIFY and isinstance(decision.payload, ToolCall):
                current = decision.payload
                continue
            if decision.action in {
                HookAction.DENY,
                HookAction.PAUSE_FOR_APPROVAL,
                HookAction.NEED_HUMAN,
                HookAction.STOP,
            }:
                return stamped, current
        if approved_call is not None and current != approved_call:
            return HookDecision.deny("tool call changed after approval"), current
        return HookDecision.allow(), current

    async def run_after_tool(
        self,
        state: RunState,
        call: ToolCall,
        result: ToolResult,
        *,
        emit: DecisionEmitter | None = None,
    ) -> ToolResult:
        current = result
        for hook in self._hooks:
            decision = await hook.after_tool(state, call, current)
            if decision.action == HookAction.ALLOW:
                continue
            stamped = HookDecision(decision.action, decision.reason, decision.payload, hook.name)
            await self._record("after_tool", stamped, emit, extra={"tool": call.name})
            if decision.action == HookAction.MODIFY and isinstance(decision.payload, ToolResult):
                current = decision.payload
        return current

    @staticmethod
    async def _record(
        stage: str,
        decision: HookDecision,
        emit: DecisionEmitter | None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if emit is None:
            return
        payload: dict[str, Any] = {
            "stage": stage,
            "hook": decision.hook_name,
            "action": decision.action.value,
            "reason": decision.reason,
        }
        if extra:
            payload.update(extra)
        await emit(EventKind.HOOK_DECISION, payload)
