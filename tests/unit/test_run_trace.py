"""Tests for Store-backed, metadata-only selfdev trace inspection."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest

from nanotask.app import coding_harness, minimal_harness
from nanotask.core import EventKind, ProviderResponse, ReplayProvider, ToolCall
from nanotask.packs.selfdev.trace import MAX_TRACE_LIMIT, read_run_trace
from nanotask.storage import InMemoryStore, SQLiteStore


async def test_trace_orders_and_pages_events_without_replaying_transcript() -> None:
    store = InMemoryStore()
    run_id = "run_trace"
    await store.append_event(run_id, EventKind.RUN_STARTED, {
        "thread_id": "thread_owner", "turn": 0, "prompt": "private prompt", "system_prompt": "hidden rules",
    })
    await store.append_event(run_id, EventKind.MODEL_DELTA, {"text": "private delta"})
    await store.append_event(run_id, EventKind.MODEL_COMPLETED, {
        "turn": 1, "text": "private response", "reasoning_summary": "private summary",
        "usage": {"input": 123, "output": 9, "cached": 12, "secret": "private usage"},
    })
    await store.append_event(run_id, EventKind.TOOL_COMPLETED, {
        "tool": "exec", "call_id": "c1", "duration_ms": 7, "is_error": True,
        "output": "secret value", "preview": "secret preview", "arguments": {"path": "private"},
    })
    await store.append_event(run_id, EventKind.CONTEXT_BUILT, {
        "turn": 1, "estimated_tokens": 200, "pinned_facts": ["private fact"],
    })

    first = await read_run_trace(store, run_id, limit=2, thread_id="thread_owner")
    assert [event["seq"] for event in first["events"]] == [1, 3]
    assert first["events"][0]["payload"] == {"turn": 0}
    assert first["events"][1]["payload"] == {"turn": 1, "usage": {"input": 123, "output": 9, "cached": 12}}
    assert first["has_more"] is True
    summary = first["summary"]
    assert summary["total_turns"] == 1
    assert summary["peak_context_tokens"] == 200
    assert summary["cache_hit_rate"] == pytest.approx(12 / 123)
    assert summary["failed_tool_calls"] == summary["slowest_tools"]
    assert summary["slowest_tools"][0]["duration_ms"] == 7
    assert first["next_after_seq"] == 3
    second = await read_run_trace(store, run_id, after_seq=first["next_after_seq"], limit=2)
    assert [event["seq"] for event in second["events"]] == [4, 5]
    assert second["events"][0]["payload"] == {"tool": "exec", "call_id": "c1", "duration_ms": 7, "is_error": True}
    assert second["events"][1]["payload"] == {"turn": 1, "estimated_tokens": 200}
    assert second["has_more"] is False
    empty = await read_run_trace(store, run_id, after_seq=5)
    assert empty == {"run_id": run_id, "summary": summary, "events": [], "next_after_seq": 5, "has_more": False}
    assert len(await store.list_events(run_id)) == 5


async def test_trace_clamps_limit_and_rejects_invalid_or_out_of_scope_queries() -> None:
    store = InMemoryStore()
    for i in range(MAX_TRACE_LIMIT + 1):
        await store.append_event("run_other", EventKind.TURN_STARTED, {"turn": i})
    trace = await read_run_trace(store, "run_other", limit=10000)
    assert len(trace["events"]) == MAX_TRACE_LIMIT
    assert trace["has_more"] is True
    with pytest.raises(ValueError, match="invalid run_id"):
        await read_run_trace(store, "../other")
    with pytest.raises(ValueError, match="after_seq"):
        await read_run_trace(store, "run_other", after_seq=-1)
    with pytest.raises(ValueError, match="after_seq"):
        await read_run_trace(store, "run_other", after_seq=1 << 63)
    with pytest.raises(ValueError, match="limit"):
        await read_run_trace(store, "run_other", limit=0)
    with pytest.raises(ValueError, match="run not found in the current thread"):
        await read_run_trace(store, "run_other", thread_id="thread_current")


async def test_trace_drops_invalid_metric_types_and_scrubs_labels() -> None:
    store = InMemoryStore()
    run_id = "run_metadata"
    await store.append_event(run_id, EventKind.CONTEXT_BUILT, {
        "estimated_tokens": "private text", "occupancy_pct": float("nan"), "message_count": 3,
    })
    await store.append_event(run_id, EventKind.TOOL_COMPLETED, {
        "tool": "token=privatevalue", "call_id": "c" * 300, "is_error": 1, "duration_ms": 90,
    })
    trace = await read_run_trace(store, run_id)
    assert trace["events"][0]["payload"] == {"message_count": 3}
    assert trace["events"][1]["payload"] == {
        "tool": "token=[REDACTED]", "call_id": "c" * 96, "duration_ms": 90,
    }


@pytest.mark.parametrize("explicit_store", [False, True])
async def test_coding_read_only_preset_inspects_own_store(tmp_path: Path, explicit_store: bool) -> None:
    store = InMemoryStore() if explicit_store else None
    provider = ReplayProvider([
        ProviderResponse(tool_calls=[ToolCall(id="trace", name="inspect_run_trace", arguments={})]),
        ProviderResponse(text="done"),
    ])
    harness = coding_harness(tmp_path, provider=provider, store=store, read_only=True, self_dev_enabled=True)
    impl = harness.engine.tools.get("inspect_run_trace")
    assert impl is not None and impl.spec.read_only
    if store is not None:
        assert harness.store is store
    await harness.run("private prompt", run_id="run_current", thread_id="thread_current")
    events = await harness.store.list_events("run_current")
    call = next(event for event in events if event.kind == EventKind.TOOL_COMPLETED)
    result = json.loads(call.payload["output"])
    assert not call.payload["is_error"]
    assert result["run_id"] == "run_current"
    assert result["events"][0]["kind"] == EventKind.RUN_STARTED
    assert "private prompt" not in call.payload["output"]
    trace = await read_run_trace(harness.store, "run_current")
    assert trace["summary"]["checkpoint"]["turn"] == 2
    assert trace["summary"]["status"] == "completed"


async def test_tool_reads_persisted_same_thread_runs_but_not_other_threads(tmp_path: Path) -> None:
    db_path = tmp_path / "runs.sqlite3"
    with closing(SQLiteStore(db_path)) as store:
        for run, thread in [("run_prior", "thread_current"), ("run_private", "thread_other")]:
            await store.append_event(run, EventKind.RUN_STARTED, {"thread_id": thread})
            await store.append_event(run, EventKind.RUN_FINISHED, {"status": "completed"})
    provider = ReplayProvider([
        ProviderResponse(tool_calls=[
            ToolCall(id="prior", name="inspect_run_trace", arguments={"run_id": "run_prior", "after_seq": 1}),
            ToolCall(id="private", name="inspect_run_trace", arguments={"run_id": "run_private"}),
            ToolCall(id="missing", name="inspect_run_trace", arguments={"run_id": "run_missing"}),
        ]),
        ProviderResponse(text="done"),
    ])
    with closing(SQLiteStore(db_path)) as store:
        harness = coding_harness(tmp_path, provider=provider, store=store, self_dev_enabled=True)
        await harness.run("inspect", run_id="run_current", thread_id="thread_current")
        events = await store.list_events("run_current")
        assert len(await store.list_events("run_prior")) == 2
    results = {event.payload["call_id"]: event.payload for event in events if event.kind == EventKind.TOOL_COMPLETED}
    assert not results["prior"]["is_error"]
    assert [row["seq"] for row in json.loads(results["prior"]["output"])["events"]] == [2]
    for denied in ("private", "missing"):
        assert results[denied]["is_error"]
        assert results[denied]["output"] == "run not found in the current thread"


def test_minimal_preset_does_not_mount_selfdev(tmp_path: Path) -> None:
    harness = minimal_harness(tmp_path, provider=ReplayProvider([]))
    assert harness.engine.tools.get("inspect_run_trace") is None
