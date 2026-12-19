"""Context instrumentation must produce identical live and replayed meters."""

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
)
from nanotask.packs.context import CacheFirstContextAssembler, ContextPack
from nanotask.server.projection import UIProjection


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
