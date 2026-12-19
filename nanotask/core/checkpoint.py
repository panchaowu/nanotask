"""Versioned run snapshots. Runtime dependencies are deliberately never serialized."""

from __future__ import annotations

import json
from collections import deque
from dataclasses import asdict
from typing import Any, cast

from nanotask.core.types import (
    ApprovalRequest,
    Artifact,
    ArtifactRefPart,
    Checkpoint,
    ContentPart,
    ImagePart,
    Message,
    RunOutcome,
    RunState,
    RunStatus,
    TextPart,
    TokenUsage,
    ToolCall,
)


def snapshot_run(state: RunState) -> dict[str, Any]:
    sets = [key for key, value in state.pack_data.items() if isinstance(value, set)]
    body = {
        "version": 1,
        "thread_id": state.thread_id,
        "parent_run_id": state.parent_run_id,
        "system_prompt": state.system_prompt,
        "turn": state.turn,
        "status": state.status.value,
        "message_count": len(state.messages),
        "messages": [asdict(m) for m in state.messages],
        "artifacts": [asdict(a) for a in state.artifacts],
        "pinned_facts": state.pinned_facts,
        "usage": asdict(state.usage),
        "last_input_tokens": state.last_input_tokens,
        "last_cached_tokens": state.last_cached_tokens,
        "resume_generation": state.resume_generation,
        "pending_approval": asdict(state.pending_approval) if state.pending_approval else None,
        "pending_tool_calls": [asdict(c) for c in state.pending_tool_calls],
        "pending_steers": list(state.pending_steers),
        "pack_data": {key: sorted(value) if key in sets else value for key, value in state.pack_data.items()},
        "pack_sets": sets,
        "metadata": state.metadata,
        "outcome": state.outcome,
        "final_text": state.final_text,
        "error": state.error,
    }
    # Validate persistence and detach nested dictionaries from live state (also for memory stores).
    return cast(dict[str, Any], json.loads(json.dumps(body, allow_nan=False)))


def _part(data: dict[str, Any]) -> ContentPart:
    part_type: type[ContentPart] = {"text": TextPart, "image": ImagePart, "artifact_ref": ArtifactRefPart}[data["kind"]]
    return part_type(**data)


def _message(data: dict[str, Any]) -> Message:
    return Message(**{**data, "parts": tuple(map(_part, data["parts"])),
                      "tool_calls": tuple(ToolCall(**c) for c in data["tool_calls"])})


def restore_run(checkpoint: Checkpoint) -> RunState:
    data = checkpoint.state_snapshot
    if data.get("version") != 1:
        raise ValueError("unsupported checkpoint version")
    pending = [ToolCall(**c) for c in data["pending_tool_calls"]]
    raw = data["pending_approval"]
    approval = ApprovalRequest(**{**raw, "tool_call": ToolCall(**raw["tool_call"])}) if raw else None
    if checkpoint.status == RunStatus.WAITING_APPROVAL:
        if not approval or approval.run_id != checkpoint.run_id or not pending or approval.tool_call != pending[0]:
            raise ValueError("checkpoint has inconsistent pending approval")
    elif approval is not None or pending:
        raise ValueError("checkpoint has unresolved tools outside a paused run")
    messages = [_message(m) for m in data["messages"]]
    completed = {m.tool_call_id for m in messages if m.role == "tool" and m.turn == checkpoint.turn}
    if completed.intersection(c.id for c in pending):
        raise ValueError("checkpoint lists a completed tool as pending")
    return RunState(
        run_id=checkpoint.run_id, thread_id=data["thread_id"], parent_run_id=data["parent_run_id"],
        system_prompt=data["system_prompt"], status=checkpoint.status, turn=checkpoint.turn,
        last_event_seq=checkpoint.event_seq, resume_generation=data["resume_generation"],
        messages=messages, artifacts=[Artifact(**a) for a in data["artifacts"]],
        pinned_facts=list(data["pinned_facts"]), usage=TokenUsage(**data["usage"]),
        last_input_tokens=data["last_input_tokens"], last_cached_tokens=data["last_cached_tokens"],
        pending_approval=approval, pending_tool_calls=pending, pending_steers=deque(data["pending_steers"]),
        pack_data={**data["pack_data"], **{key: set(data["pack_data"][key]) for key in data["pack_sets"]}},
        metadata=dict(data["metadata"]), outcome=RunOutcome(data["outcome"]) if data["outcome"] else None,
        final_text=data["final_text"], error=data["error"],
    )
