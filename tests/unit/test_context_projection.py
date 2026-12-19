"""Context instrumentation must produce identical live and replayed meters."""

from pathlib import Path

from nanotask.app import HarnessBuilder
from nanotask.core import (
    EventKind,
    Message,
    ProviderResponse,
    ReplayProvider,
    RunEvent,
    RunState,
    TokenUsage,
    ToolCall,
    ToolResult,
)
from nanotask.packs.context import CacheFirstContextAssembler, ContextPack
from nanotask.server.projection import UIProjection
from nanotask.storage import SQLiteStore


async def test_context_tools_project_live_and_replay() -> None:
    provider = ReplayProvider([
        ProviderResponse(
            tool_calls=(ToolCall(id="phase", name="mission_update", arguments={
                "goal": "Use UTC", "fold_completed_phase": True,
            }),),
            usage=TokenUsage(input_tokens=20, output_tokens=5, cached_tokens=10),
        ),
        ProviderResponse(text="Done", usage=TokenUsage(output_tokens=10)),
    ])
    harness = HarnessBuilder().with_provider(provider).with_pack(
        ContextPack(context_window_tokens=4096)
    ).build()
    live = UIProjection()
    observed: list[tuple[str, str, int]] = []

    def listener(event: RunEvent) -> None:
        live.apply_event(event)
        view = live.snapshot.runs[event.run_id]
        observed.append((event.kind.value, view.mission.goal if view.mission else "", view.context.compactions))

    harness.event_bus.add_listener(listener)
    await harness.start(
        "Use consistent timestamps", run_id="r",
        prior_messages=[Message.user("Earlier discussion", turn=0)],
    ).wait()
    run = live.snapshot.runs["r"]
    assert run.context.total_tokens == 35  # Cached tokens are already included in input.
    assert run.context.compactions == 1
    assert run.context.context_window_tokens == 4096
    assert run.context.cache_hit_pct == 50.0
    assert (EventKind.ARTIFACT_CREATED.value, "Use UTC", 0) in observed
    assert (EventKind.ARTIFACT_CREATED.value, "Use UTC", 1) in observed
    assert run.artifacts == []  # Context metadata does not clutter the artifact panel.

    replay = UIProjection().apply_events(await harness.store.list_events("r"))
    assert replay.runs["r"].context == run.context
    assert replay.runs["r"].mission == run.mission


async def test_read_only_nudge_changes_ephemeral_tail_only() -> None:
    assembler = CacheFirstContextAssembler()
    state = RunState(run_id="r", thread_id="t", turn=29, system_prompt="rules",
                     messages=[Message.user("prior evidence")], metadata={"read_only": True})
    early = await assembler.build(state, [])
    state.turn += 1
    late = await assembler.build(state, [])
    assert late.system_prompt == early.system_prompt == "rules"
    assert late.messages == early.messages == state.messages
    assert not early.ephemeral_tail
    assert "file paths and line-number evidence" in late.ephemeral_tail[-1]
    assert "mission_update(add_discoveries=...)" in late.ephemeral_tail[-1]
    state.metadata["read_only"] = False
    assert not (await assembler.build(state, [])).ephemeral_tail


async def test_l2_releases_a_batch_to_the_low_watermark() -> None:
    assembler = CacheFirstContextAssembler(context_window_tokens=128_000)
    results = [Message.tool(ToolResult.ok("x" * 10_000), turn=i) for i in range(1, 11)]
    recent = Message.tool(ToolResult.ok("y" * 10_000), turn=11)
    assistant = Message.assistant("evidence", turn=11)
    state = RunState(run_id="r", thread_id="t", turn=11, last_input_tokens=81_100,
                     messages=[*results, assistant, recent])
    context = await assembler.build(state, [])
    assert context.manifest["l2_cleared"] == 8
    assert 46 <= context.manifest["occupancy_pct"] <= 48
    assert state.messages[8:] == [*results[8:], assistant, recent]
    state.last_input_tokens = context.manifest["estimated_tokens"]
    state.turn += 1
    assert (await assembler.build(state, [])).manifest["l2_cleared"] == 0


async def test_ui_bounds_tool_output_without_truncating_stored_events(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "events.sqlite")
    try:
        live = UIProjection()
        output = "界" * 40_000
        started = await store.append_event("r", EventKind.TOOL_STARTED, {"call_id": "c", "tool": "read"})
        event = await store.append_event("r", EventKind.TOOL_COMPLETED, {
            "call_id": "c", "tool": "read", "output": output,
        })
        run = live.apply_events([started, event]).runs["r"]
        assert len(run.timeline[-1].output) == 32_768
        assert run.timeline[-1].output.endswith("... [truncated in live UI state; full output stored in run events]")
        assert run.tool_calls[-1].output == run.timeline[-1].output
        events = await store.list_events("r")
        assert events[-1].payload["output"] == event.payload["output"] == output
        assert UIProjection().apply_events(events).runs["r"] == run
    finally:
        store.close()


async def test_automatic_compaction_counts_changes_not_attempts() -> None:
    assembler = CacheFirstContextAssembler(context_window_tokens=100, tail_turns=1)
    state = RunState(run_id="r", thread_id="t", turn=1, messages=[Message.user("recent " * 200, turn=1)])
    state.pinned_facts.append("Initial")
    noop = await assembler.build(state, [])
    assert noop.manifest["l3_folded"] is False  # The entire prompt is still in the verbatim tail.
    state.pinned_facts.append("Later")
    assert noop.manifest["pinned_facts"] == ["Initial"]

    state.turn = 2
    state.messages.append(Message.user("next", turn=2))
    folded = await assembler.build(state, [])
    assert folded.manifest["l3_folded"] is True
    projection = UIProjection()
    snapshot = projection.apply_events([
        RunEvent("r", 1, EventKind.CONTEXT_BUILT, noop.manifest),
        RunEvent("r", 2, EventKind.CONTEXT_BUILT, folded.manifest),
        RunEvent("r", 3, EventKind.CONTEXT_BUILT, {**noop.manifest, "pinned_facts": ["Initial", "Later"], "l2_cleared": 4}),
    ])
    meter = snapshot.runs["r"].context
    assert meter.compactions == 2  # One L3 handoff and one L2 clearing pass.
    assert meter.pinned_facts == ["Initial", "Later"]


def test_resumed_run_clears_prior_error_in_projection() -> None:
    projection = UIProjection()
    snap = projection.apply_events([
        RunEvent("r1", 1, EventKind.RUN_STARTED, {"thread_id": "t1", "prompt": "hi"}),
        RunEvent("r1", 2, EventKind.ERROR_RAISED, {"kind": "ProviderTransportError", "message": "incomplete chunked read"}),
        RunEvent("r1", 3, EventKind.RUN_FINISHED, {"status": "failed", "outcome": "failure"}),
        RunEvent("r1", 4, EventKind.RUN_STARTED, {"thread_id": "t1", "resume_gen": 1}),
    ])
    assert snap.runs["r1"].status == "running"
    assert snap.runs["r1"].error == ""
    assert snap.runs["r1"].outcome is None

    projection.apply_event(
        RunEvent("r1", 5, EventKind.RUN_FINISHED, {"status": "completed", "outcome": "success"})
    )
    assert projection.snapshot.runs["r1"].status == "completed"
    assert projection.snapshot.runs["r1"].error == ""
