"""Bounded metadata views over stored run events (not a transcript export)."""

from __future__ import annotations

import math
import re
from typing import Any

from nanotask.core import Checkpoint, EventKind, RunEvent, Store
from nanotask.platform import SecretRedactor

DEFAULT_TRACE_LIMIT = 20
MAX_TRACE_LIMIT = 50
_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_LABEL_LIMIT = 96
# Event cursors must fit in the signed integer used by the SQLite store.
_MAX_SEQ = (1 << 63) - 1

# Payloads are persisted before or outside the tool-output privacy hook. Never
# forward arbitrary nested values, prose, prompts, arguments, or tool results.
_FIELDS: dict[EventKind, tuple[str, ...]] = {
    EventKind.RUN_STARTED: ("turn", "resume_gen"),
    EventKind.TURN_STARTED: ("turn",),
    EventKind.CONTEXT_BUILT: (
        "turn", "estimated_tokens", "context_window_tokens", "occupancy_pct",
        "last_real_input_tokens", "last_cached_tokens", "message_count",
        "decayed_images", "l2_cleared", "l3_folded", "total_tokens", "compactions",
    ),
    EventKind.MODEL_COMPLETED: ("turn", "finish_reason"),
    EventKind.HOOK_DECISION: ("stage", "hook", "action", "tool"),
    EventKind.TOOL_STARTED: ("call_id", "tool"),
    EventKind.TOOL_COMPLETED: ("call_id", "tool", "is_error", "duration_ms"),
    EventKind.ARTIFACT_CREATED: ("artifact_id", "kind"),
    EventKind.APPROVAL_REQUESTED: ("approval_id", "call_id", "tool", "risk"),
    EventKind.APPROVAL_RESOLVED: ("approval_id", "call_id", "tool", "approved"),
    EventKind.VERIFIER_CHECKED: ("verifier", "status"),
    EventKind.CHECKPOINT_SAVED: ("turn", "event_seq"),
    EventKind.RUN_FINISHED: ("status", "outcome"),
    EventKind.ERROR_RAISED: ("kind",),
}
_LABEL_FIELDS = frozenset({
    "finish_reason", "stage", "hook", "action", "tool", "call_id", "artifact_id", "kind",
    "approval_id", "risk", "verifier", "status", "outcome",
})
_BOOL_FIELDS = frozenset({"is_error", "approved"})
_NUMBER_FIELDS = frozenset({"occupancy_pct", "duration_ms"})


def _trace_row(event: RunEvent, redactor: SecretRedactor) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key in _FIELDS.get(event.kind, ()):
        value = event.payload.get(key)
        if key in _LABEL_FIELDS:
            if isinstance(value, str):
                payload[key] = redactor.redact_text(value)[:_LABEL_LIMIT]
        elif key in _BOOL_FIELDS:
            if type(value) is bool:
                payload[key] = value
        elif type(value) is int or (
            key in _NUMBER_FIELDS and isinstance(value, float) and math.isfinite(value)
        ):
            payload[key] = value
    if event.kind == EventKind.MODEL_COMPLETED:
        usage = event.payload.get("usage")
        if isinstance(usage, dict):
            payload["usage"] = {
                key: usage[key] for key in ("input", "output", "cached") if type(usage.get(key)) is int
            }
    return {"seq": event.seq, "kind": event.kind.value, "timestamp": event.timestamp, "payload": payload}


async def read_run_trace(
    store: Store,
    run_id: str,
    *,
    after_seq: int = 0,
    limit: int = DEFAULT_TRACE_LIMIT,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Read a forward page of trace metadata; authorize the run before unscoped use.

    A supplied thread ID restricts access to a run whose start event proves
    membership in that thread. Model deltas are omitted; cursors use store seqs.
    """
    if not isinstance(run_id, str) or _RUN_ID.fullmatch(run_id) is None:
        raise ValueError("invalid run_id")
    if type(after_seq) is not int or not 0 <= after_seq <= _MAX_SEQ:
        raise ValueError("after_seq must be a non-negative signed 64-bit integer")
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    limit = min(limit, MAX_TRACE_LIMIT)

    events = await store.list_events(run_id)
    if thread_id is not None:
        start = next((event for event in events if event.kind == EventKind.RUN_STARTED), None)
        if start is None or start.payload.get("thread_id") != thread_id:
            raise ValueError("run not found in the current thread")

    page: list[dict[str, Any]] = []
    redactor = SecretRedactor()
    has_more = False
    for event in events:
        if event.seq <= after_seq or event.kind == EventKind.MODEL_DELTA:
            continue
        if len(page) == limit:
            has_more = True
            break
        page.append(_trace_row(event, redactor))
    checkpoint = await store.load_latest_checkpoint(run_id)
    return {
        "run_id": run_id,
        "summary": _summarize(events, checkpoint, redactor),
        "events": page,
        "next_after_seq": page[-1]["seq"] if page else after_seq,
        "has_more": has_more,
    }


def _summarize(
    events: list[RunEvent], checkpoint: Checkpoint | None, redactor: SecretRedactor
) -> dict[str, Any]:
    turns = checkpoint.turn if checkpoint else 0
    status = checkpoint.status.value if checkpoint else "unknown"
    errors: list[str] = []
    calls: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    input_tokens = cached_tokens = peak_tokens = 0
    for event in events:
        p = event.payload
        metrics = _trace_row(event, redactor)["payload"]
        turns = max(turns, metrics.get("turn", 0))
        if event.kind in (EventKind.RUN_STARTED, EventKind.RUN_FINISHED):
            if not checkpoint or event.seq >= checkpoint.event_seq:
                status = metrics.get("status", "running" if event.kind == EventKind.RUN_STARTED else status)
        elif event.kind == EventKind.ERROR_RAISED and isinstance(p.get("message"), str):
            errors.append(redactor.redact_text(p["message"])[:240])
        elif event.kind == EventKind.TOOL_COMPLETED:
            call = {**metrics, "seq": event.seq}
            calls.append(call)
            if metrics.get("is_error") is True:
                failed.append(call)
        elif event.kind == EventKind.CONTEXT_BUILT:
            peak_tokens = max(peak_tokens, metrics.get("estimated_tokens", 0))
        elif event.kind == EventKind.MODEL_COMPLETED:
            usage = metrics.get("usage", {})
            input_tokens += max(0, usage.get("input", 0))
            cached_tokens += max(0, usage.get("cached", 0))
    return {
        "total_turns": turns,
        "status": status,
        "error_messages": errors[-10:],
        "failed_tool_count": len(failed),
        "failed_tool_calls": failed[-10:],
        "slowest_tools": sorted(calls, key=lambda row: row.get("duration_ms", 0), reverse=True)[:5],
        "peak_context_tokens": peak_tokens,
        "cache_hit_rate": min(1.0, cached_tokens / input_tokens) if input_tokens else None,
        "checkpoint": {"turn": checkpoint.turn, "event_seq": checkpoint.event_seq} if checkpoint else None,
    }
