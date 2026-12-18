"""Typed event model and async EventBus for observability, persistence, and UI projection."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from nanotask.core.types import utc_now_iso


class EventKind(StrEnum):
    RUN_STARTED = "run.started"
    USER_MESSAGE = "user.message"
    TURN_STARTED = "turn.started"
    CONTEXT_BUILT = "context.built"
    MODEL_DELTA = "model.delta"
    MODEL_COMPLETED = "model.completed"
    HOOK_DECISION = "hook.decision"
    TOOL_STARTED = "tool.started"
    TOOL_COMPLETED = "tool.completed"
    ARTIFACT_CREATED = "artifact.created"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RESOLVED = "approval.resolved"
    HUMAN_REQUESTED = "human.requested"
    STEER_RECEIVED = "steer.received"
    VERIFIER_CHECKED = "verifier.checked"
    CHECKPOINT_SAVED = "checkpoint.saved"
    RUN_FINISHED = "run.finished"
    ERROR_RAISED = "error.raised"


@dataclass(frozen=True, slots=True)
class RunEvent:
    run_id: str
    seq: int
    kind: EventKind
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "seq": self.seq,
            "kind": self.kind.value,
            "payload": self.payload,
            "timestamp": self.timestamp,
        }


EventListener = Callable[[RunEvent], Awaitable[None] | None]


class EventBus:
    """In-process fan-out bus for stored run events (does not invent sequence numbers)."""

    def __init__(self) -> None:
        self._listeners: list[EventListener] = []
        self._queues: set[asyncio.Queue[RunEvent | None]] = set()

    def add_listener(self, listener: EventListener) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: EventListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    async def publish(self, event: RunEvent) -> None:
        for listener in tuple(self._listeners):
            outcome = listener(event)
            if outcome is not None:
                await outcome
        for queue in tuple(self._queues):
            await queue.put(event)

    async def close(self) -> None:
        for queue in tuple(self._queues):
            await queue.put(None)

    async def subscribe(self, *, run_id: str | None = None) -> AsyncIterator[RunEvent]:
        queue: asyncio.Queue[RunEvent | None] = asyncio.Queue()
        self._queues.add(queue)
        try:
            while True:
                event = await queue.get()
                if event is None:
                    break
                if run_id is None or event.run_id == run_id:
                    yield event
        finally:
            self._queues.discard(queue)
