"""RunEngine: the single, readable, zero-mixin async turn loop."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from typing import Any

from nanotask.core.budget import BudgetExceededError, BudgetTracker, RunBudget
from nanotask.core.cancellation import CancellationToken, RunCancelledError
from nanotask.core.checkpoint import snapshot_run
from nanotask.core.events import EventBus, EventKind, RunEvent
from nanotask.core.hooks import HookAction, HookDecision, HookPipeline
from nanotask.core.protocols import ContextAssembler, ExitVerifier, Provider, Store
from nanotask.core.tools import ToolContext, ToolRegistry
from nanotask.core.types import (
    ApprovalRequest,
    Checkpoint,
    Message,
    PromptContext,
    ProviderResponse,
    RunOutcome,
    RunResult,
    RunState,
    RunStatus,
    TextPart,
    ToolCall,
    ToolResult,
    ToolSpec,
    VerifyStatus,
    new_id,
)


class DefaultContextAssembler:
    """Minimal fallback assembler used when no ContextPack is attached."""

    async def build(self, state: RunState, tool_specs: Sequence[ToolSpec]) -> PromptContext:
        return PromptContext(
            system_prompt=state.system_prompt,
            messages=list(state.messages),
            tool_specs=list(tool_specs),
            manifest={"turn": state.turn, "message_count": len(state.messages)},
        )


class RunEngine:
    """Deterministic run state machine: Model <-> HookPipeline <-> ToolRegistry <-> Verifiers."""

    def __init__(
        self,
        *,
        provider: Provider,
        tools: ToolRegistry,
        store: Store,
        hooks: HookPipeline | None = None,
        event_bus: EventBus | None = None,
        context_assembler: ContextAssembler | None = None,
        verifiers: Sequence[ExitVerifier] = (),
        budget: RunBudget | None = None,
    ) -> None:
        self.provider = provider
        self.tools = tools
        self.store = store
        self.hooks = hooks or HookPipeline()
        self.event_bus = event_bus or EventBus()
        self.context_assembler: ContextAssembler = context_assembler or DefaultContextAssembler()
        self.verifiers: tuple[ExitVerifier, ...] = tuple(verifiers)
        self.budget = budget or RunBudget()

    async def run(
        self,
        state: RunState,
        *,
        cancel: CancellationToken | None = None,
        approved_call_ids: set[str] | None = None,
    ) -> RunResult:
        token = cancel or CancellationToken()
        tracker = BudgetTracker(self.budget)
        tracker.turns = state.turn
        tracker.usage = state.usage
        tracker.last_input_tokens = state.last_input_tokens
        tracker.last_cached_tokens = state.last_cached_tokens
        approval = state.pending_approval
        if approval is not None:
            if approved_call_ids != {approval.tool_call.id}:
                return self.result_for_state(state)
            state.pending_approval = None
        elif approved_call_ids:
            raise ValueError("no matching pending tool approval")

        state.status = RunStatus.RUNNING
        state.outcome = None
        state.final_text = ""
        state.error = None
        user_msgs = [m for m in state.messages if m.role == "user"]
        latest_user_msg = user_msgs[-1] if user_msgs else None
        latest_user_prompt = (
            str(latest_user_msg.metadata.get("display_prompt") or latest_user_msg.plain_text())
            if latest_user_msg is not None
            else ""
        )
        latest_attachments = (
            list(latest_user_msg.metadata.get("attachments", ()))
            if latest_user_msg is not None and isinstance(latest_user_msg.metadata.get("attachments"), list)
            else []
        )
        await self._emit(
            state,
            EventKind.RUN_STARTED,
            {
                "turn": state.turn,
                "resume_gen": state.resume_generation,
                "thread_id": state.thread_id,
                "system_prompt": state.system_prompt,
                "tools": list(self.tools.names()),
                "prompt": latest_user_prompt,
            },
        )
        if (latest_user_prompt or latest_attachments) and state.turn == state.resume_generation == 0:
            await self._emit(
                state,
                EventKind.USER_MESSAGE,
                {"turn": 0, "text": latest_user_prompt, "attachments": latest_attachments},
            )
        await self.hooks.emit_before_run(state)

        try:
            await self.store.save_run_summary(state)
            if state.turn == state.resume_generation == 0:
                await self._save_checkpoint(state, {})
            if state.pending_tool_calls:
                paused = await self._run_pending_tools(state, token, approval)
                await self._save_checkpoint(state, {})
                if paused:
                    return self.result_for_state(state)

            await self._loop(state, tracker, token)
        except RunCancelledError as exc:
            state.finish(RunOutcome.CANCELLED, error=exc.reason)
        except BudgetExceededError as exc:
            state.finish(RunOutcome.FAILURE, error=str(exc))
            await self._emit(state, EventKind.ERROR_RAISED, {"kind": "budget", "message": str(exc)})
        except Exception as exc:
            state.finish(RunOutcome.FAILURE, error=str(exc))
            await self._emit(state, EventKind.ERROR_RAISED, {"kind": type(exc).__name__, "message": str(exc)})
            raise
        finally:
            await self.hooks.emit_after_run(state)
            await self.store.save_run_summary(state)
            if state.is_terminal:
                await self._emit(
                    state,
                    EventKind.RUN_FINISHED,
                    {"status": state.status.value, "outcome": state.outcome.value if state.outcome else None},
                )
        return self.result_for_state(state)

    async def _loop(
        self,
        state: RunState,
        tracker: BudgetTracker,
        cancel: CancellationToken,
    ) -> None:
        while not state.is_terminal:
            cancel.raise_if_cancelled()
            next_turn = state.turn + 1
            tracker.check_before_turn(next_turn)
            state.turn = next_turn
            await self._drain_steers(state)
            await self._emit(state, EventKind.TURN_STARTED, {"turn": state.turn})

            prompt_ctx = await self.context_assembler.build(state, self.tools.specs())
            tracker.budget = self.budget
            prompt_ctx.ephemeral_tail.append(tracker.meter_line())
            await self._emit(state, EventKind.CONTEXT_BUILT, prompt_ctx.manifest)

            pre_decision = await self.hooks.run_before_model(state, prompt_ctx, emit=self._emitter(state))
            if await self._apply_control_decision(state, pre_decision):
                if state.status == RunStatus.NEED_HUMAN:
                    await self._save_checkpoint(state, prompt_ctx.manifest)
                return

            response = await self._call_model(state, prompt_ctx, cancel)
            tracker.record_turn(state.turn, response.usage)
            state.usage = tracker.usage
            state.last_input_tokens = tracker.last_input_tokens
            state.last_cached_tokens = tracker.last_cached_tokens

            post_decision = await self.hooks.run_after_model(state, response, emit=self._emitter(state))
            if post_decision.action == HookAction.RETRY_TURN:
                state.messages.append(Message.assistant(response.text, turn=state.turn))
                state.messages.append(Message.user(str(post_decision.payload or post_decision.reason), turn=state.turn))
                await self._save_checkpoint(state, prompt_ctx.manifest)
                continue
            if await self._apply_control_decision(state, post_decision):
                if state.status == RunStatus.NEED_HUMAN:
                    await self._save_checkpoint(state, prompt_ctx.manifest)
                return

            state.messages.append(
                Message.assistant(response.text, tool_calls=response.tool_calls, turn=state.turn)
            )
            if not response.tool_calls:
                done = await self._run_verifiers(state, response.text, prompt_ctx.manifest)
                if done:
                    return
                continue

            state.pending_tool_calls = list(response.tool_calls)
            paused = await self._run_pending_tools(state, cancel)
            if paused:
                await self._save_checkpoint(state, prompt_ctx.manifest)
                return
            await self._save_checkpoint(state, prompt_ctx.manifest)

    async def _call_model(
        self, state: RunState, prompt_ctx: PromptContext, cancel: CancellationToken
    ) -> ProviderResponse:
        async def on_delta(chunk: str) -> None:
            if chunk:
                await self._emit(state, EventKind.MODEL_DELTA, {"turn": state.turn, "text": chunk})

        cache_key = (
            f"{state.thread_id}:{state.run_id}"
            if state.parent_run_id
            else state.thread_id
        )
        response = await self.provider.complete(
            prompt_ctx.system_prompt,
            prompt_ctx.messages,
            prompt_ctx.tool_specs,
            ephemeral_tail=prompt_ctx.ephemeral_tail,
            cache_key=cache_key,
            on_delta=on_delta,
            cancel=cancel,
        )
        await self._emit(
            state,
            EventKind.MODEL_COMPLETED,
            {
                "turn": state.turn,
                "finish_reason": response.finish_reason,
                "text": response.text,
                "reasoning_summary": str(response.metadata.get("reasoning_summary", "")),
                "tool_calls": [c.name for c in response.tool_calls],
                "usage": {
                    "input": response.usage.input_tokens,
                    "output": response.usage.output_tokens,
                    "cached": response.usage.cached_tokens,
                },
            },
        )
        return response

    async def _run_verifiers(
        self, state: RunState, final_text: str, manifest: dict[str, Any]
    ) -> bool:
        for verifier in self.verifiers:
            result = await verifier.verify(state)
            state.artifacts.extend(result.artifacts)
            await self._emit(
                state,
                EventKind.VERIFIER_CHECKED,
                {"verifier": verifier.name, "status": result.status.value, "message": result.message},
            )
            if result.status == VerifyStatus.PASS:
                continue
            if result.status == VerifyStatus.NEED_HUMAN:
                state.status = RunStatus.NEED_HUMAN
                state.outcome = RunOutcome.NEED_HUMAN
                state.final_text = result.message
                await self._emit(state, EventKind.HUMAN_REQUESTED, {"reason": result.message})
                await self._save_checkpoint(state, manifest)
                return True
            feedback = f"[Verifier '{verifier.name}' failed]: {result.message}"
            state.messages.append(Message.user(feedback, parts=result.parts, turn=state.turn))
            await self._save_checkpoint(state, manifest)
            return False

        state.finish(RunOutcome.SUCCESS, final_text)
        await self._save_checkpoint(state, manifest)
        return True

    async def _run_pending_tools(
        self, state: RunState, cancel: CancellationToken, approval: ApprovalRequest | None = None
    ) -> bool:
        remaining = list(state.pending_tool_calls)
        state.pending_tool_calls = []

        grant = (approval.hook_name, approval.tool_call) if approval else None
        if len(remaining) > 1 and all(self._is_read_only(c.name) for c in remaining):
            return await self._run_concurrent_reads(state, remaining, cancel, grant)

        for idx, call in enumerate(remaining):
            cancel.raise_if_cancelled()
            paused = await self._execute_one_tool(state, call, cancel, grant if idx == 0 else None, remaining[idx:])
            if paused:
                return True
        return False

    async def _run_concurrent_reads(
        self,
        state: RunState,
        calls: list[ToolCall],
        cancel: CancellationToken,
        grant: tuple[str, ToolCall] | None,
    ) -> bool:
        gated: list[tuple[ToolCall, HookDecision]] = []
        pause: tuple[ToolCall, HookDecision, list[ToolCall]] | None = None
        for idx, call in enumerate(calls):
            cancel.raise_if_cancelled()
            decision, updated = await self.hooks.run_before_tool(
                state, call, emit=self._emitter(state), approval=grant if idx == 0 else None,
            )
            if decision.action == HookAction.PAUSE_FOR_APPROVAL:
                pause = (updated, decision, [updated, *calls[idx + 1:]])
                break
            if await self._apply_control_decision(state, decision):
                if decision.action == HookAction.NEED_HUMAN:
                    await self._finish_paused_calls(state, [c for c, _ in gated] + calls[idx:], updated, decision.reason)
                return True
            gated.append((updated, decision))

        async def run_item(call: ToolCall, decision: HookDecision) -> ToolResult:
            if decision.action == HookAction.DENY:
                return ToolResult.error(f"Denied: {decision.reason}", call_id=call.id, name=call.name)
            return await self._invoke_tool(state, call, cancel)

        results = await asyncio.gather(*(run_item(c, d) for c, d in gated))
        for (call, _), raw_res in zip(gated, results, strict=True):
            final_res = await self.hooks.run_after_tool(state, call, raw_res, emit=self._emitter(state))
            await self._record_tool_result(state, final_res)
        if pause is not None:
            await self._pause_for_approval(state, *pause)
            return True
        return False

    async def _execute_one_tool(
        self,
        state: RunState,
        call: ToolCall,
        cancel: CancellationToken,
        grant: tuple[str, ToolCall] | None,
        tail: list[ToolCall],
    ) -> bool:
        decision, updated = await self.hooks.run_before_tool(state, call, emit=self._emitter(state), approval=grant)

        if decision.action == HookAction.PAUSE_FOR_APPROVAL:
            await self._pause_for_approval(state, updated, decision, [updated, *tail[1:]])
            return True
        if await self._apply_control_decision(state, decision):
            if decision.action == HookAction.NEED_HUMAN:
                await self._finish_paused_calls(state, tail, updated, decision.reason)
            return True

        if decision.action == HookAction.DENY:
            raw_res = ToolResult.error(f"Denied: {decision.reason}", call_id=updated.id, name=updated.name)
        else:
            raw_res = await self._invoke_tool(state, updated, cancel)

        final_res = await self.hooks.run_after_tool(state, updated, raw_res, emit=self._emitter(state))
        await self._record_tool_result(state, final_res)
        return False

    async def _invoke_tool(
        self, state: RunState, call: ToolCall, cancel: CancellationToken
    ) -> ToolResult:
        started = time.monotonic()
        await self._emit(
            state,
            EventKind.TOOL_STARTED,
            {"call_id": call.id, "tool": call.name, "arguments": dict(call.arguments)},
        )
        tool_impl = self.tools.get(call.name)
        if tool_impl is None:
            return ToolResult.error(f"Unknown tool: {call.name}", call_id=call.id, name=call.name)
        ctx = ToolContext(
            run_id=state.run_id,
            turn=state.turn,
            call_id=call.id,
            cancel=cancel,
            state=state,
            deps=state.deps,
        )
        try:
            res = await tool_impl.execute(call.arguments, ctx)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return ToolResult(
                call_id=res.call_id or call.id,
                name=res.name or call.name,
                parts=res.parts,
                artifacts=res.artifacts,
                is_error=res.is_error,
                metadata={**res.metadata, "duration_ms": elapsed_ms},
            )
        except RunCancelledError:
            raise
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return ToolResult.error(
                f"{type(exc).__name__}: {exc}",
                call_id=call.id,
                name=call.name,
                metadata={"duration_ms": elapsed_ms},
            )

    async def _record_tool_result(self, state: RunState, result: ToolResult) -> None:
        state.messages.append(Message.tool(result, turn=state.turn))
        for art in result.artifacts:
            state.artifacts.append(art)
            await self._emit(
                state,
                EventKind.ARTIFACT_CREATED,
                {
                    "artifact_id": art.id,
                    "kind": art.kind,
                    "title": art.title,
                    "path": art.path,
                    "data": art.data,
                },
            )
        full_text = result.plain_text()
        await self._emit(
            state,
            EventKind.TOOL_COMPLETED,
            {
                "call_id": result.call_id,
                "tool": result.name,
                "is_error": result.is_error,
                "duration_ms": int(result.metadata.get("duration_ms", 0)),
                "preview": full_text[:240],
                "output": full_text[:8000],
            },
        )

    async def _pause_for_approval(
        self,
        state: RunState,
        call: ToolCall,
        decision: HookDecision,
        remaining: list[ToolCall],
    ) -> None:
        risk = str(decision.payload.get("risk", "medium")) if isinstance(decision.payload, dict) else "medium"
        req = ApprovalRequest(
            id=new_id("apr"),
            run_id=state.run_id,
            tool_call=call,
            reason=decision.reason,
            risk=risk,
            hook_name=decision.hook_name,
        )
        state.status = RunStatus.WAITING_APPROVAL
        state.pending_approval = req
        state.pending_tool_calls = remaining
        await self._emit(
            state,
            EventKind.APPROVAL_REQUESTED,
            {"approval_id": req.id, "call_id": call.id, "tool": call.name, "reason": req.reason, "risk": risk},
        )

    async def _finish_paused_calls(self, state: RunState, calls: list[ToolCall], paused: ToolCall, reason: str) -> None:
        for call in calls:
            result = ToolResult.ok(reason, call_id=call.id, name=call.name) if call.id == paused.id else ToolResult.error(
                "Skipped while waiting for human input; call again after resuming.", call_id=call.id, name=call.name,
            )
            await self._record_tool_result(state, result)

    async def _apply_control_decision(self, state: RunState, decision: HookDecision) -> bool:
        if decision.action == HookAction.STOP:
            outcome = RunOutcome.SUCCESS if isinstance(decision.payload, dict) and decision.payload.get("outcome") == "success" else RunOutcome.FAILURE
            state.finish(outcome, text=decision.reason if outcome == RunOutcome.SUCCESS else "", error=None if outcome == RunOutcome.SUCCESS else decision.reason)
            return True
        if decision.action == HookAction.NEED_HUMAN:
            state.status = RunStatus.NEED_HUMAN
            state.outcome = RunOutcome.NEED_HUMAN
            state.final_text = decision.reason
            await self._emit(state, EventKind.HUMAN_REQUESTED, {"reason": decision.reason})
            return True
        return False

    async def _drain_steers(self, state: RunState) -> None:
        while state.pending_steers:
            text = state.pending_steers.popleft()
            state.messages.append(
                Message(role="user", parts=(TextPart(text),), turn=state.turn, metadata={"steer": True})
            )
            await self._emit(state, EventKind.STEER_RECEIVED, {"turn": state.turn, "text": text})

    async def _save_checkpoint(self, state: RunState, manifest: dict[str, Any]) -> None:
        cp = Checkpoint(
            run_id=state.run_id,
            turn=state.turn,
            event_seq=state.last_event_seq,
            status=state.status,
            state_snapshot=snapshot_run(state),
            context_manifest=manifest,
        )
        await self.store.save_checkpoint(cp)
        await self._emit(state, EventKind.CHECKPOINT_SAVED, {"turn": state.turn, "event_seq": cp.event_seq})

    def _is_read_only(self, tool_name: str) -> bool:
        impl = self.tools.get(tool_name)
        return impl is not None and impl.spec.read_only

    def _emitter(self, state: RunState) -> Any:
        async def emit(kind: EventKind, payload: dict[str, Any]) -> None:
            await self._emit(state, kind, payload)

        return emit

    async def _emit(self, state: RunState, kind: EventKind, payload: dict[str, Any]) -> RunEvent:
        event = await self.store.append_event(state.run_id, kind, payload)
        state.last_event_seq = event.seq
        await self.hooks.emit_event(event)
        await self.event_bus.publish(event)
        return event

    @staticmethod
    def result_for_state(state: RunState) -> RunResult:
        return RunResult(
            run_id=state.run_id,
            status=state.status,
            outcome=state.outcome,
            final_text=state.final_text,
            error=state.error,
            turns=state.turn,
            usage=state.usage,
            artifacts=tuple(state.artifacts),
            pending_approval=state.pending_approval,
        )
