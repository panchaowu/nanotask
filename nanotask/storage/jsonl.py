"""JSONLStore: lightweight append-only audit log and UI/Replay fixture recorder."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import Checkpoint, RunState, RunStatus
from nanotask.storage.memory import OptimisticLockError


class JSONLStore:
    """Persists each run under `<root>/<run_id>/events.jsonl` for offline replay and UI fixtures."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._seq_cache: dict[str, int] = {}

    def run_dir(self, run_id: str) -> Path:
        path = self.root / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def events_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "events.jsonl"

    async def append_event(
        self, run_id: str, kind: EventKind, payload: dict[str, Any]
    ) -> RunEvent:
        def _append() -> RunEvent:
            ev_path = self.events_path(run_id)
            if run_id not in self._seq_cache:
                self._seq_cache[run_id] = self._count_lines(ev_path)
            next_seq = self._seq_cache[run_id] + 1
            self._seq_cache[run_id] = next_seq
            event = RunEvent(run_id=run_id, seq=next_seq, kind=kind, payload=payload)
            with ev_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
            return event

        return await asyncio.to_thread(_append)

    async def list_events(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        def _read() -> list[RunEvent]:
            ev_path = self.events_path(run_id)
            if not ev_path.exists():
                return []
            events: list[RunEvent] = []
            for line in ev_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                seq = int(row["seq"])
                if seq <= after_seq:
                    continue
                events.append(
                    RunEvent(
                        run_id=str(row["run_id"]),
                        seq=seq,
                        kind=EventKind(row["kind"]),
                        payload=dict(row.get("payload", {})),
                        timestamp=str(row.get("timestamp", "")),
                    )
                )
            return events

        return await asyncio.to_thread(_read)

    async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
        def _write() -> None:
            cp_path = self.run_dir(checkpoint.run_id) / "checkpoint.json"
            body = {
                "run_id": checkpoint.run_id,
                "turn": checkpoint.turn,
                "event_seq": checkpoint.event_seq,
                "status": checkpoint.status.value,
                "state_snapshot": checkpoint.state_snapshot,
                "context_manifest": checkpoint.context_manifest,
                "created_at": checkpoint.created_at,
            }
            cp_path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")

        await asyncio.to_thread(_write)

    async def load_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
        def _read() -> Checkpoint | None:
            cp_path = self.run_dir(run_id) / "checkpoint.json"
            if not cp_path.exists():
                return None
            row = json.loads(cp_path.read_text(encoding="utf-8"))
            return Checkpoint(
                run_id=str(row["run_id"]),
                turn=int(row["turn"]),
                event_seq=int(row["event_seq"]),
                status=RunStatus(row["status"]),
                state_snapshot=dict(row.get("state_snapshot", {})),
                context_manifest=dict(row.get("context_manifest", {})),
                created_at=str(row.get("created_at", "")),
            )

        return await asyncio.to_thread(_read)

    async def save_run_summary(self, state: RunState) -> None:
        def _write() -> None:
            summary_path = self.run_dir(state.run_id) / "summary.json"
            body = {
                "run_id": state.run_id,
                "thread_id": state.thread_id,
                "status": state.status.value,
                "outcome": state.outcome.value if state.outcome else None,
                "turn": state.turn,
                "final_text": state.final_text,
                "error": state.error,
            }
            summary_path.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")

        await asyncio.to_thread(_write)

    async def get_pack_state(
        self, scope_type: str, scope_id: str, pack_name: str, key: str
    ) -> tuple[int, dict[str, Any]] | None:
        def _read() -> tuple[int, dict[str, Any]] | None:
            data = self._read_pack_file()
            entry = data.get(self._slot_key(scope_type, scope_id, pack_name, key))
            if entry is None:
                return None
            return int(entry["version"]), dict(entry["value"])

        return await asyncio.to_thread(_read)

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
        def _write() -> int:
            data = self._read_pack_file()
            slot = self._slot_key(scope_type, scope_id, pack_name, key)
            cur_ver = int(data[slot]["version"]) if slot in data else 0
            if expected_version is not None and cur_ver != expected_version:
                raise OptimisticLockError(
                    f"pack_state conflict for {slot}: expected v{expected_version}, got v{cur_ver}"
                )
            next_ver = cur_ver + 1
            data[slot] = {"version": next_ver, "value": value}
            path = self.root / "pack_state.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return next_ver

        return await asyncio.to_thread(_write)

    def _read_pack_file(self) -> dict[str, Any]:
        path = self.root / "pack_state.json"
        if not path.exists():
            return {}
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return dict(loaded) if isinstance(loaded, dict) else {}

    @staticmethod
    def _slot_key(scope_type: str, scope_id: str, pack_name: str, key: str) -> str:
        return f"{scope_type}:{scope_id}:{pack_name}:{key}"

    @staticmethod
    def _count_lines(path: Path) -> int:
        if not path.exists():
            return 0
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
