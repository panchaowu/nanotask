"""Minimal 6-table SQLiteStore: zero mixins, WAL durability, and optimistic-locked pack_state."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import Checkpoint, RunState, RunStatus, utc_now_iso
from nanotask.storage.memory import OptimisticLockError

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    host_id TEXT NOT NULL DEFAULT 'local',
    name TEXT NOT NULL,
    root_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_thread_id TEXT,
    fork_event_seq INTEGER,
    title TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    parent_run_id TEXT,
    status TEXT NOT NULL,
    outcome TEXT,
    turn INTEGER NOT NULL DEFAULT 0,
    resume_gen INTEGER NOT NULL DEFAULT 0,
    spec_json TEXT NOT NULL DEFAULT '{}',
    final_text TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS checkpoints (
    run_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    status TEXT NOT NULL,
    state_json TEXT NOT NULL,
    context_manifest_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, turn)
);

CREATE TABLE IF NOT EXISTS pack_state (
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    pack_name TEXT NOT NULL,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope_type, scope_id, pack_name, key)
);

CREATE INDEX IF NOT EXISTS idx_runs_thread ON runs(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_threads_ws ON threads(workspace_id, updated_at);
"""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SQLiteStore:
    """Thread-safe, non-blocking (via asyncio.to_thread) 6-table SQLite durability store."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA_V2)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- Workspace & Thread management --------------------------------------

    async def upsert_workspace(
        self,
        workspace_id: str,
        *,
        name: str,
        root_path: str,
        host_id: str = "local",
        meta: dict[str, Any] | None = None,
    ) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO workspaces (id, host_id, name, root_path, created_at, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        host_id = excluded.host_id,
                        name = excluded.name,
                        root_path = excluded.root_path,
                        meta_json = excluded.meta_json
                    """,
                    (workspace_id, host_id, name, root_path, now, _canonical_json(meta or {})),
                )

        await asyncio.to_thread(_op)

    async def list_workspaces(self) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._lock:
                rows = self._conn.execute("SELECT * FROM workspaces ORDER BY created_at, rowid").fetchall()
            return [
                {
                    "id": r["id"],
                    "host_id": r["host_id"],
                    "name": r["name"],
                    "root_path": r["root_path"],
                    "created_at": r["created_at"],
                    "meta": json.loads(r["meta_json"]),
                }
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def upsert_thread(
        self,
        thread_id: str,
        *,
        workspace_id: str,
        title: str = "",
        parent_thread_id: str | None = None,
        fork_event_seq: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO threads (
                        id, workspace_id, parent_thread_id, fork_event_seq,
                        title, config_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        workspace_id = excluded.workspace_id,
                        title = excluded.title,
                        config_json = excluded.config_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        thread_id,
                        workspace_id,
                        parent_thread_id,
                        fork_event_seq,
                        title,
                        _canonical_json(config or {}),
                        now,
                        now,
                    ),
                )

        await asyncio.to_thread(_op)

    async def list_threads(self, workspace_id: str | None = None) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._lock:
                if workspace_id is None:
                    rows = self._conn.execute("SELECT * FROM threads ORDER BY updated_at DESC, rowid DESC").fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM threads WHERE workspace_id = ? ORDER BY updated_at DESC, rowid DESC",
                        (workspace_id,),
                    ).fetchall()
            return [
                {
                    "id": r["id"],
                    "workspace_id": r["workspace_id"],
                    "parent_thread_id": r["parent_thread_id"],
                    "fork_event_seq": r["fork_event_seq"],
                    "title": r["title"],
                    "config": json.loads(r["config_json"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def delete_runs(self, run_ids: list[str]) -> None:
        if not run_ids:
            return

        def _op() -> None:
            with self._lock, self._conn:
                for rid in run_ids:
                    self._conn.execute("DELETE FROM events WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM runs WHERE id = ?", (rid,))

        await asyncio.to_thread(_op)

    async def delete_thread_and_runs(self, thread_id: str) -> None:
        def _op() -> None:
            with self._lock, self._conn:
                run_rows = self._conn.execute(
                    "SELECT id FROM runs WHERE thread_id = ?", (thread_id,)
                ).fetchall()
                for row in run_rows:
                    rid = str(row["id"])
                    self._conn.execute("DELETE FROM events WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (rid,))
                self._conn.execute("DELETE FROM runs WHERE thread_id = ?", (thread_id,))
                self._conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))

        await asyncio.to_thread(_op)

    # -- Core Store Protocol ------------------------------------------------

    async def append_event(
        self, run_id: str, kind: EventKind, payload: dict[str, Any]
    ) -> RunEvent:
        def _op() -> RunEvent:
            now = utc_now_iso()
            encoded = json.dumps(payload, ensure_ascii=False)
            with self._lock, self._conn:
                row = self._conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                next_seq = int(row["max_seq"]) + 1
                self._conn.execute(
                    "INSERT INTO events (run_id, seq, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                    (run_id, next_seq, kind.value, encoded, now),
                )
            return RunEvent(run_id=run_id, seq=next_seq, kind=kind, payload=payload, timestamp=now)

        return await asyncio.to_thread(_op)

    async def list_events(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        def _op() -> list[RunEvent]:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT run_id, seq, kind, payload_json, created_at FROM events "
                    "WHERE run_id = ? AND seq > ? ORDER BY seq ASC",
                    (run_id, after_seq),
                ).fetchall()
            return [
                RunEvent(
                    run_id=str(r["run_id"]),
                    seq=int(r["seq"]),
                    kind=EventKind(r["kind"]),
                    payload=dict(json.loads(r["payload_json"])),
                    timestamp=str(r["created_at"]),
                )
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
        def _op() -> None:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO checkpoints (
                        run_id, turn, event_seq, status, state_json, context_manifest_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, turn) DO UPDATE SET
                        event_seq = excluded.event_seq,
                        status = excluded.status,
                        state_json = excluded.state_json,
                        context_manifest_json = excluded.context_manifest_json,
                        created_at = excluded.created_at
                    """,
                    (
                        checkpoint.run_id,
                        checkpoint.turn,
                        checkpoint.event_seq,
                        checkpoint.status.value,
                        _canonical_json(checkpoint.state_snapshot),
                        _canonical_json(checkpoint.context_manifest),
                        checkpoint.created_at,
                    ),
                )

        await asyncio.to_thread(_op)

    async def load_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
        def _op() -> Checkpoint | None:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY turn DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
            if row is None:
                return None
            return Checkpoint(
                run_id=str(row["run_id"]),
                turn=int(row["turn"]),
                event_seq=int(row["event_seq"]),
                status=RunStatus(row["status"]),
                state_snapshot=dict(json.loads(row["state_json"])),
                context_manifest=dict(json.loads(row["context_manifest_json"])),
                created_at=str(row["created_at"]),
            )

        return await asyncio.to_thread(_op)

    async def save_run_summary(self, state: RunState) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs (
                        id, thread_id, parent_run_id, status, outcome, turn, resume_gen,
                        spec_json, final_text, error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status = excluded.status,
                        outcome = excluded.outcome,
                        turn = excluded.turn,
                        resume_gen = excluded.resume_gen,
                        final_text = excluded.final_text,
                        error = excluded.error,
                        updated_at = excluded.updated_at
                    """,
                    (
                        state.run_id,
                        state.thread_id,
                        state.parent_run_id,
                        state.status.value,
                        state.outcome.value if state.outcome else None,
                        state.turn,
                        state.resume_generation,
                        "{}",
                        state.final_text,
                        state.error,
                        now,
                        now,
                    ),
                )

        await asyncio.to_thread(_op)

    async def get_run_summary(self, run_id: str) -> dict[str, Any] | None:
        def _op() -> dict[str, Any] | None:
            with self._lock:
                row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row is not None else None

        return await asyncio.to_thread(_op)

    async def list_runs(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._lock:
                if thread_id is None:
                    rows = self._conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM runs WHERE thread_id = ? ORDER BY created_at DESC, rowid DESC",
                        (thread_id,),
                    ).fetchall()
            return [dict(r) for r in rows]

        return await asyncio.to_thread(_op)

    async def mark_active_runs_interrupted(self) -> int:
        """Called at daemon/server startup to mark previously running runs as interrupted."""
        def _op() -> int:
            now = utc_now_iso()
            with self._lock, self._conn:
                cur = self._conn.execute(
                    "UPDATE runs SET status = ?, outcome = ?, updated_at = ? WHERE status = ?",
                    (RunStatus.INTERRUPTED.value, "interrupted", now, RunStatus.RUNNING.value),
                )
                return int(cur.rowcount)

        return await asyncio.to_thread(_op)

    async def get_pack_state(
        self, scope_type: str, scope_id: str, pack_name: str, key: str
    ) -> tuple[int, dict[str, Any]] | None:
        def _op() -> tuple[int, dict[str, Any]] | None:
            with self._lock:
                row = self._conn.execute(
                    "SELECT version, value_json FROM pack_state "
                    "WHERE scope_type = ? AND scope_id = ? AND pack_name = ? AND key = ?",
                    (scope_type, scope_id, pack_name, key),
                ).fetchone()
            if row is None:
                return None
            return int(row["version"]), dict(json.loads(row["value_json"]))

        return await asyncio.to_thread(_op)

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
        def _op() -> int:
            now = utc_now_iso()
            encoded = _canonical_json(value)
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            with self._lock, self._conn:
                row = self._conn.execute(
                    "SELECT version FROM pack_state "
                    "WHERE scope_type = ? AND scope_id = ? AND pack_name = ? AND key = ?",
                    (scope_type, scope_id, pack_name, key),
                ).fetchone()
                cur_ver = int(row["version"]) if row is not None else 0
                if expected_version is not None and cur_ver != expected_version:
                    raise OptimisticLockError(
                        f"pack_state conflict ({scope_type}:{scope_id}:{pack_name}:{key}): "
                        f"expected v{expected_version}, got v{cur_ver}"
                    )
                next_ver = cur_ver + 1
                self._conn.execute(
                    """
                    INSERT INTO pack_state (
                        scope_type, scope_id, pack_name, key, version, sha256, value_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(scope_type, scope_id, pack_name, key) DO UPDATE SET
                        version = excluded.version,
                        sha256 = excluded.sha256,
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (scope_type, scope_id, pack_name, key, next_ver, digest, encoded, now),
                )
                return next_ver

        return await asyncio.to_thread(_op)

    # -- Maintenance --------------------------------------------------------

    async def stats(self) -> dict[str, int]:
        def _op() -> dict[str, int]:
            with self._lock:
                counts = {}
                for tbl in ("workspaces", "threads", "runs", "events", "checkpoints", "pack_state"):
                    row = self._conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                    counts[tbl] = int(row["c"])
                return counts

        return await asyncio.to_thread(_op)

    async def prune_stream_deltas(self) -> int:
        def _op() -> int:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    """
                    DELETE FROM events
                    WHERE kind = ? AND run_id IN (
                        SELECT id FROM runs WHERE status IN ('completed', 'failed', 'cancelled', 'interrupted')
                    )
                    """,
                    (EventKind.MODEL_DELTA.value,),
                )
                return int(cur.rowcount)

        return await asyncio.to_thread(_op)

    async def wal_checkpoint(self) -> tuple[int, int, int]:
        def _op() -> tuple[int, int, int]:
            with self._lock:
                row = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                return (int(row[0]), int(row[1]), int(row[2]))

        return await asyncio.to_thread(_op)

    async def vacuum(self) -> None:
        def _op() -> None:
            with self._lock:
                self._conn.execute("VACUUM")

        await asyncio.to_thread(_op)
