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
            tool_calls=(ToolCall(id="pin1", name="pin_fact", arguments={"fact": "  Use UTC  "}),),
            usage=TokenUsage(input_tokens=20, output_tokens=5, cached_tokens=8),
        ),
        ProviderResponse(
            tool_calls=(ToolCall(id="pin2", name="pin_fact", arguments={"fact": "Use UTC"}),),
        ),
        ProviderResponse(
            tool_calls=(ToolCall(id="fold", name="context_checkpoint", arguments={"summary": "Keep UTC"}),),
            usage=TokenUsage(input_tokens=24, output_tokens=6, cached_tokens=12),
        ),
        ProviderResponse(
            tool_calls=(ToolCall(id="phase", name="mission_update", arguments={"fold_completed_phase": True}),),
        ),
        ProviderResponse(text="Done", usage=TokenUsage(output_tokens=10)),
    ])
    harness = HarnessBuilder().with_provider(provider).with_pack(
        ContextPack(context_window_tokens=4096, legacy_tools=True)
    ).build()
    live = UIProjection()
    observed: list[tuple[str, list[str], int]] = []

    def listener(event: RunEvent) -> None:
        live.apply_event(event)
        view = live.snapshot.runs[event.run_id].context
        observed.append((event.kind.value, list(view.pinned_facts), view.compactions))

    harness.event_bus.add_listener(listener)
    await harness.run("Use consistent timestamps", run_id="r")
    run = live.snapshot.runs["r"]
    assert run.context.total_tokens == 65  # Cached tokens are already included in input.
    assert run.context.compactions == 2
    assert run.context.pinned_facts == ["Use UTC"]
    assert run.context.context_window_tokens == 4096
    assert run.context.cache_hit_pct == 50.0
    assert (EventKind.ARTIFACT_CREATED.value, ["Use UTC"], 0) in observed
    assert (EventKind.ARTIFACT_CREATED.value, ["Use UTC"], 1) in observed
    assert (EventKind.ARTIFACT_CREATED.value, ["Use UTC"], 2) in observed
    assert run.artifacts == []  # Context metadata does not clutter the artifact panel.

    replay = UIProjection().apply_events(await harness.store.list_events("r"))
    assert replay.runs["r"].context == run.context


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
        RunEvent("r", 3, EventKind.CONTEXT_BUILT, {"l2_cleared": 4}),  # Legacy log.
    ])
    meter = snapshot.runs["r"].context
    assert meter.compactions == 2  # One L3 handoff and one L2 clearing pass.
    assert meter.pinned_facts == ["Initial", "Later"]
