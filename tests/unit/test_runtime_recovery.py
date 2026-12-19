"""Checkpoint recovery through the public SDK using a reopened durable store."""
from __future__ import annotations

from pathlib import Path

import pytest

from nanotask.app import (
    BootstrapResult,
    HarnessBuilder,
    HarnessProfile,
    RunSupervisor,
    WorkspaceBusyError,
)
from nanotask.core import (
    Artifact,
    ArtifactRefPart,
    EventKind,
    HookDecision,
    ImagePart,
    ProviderResponse,
    ReplayProvider,
    RunState,
    RunStatus,
    ToolCall,
    ToolContext,
    ToolResult,
    VerifyResult,
    tool,
)
from nanotask.core.hooks import BaseHook
from nanotask.core.types import TokenUsage
from nanotask.storage import SQLiteStore


class RequireApproval(BaseHook):
    name = "require_approval"

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        return HookDecision.pause_for_approval("please confirm") if call.name == "gated" else HookDecision.allow()


class DenyAfterApproval(BaseHook):
    name = "deny_after_approval"
    priority = 90

    async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
        return HookDecision.deny("current policy blocks this tool") if call.name == "gated" else HookDecision.allow()


@pytest.mark.parametrize("deny", [False, True])
@pytest.mark.parametrize("read_only", [False, True])
async def test_approval_recovery_preserves_state_and_never_replays(
    tmp_path: Path, deny: bool, read_only: bool,
) -> None:
    database = tmp_path / "runs.sqlite"
    calls: list[str] = []
    boot_calls: list[str] = []
    usage = TokenUsage(input_tokens=12, output_tokens=3, cached_tokens=7, reasoning_tokens=2)

    def bootstrap(state: RunState) -> BootstrapResult:
        boot_calls.append(state.run_id)
        assert state.pack_data["mission"]["goal"] == "test recovery"
        state.pack_data["dynamic_discovery"] = {"one"}
        return BootstrapResult(pinned_facts=("observed",))

    @tool(read_only=read_only)
    async def first() -> ToolResult:
        calls.append("first")
        art = Artifact(kind="test", title="written once")
        return ToolResult.ok("done", artifacts=(art,), parts=(ArtifactRefPart(art.id, art.title),))

    @tool(read_only=read_only)
    async def gated(ctx: ToolContext) -> str:
        calls.append("gated")
        assert ctx.deps["mode"] == "rebound"
        return "allowed"

    profile = HarnessProfile("test", system_prompt="original prompt", on_bootstrap=bootstrap)
    store = SQLiteStore(database)
    start = (HarnessBuilder().with_store(store).with_profile(profile).with_tool(first).with_tool(gated)
             .with_hook(RequireApproval()).with_provider(ReplayProvider([
                 ProviderResponse(usage=usage, tool_calls=(ToolCall("a", "first"), ToolCall("b", "gated"))),
             ])).build())
    supervisor = RunSupervisor()
    handle = supervisor.start(
        start, "run tools", parts=(ImagePart("example.png", data_b64="AA=="),),
        thread_id="thread-test", mission={"goal": "test recovery"}, pinned_facts=["seed"],
        metadata={"workspace": "example"}, deps={"mode": object()},
    )
    paused = await handle.wait()
    assert paused.status == RunStatus.WAITING_APPROVAL
    assert paused.pending_approval is not None and calls == ["first"]
    before = await store.list_events(handle.run_id)
    await start.close()
    store.close()

    store = SQLiteStore(database)
    supervisor = RunSupervisor()
    builder = (HarnessBuilder().with_store(store).with_profile(profile).with_tool(first).with_tool(gated)
               .with_hook(RequireApproval()).with_provider(ReplayProvider([ProviderResponse(text="final")])))
    if deny:
        builder.with_hook(DenyAfterApproval())
    resumed = builder.build()
    try:
        handle = await supervisor.resume_from_checkpoint(resumed, handle.run_id, deps={"mode": "rebound"})
        assert (await handle.wait()).pending_approval == paused.pending_approval
        assert await store.list_events(handle.run_id) == before
        assert handle.state.last_event_seq == before[-1].seq
        assert handle.state.turn == 1 and handle.state.usage == usage
        assert (handle.state.last_input_tokens, handle.state.last_cached_tokens) == (12, 7)
        assert handle.state.thread_id == "thread-test"
        assert handle.state.system_prompt == "original prompt"
        assert handle.state.messages[0].parts[-1] == ImagePart("example.png", data_b64="AA==")
        assert handle.state.messages[-1].tool_call_id == "a"
        assert handle.state.artifacts[0].title == "written once"
        assert handle.state.metadata == {"workspace": "example"}
        assert handle.state.pack_data == {"mission": {"goal": "test recovery"}, "dynamic_discovery": {"one"}}
        assert handle.state.pinned_facts == ["seed", "observed"]

        with pytest.raises(RuntimeError, match="matching pending"):
            handle.approve_and_resume("a")
        with pytest.raises(RuntimeError, match="need_human"):
            handle.provide_human_input_and_resume("not an approval")
        supervisor.guard.acquire("default", "competitor")
        with pytest.raises(WorkspaceBusyError):
            handle.approve_and_resume("b")
        assert handle.state.pending_approval == paused.pending_approval
        supervisor.guard.release("default", "competitor")

        handle.approve_and_resume("b")
        result = await handle.wait()
        assert result.status == RunStatus.COMPLETED and result.turns == 2
        assert handle.state.resume_generation == 1
        assert calls == (["first"] if deny else ["first", "gated"])
        assert boot_calls == [handle.run_id]
        events = await store.list_events(handle.run_id)
        assert events[:len(before)] == before
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert sum(e.kind == EventKind.USER_MESSAGE for e in events) == 1
        assert supervisor.guard.active_writer("default") is None
        with pytest.raises(ValueError, match="no resumable checkpoint"):
            await supervisor.resume(resumed, handle.run_id)
    finally:
        await resumed.close()
        store.close()


