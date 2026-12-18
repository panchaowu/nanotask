"""InMemoryStore: fast zero-IO store for unit tests and stateless SDK scripts."""

from __future__ import annotations

import copy
from typing import Any

from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import Checkpoint, RunState


class OptimisticLockError(RuntimeError):
    """Raised when pack_state version precondition fails."""


class InMemoryStore:
    def __init__(self) -> None:
        self._events: dict[str, list[RunEvent]] = {}
        self._checkpoints: dict[str, list[Checkpoint]] = {}
        self._runs: dict[str, dict[str, Any]] = {}
        self._pack_state: dict[tuple[str, str, str, str], tuple[int, dict[str, Any]]] = {}

    async def append_event(
        self, run_id: str, kind: EventKind, payload: dict[str, Any]
    ) -> RunEvent:
        bucket = self._events.setdefault(run_id, [])
        event = RunEvent(run_id=run_id, seq=len(bucket) + 1, kind=kind, payload=copy.deepcopy(payload))
        bucket.append(event)
        return event

    async def list_events(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        return [e for e in self._events.get(run_id, ()) if e.seq > after_seq]

    async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
        self._checkpoints.setdefault(checkpoint.run_id, []).append(checkpoint)

    async def load_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
        items = self._checkpoints.get(run_id, ())
        return items[-1] if items else None

    async def save_run_summary(self, state: RunState) -> None:
        self._runs[state.run_id] = {
            "run_id": state.run_id,
            "thread_id": state.thread_id,
            "parent_run_id": state.parent_run_id,
            "status": state.status.value,
            "outcome": state.outcome.value if state.outcome else None,
            "turn": state.turn,
            "final_text": state.final_text,
            "error": state.error,
        }

    def get_run_summary(self, run_id: str) -> dict[str, Any] | None:
        row = self._runs.get(run_id)
        return dict(row) if row is not None else None

    async def get_pack_state(
        self, scope_type: str, scope_id: str, pack_name: str, key: str
    ) -> tuple[int, dict[str, Any]] | None:
        entry = self._pack_state.get((scope_type, scope_id, pack_name, key))
        if entry is None:
            return None
        return entry[0], copy.deepcopy(entry[1])

    async def set_pack_state(
        self,
        scope_type: str,
        scope_id: str,
        pack_name: str,
        key: str,
        value: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> int:
        slot = (scope_type, scope_id, pack_name, key)
        current = self._pack_state.get(slot)
        cur_ver = current[0] if current is not None else 0
        if expected_version is not None and cur_ver != expected_version:
            raise OptimisticLockError(
                f"pack_state conflict for {slot}: expected v{expected_version}, got v{cur_ver}"
            )
        next_ver = cur_ver + 1
        self._pack_state[slot] = (next_ver, copy.deepcopy(value))
        return next_ver
