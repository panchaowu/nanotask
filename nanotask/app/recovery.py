"""Load a recovery boundary without replaying events or inferring external tool effects."""

from __future__ import annotations

from nanotask.core import EventKind, RunState, RunStatus, Store
from nanotask.core.checkpoint import restore_run

_RETRYABLE_EVENTS = frozenset({
    EventKind.RUN_STARTED,
    EventKind.TURN_STARTED,
    EventKind.CONTEXT_BUILT,
    EventKind.MODEL_DELTA,
    EventKind.MODEL_COMPLETED,
    EventKind.HOOK_DECISION,
    EventKind.ERROR_RAISED,
})
_RESUMABLE_STATUSES = {RunStatus.RUNNING, RunStatus.WAITING_APPROVAL, RunStatus.NEED_HUMAN}
_RUN_ABORTED = {RunStatus.FAILED.value, RunStatus.CANCELLED.value, RunStatus.INTERRUPTED.value}


async def load_recovery_state(store: Store, run_id: str) -> RunState:
    checkpoint = await store.load_latest_checkpoint(run_id)
    if checkpoint is None:
        raise ValueError(f"run {run_id!r} has no checkpoint")
    if checkpoint.run_id != run_id or checkpoint.status not in _RESUMABLE_STATUSES:
        raise ValueError(f"run {run_id!r} has no resumable checkpoint")
    try:
        state = restore_run(checkpoint)
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError(f"cannot restore checkpoint for {run_id!r}: {exc}") from exc

    # Read the boundary event as well, so a truncated log cannot reuse sequence numbers.
    after = max(0, checkpoint.event_seq - 1)
    events = await store.list_events(run_id, after_seq=after)
    if checkpoint.event_seq:
        if not events or events[0].seq != checkpoint.event_seq:
            raise ValueError("checkpoint event is missing from the run log")
        events = events[1:]
    for event in events:
        if event.run_id != run_id or event.seq != state.last_event_seq + 1:
            raise ValueError("run log is not contiguous after the checkpoint")
        if event.kind == EventKind.CHECKPOINT_SAVED:
            safe = (event.seq == checkpoint.event_seq + 1 and
                    event.payload.get("event_seq") == checkpoint.event_seq and
                    event.payload.get("turn") == checkpoint.turn)
        elif event.kind == EventKind.RUN_FINISHED:
            safe = event.payload.get("status") in _RUN_ABORTED
        else:
            safe = event.kind in _RETRYABLE_EVENTS
        if not safe:
            raise ValueError(f"cannot safely resume: {event.kind.value} after checkpoint (seq {event.seq})")
        if event.kind == EventKind.RUN_STARTED:
            state.resume_generation = max(state.resume_generation, int(event.payload.get("resume_gen", 0)))
        state.last_event_seq = event.seq
    return state