async def test_resume_model_only_tail_and_refuse_uncheckpointed_tools(tmp_path: Path) -> None:
    database = tmp_path / "runs.sqlite"
    store = SQLiteStore(database)
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([])).build()
    first = harness.start("recover from provider failure")
    second = harness.start("do not retry ambiguous tool actions")
    for handle in (first, second):
        with pytest.raises(Exception, match="exhausted"):
            await handle.wait()
    await store.append_event(second.run_id, EventKind.TOOL_STARTED, {"call_id": "unknown-commit"})
    await store.append_event(second.run_id, EventKind.TOOL_COMPLETED, {"call_id": "unknown-commit"})
    await harness.close()
    store.close()

    store = SQLiteStore(database)
    recovered = (HarnessBuilder().with_store(store)
                 .with_provider(ReplayProvider([ProviderResponse(text="recovered")])).build())
    supervisor = RunSupervisor()
    try:
        with pytest.raises(ValueError, match="tool.started after checkpoint"):
            await supervisor.resume(recovered, second.run_id)
        assert supervisor.guard.active_writer("default") is None
        handle = await supervisor.resume(recovered, first.run_id, prompt="updated guidance")
        assert (await handle.wait()).final_text == "recovered"
        events = await store.list_events(first.run_id)
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert [e.payload["resume_gen"] for e in events if e.kind == EventKind.RUN_STARTED] == [0, 1]
        assert [e.payload["text"] for e in events if e.kind == EventKind.STEER_RECEIVED] == ["updated guidance"]
        assert sum(e.kind == EventKind.USER_MESSAGE for e in events) == 1
    finally:
        await recovered.close()
        store.close()


async def test_recovered_human_pause_requires_explicit_input(tmp_path: Path) -> None:
    class NeedInput:
        name = "need_input"

        async def verify(self, state: RunState) -> VerifyResult:
            return VerifyResult.need_human("provide code")

    store = SQLiteStore(tmp_path / "runs.sqlite")
    harness = (HarnessBuilder().with_store(store).with_verifier(NeedInput())
               .with_provider(ReplayProvider([ProviderResponse(text="blocked")])).build())
    other = (HarnessBuilder().with_store(store)
             .with_provider(ReplayProvider([ProviderResponse(text="unblocked")])).build())
    try:
        original = harness.start("test")
        assert (await original.wait()).status == RunStatus.NEED_HUMAN
        restored = await other.resume(original.run_id, prompt="not human input")
        assert (await restored.wait()).final_text == "provide code"
        restored.provide_human_input_and_resume("operator input")
        result = await restored.wait()
        assert result.final_text == "unblocked" and result.turns == 2
        assert restored.state.messages[-3].metadata == {"human_input": True}
    finally:
        await harness.close()
        await other.close()
        store.close()
