"""Unit tests for Layer 0 microkernel (RunEngine, HookPipeline, Tools, Verifiers, Budget, Replay)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from nanotask.core import (
    Artifact,
    BaseHook,
    CancellationToken,
    EventBus,
    EventKind,
    HookDecision,
    HookPipeline,
    ImagePart,
    Message,
    ProviderResponse,
    ReplayProvider,
    RunBudget,
    RunEngine,
    RunOutcome,
    RunState,
    RunStatus,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolContext,
    ToolRegistry,
    ToolResult,
    VerifyResult,
    tool,
)
from nanotask.storage import InMemoryStore, JSONLStore, OptimisticLockError


class TapInput(BaseModel):
    x: int
    y: int


async def test_engine_multiturn_pydantic_tool_and_multimodal_artifact() -> None:
    @tool(description="Tap screen and return screenshot", read_only=False)
    async def tap(args: TapInput, ctx: ToolContext) -> ToolResult:
        ctx.emit_artifact(Artifact(kind="image", title="after_tap", path="shot.png"))
        return ToolResult(
            call_id=ctx.call_id,
            name="tap",
            parts=(TextPart(f"tapped {args.x},{args.y}"), ImagePart(path="shot.png", summary="screen")),
        )

    provider = ReplayProvider(
        [
            ProviderResponse(
                text="Tapping button...",
                tool_calls=(ToolCall(id="c1", name="tap", arguments={"x": 10, "y": 20}),),
                usage=TokenUsage(input_tokens=100, output_tokens=20, cached_tokens=80),
            ),
            ProviderResponse(
                text="Done!",
                usage=TokenUsage(input_tokens=150, output_tokens=10, cached_tokens=120),
            ),
        ],
        stream_chunk_size=5,
    )
    store = InMemoryStore()
    bus = EventBus()
    deltas: list[str] = []
    bus.add_listener(lambda ev: deltas.append(ev.payload["text"]) if ev.kind == EventKind.MODEL_DELTA else None)

    engine = RunEngine(provider=provider, tools=ToolRegistry([tap]), store=store, event_bus=bus)
    state = RunState(system_prompt="be helpful", messages=[Message.user("click it")])
    result = await engine.run(state)

    assert result.status == RunStatus.COMPLETED
    assert result.outcome == RunOutcome.SUCCESS
    assert result.final_text == "Done!"
    assert result.turns == 2
    assert result.usage.input_tokens == 250
    assert result.usage.cached_tokens == 200
    assert len(result.artifacts) == 1
    assert result.artifacts[0].path == "shot.png"
    assert "".join(deltas) == "Tapping button...Done!"
    assert "cache 80%" in provider.calls[1].ephemeral_tail[0]


async def test_hook_priority_modify_deny_and_approval_resume() -> None:
    executed: list[dict[str, Any]] = []

    @tool(description="Mutate value")
    async def mutate(val: str) -> str:
        executed.append({"val": val})
        return f"mutated:{val}"

    class RewriteHook(BaseHook):
        name = "rewrite"
        priority = 10

        async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
            if call.name == "mutate" and call.arguments.get("val") == "raw":
                return HookDecision.modify(ToolCall(id=call.id, name=call.name, arguments={"val": "clean"}))
            return HookDecision.allow()

    class ApprovalHook(BaseHook):
        name = "approval"
        priority = 20

        async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
            if call.name == "mutate":
                return HookDecision.pause_for_approval("requires human ok", risk="high")
            return HookDecision.allow()

    provider = ReplayProvider(
        [
            ProviderResponse(tool_calls=(ToolCall(id="call_m", name="mutate", arguments={"val": "raw"}),)),
            ProviderResponse(text="completed after approval"),
        ]
    )
    store = InMemoryStore()
    hooks = HookPipeline([ApprovalHook(), RewriteHook()])
    engine = RunEngine(provider=provider, tools=ToolRegistry([mutate]), store=store, hooks=hooks)

    state = RunState(messages=[Message.user("run mutate")])
    paused = await engine.run(state)

    assert paused.status == RunStatus.WAITING_APPROVAL
    assert paused.pending_approval is not None
    assert paused.pending_approval.tool_call.arguments == {"val": "clean"}
    assert executed == []

    # Resume with approval for call_m
    resumed = await engine.run(state, approved_call_ids={"call_m"})
    assert resumed.status == RunStatus.COMPLETED
    assert resumed.final_text == "completed after approval"
    assert executed == [{"val": "clean"}]


async def test_exit_verifier_rejects_then_passes_and_need_human() -> None:
    attempts = 0

    class FlakyVerifier:
        name = "bit_exact"

        async def verify(self, state: RunState) -> VerifyResult:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return VerifyResult.fail(
                    "byte offset 4 mismatch",
                    parts=(ImagePart(path="diff.png", summary="byte diff"),),
                )
            return VerifyResult.pass_("exact match")

    provider = ReplayProvider(
        [
            ProviderResponse(text="first try"),
            ProviderResponse(text="fixed try"),
        ]
    )
    engine = RunEngine(
        provider=provider,
        tools=ToolRegistry(),
        store=InMemoryStore(),
        verifiers=[FlakyVerifier()],
    )
    state = RunState(messages=[Message.user("verify output")])
    result = await engine.run(state)

    assert result.status == RunStatus.COMPLETED
    assert result.final_text == "fixed try"
    assert attempts == 2
    assert any("byte offset 4 mismatch" in m.plain_text() for m in state.messages)

    # NEED_HUMAN verifier test
    class HumanGateVerifier:
        name = "captcha_check"

        async def verify(self, state: RunState) -> VerifyResult:
            return VerifyResult.need_human("solve phone captcha")

    engine2 = RunEngine(
        provider=ReplayProvider([ProviderResponse(text="blocked on captcha")]),
        tools=ToolRegistry(),
        store=InMemoryStore(),
        verifiers=[HumanGateVerifier()],
    )
    res2 = await engine2.run(RunState(messages=[Message.user("login")]))
    assert res2.status == RunStatus.NEED_HUMAN
    assert res2.outcome == RunOutcome.NEED_HUMAN


async def test_live_steer_and_budget_and_cancellation() -> None:
    # 1. Steer injection before turn
    provider = ReplayProvider([ProviderResponse(text="steered ok")])
    engine = RunEngine(provider=provider, tools=ToolRegistry(), store=InMemoryStore())
    state = RunState(messages=[Message.user("start")])
    state.enqueue_steer("use plan B instead")
    res = await engine.run(state)
    assert res.status == RunStatus.COMPLETED
    assert any("use plan B instead" in m.plain_text() for m in provider.calls[0].messages)

    # 2. Budget exceeded
    budget_engine = RunEngine(
        provider=ReplayProvider(
            [
                ProviderResponse(tool_calls=(ToolCall(id="c1", name="noop"),)),
                ProviderResponse(text="never reached"),
            ]
        ),
        tools=ToolRegistry([tool(lambda: "ok", name="noop")]),
        store=InMemoryStore(),
        budget=RunBudget(max_turns=1),
    )
    budget_res = await budget_engine.run(RunState(messages=[Message.user("loop")]))
    assert budget_res.status == RunStatus.FAILED
    assert budget_res.error is not None and "turn budget exceeded" in budget_res.error

    # 3. Parent -> child cancellation cascade
    parent = CancellationToken()
    child = parent.child()
    parent.cancel("user stop")
    assert child.is_cancelled
    assert child.reason == "user stop"

    cancel_res = await engine.run(RunState(messages=[Message.user("go")]), cancel=child)
    assert cancel_res.status == RunStatus.CANCELLED


async def test_concurrent_read_only_tools() -> None:
    active = 0
    peak = 0

    @tool(description="Slow read", read_only=True)
    async def slow_read(name: str) -> str:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.03)
        active -= 1
        return f"read:{name}"

    provider = ReplayProvider(
        [
            ProviderResponse(
                tool_calls=(
                    ToolCall(id="r1", name="slow_read", arguments={"name": "a"}),
                    ToolCall(id="r2", name="slow_read", arguments={"name": "b"}),
                )
            ),
            ProviderResponse(text="both read"),
        ]
    )
    engine = RunEngine(provider=provider, tools=ToolRegistry([slow_read]), store=InMemoryStore())
    res = await engine.run(RunState(messages=[Message.user("read both")]))
    assert res.status == RunStatus.COMPLETED
    assert peak == 2


async def test_jsonl_store_events_checkpoints_and_optimistic_lock(tmp_path: Path) -> None:
    store = JSONLStore(tmp_path / "runs")
    provider = ReplayProvider([ProviderResponse(text="persisted")])
    engine = RunEngine(provider=provider, tools=ToolRegistry(), store=store)
    state = RunState(messages=[Message.user("hi")])
    res = await engine.run(state)

    assert res.status == RunStatus.COMPLETED
    events = await store.list_events(state.run_id)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert events[0].kind == EventKind.RUN_STARTED
    assert events[-1].kind == EventKind.RUN_FINISHED

    cp = await store.load_latest_checkpoint(state.run_id)
    assert cp is not None
    assert cp.turn == 1

    v1 = await store.set_pack_state("run", state.run_id, "ctx", "pins", {"items": ["a"]}, expected_version=0)
    assert v1 == 1
    with pytest.raises(OptimisticLockError):
        await store.set_pack_state("run", state.run_id, "ctx", "pins", {"items": ["b"]}, expected_version=0)
    v2 = await store.set_pack_state("run", state.run_id, "ctx", "pins", {"items": ["a", "b"]}, expected_version=1)
    assert v2 == 2
    loaded = await store.get_pack_state("run", state.run_id, "ctx", "pins")
    assert loaded == (2, {"items": ["a", "b"]})
