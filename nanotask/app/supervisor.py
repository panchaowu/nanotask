"""RunSupervisor & WorkspaceGuard: multi-run concurrency isolation and single-writer enforcement."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from nanotask.app.builder import Harness
from nanotask.app.handle import RunHandle
from nanotask.core import CancellationToken, ContentPart, Message


class WorkspaceBusyError(RuntimeError):
    """Raised when a second writer attempts to mutate a workspace already locked by an active run."""


class WorkspaceGuard:
    """Allows unlimited concurrent readers per workspace, but strictly at most one writer."""

    def __init__(self) -> None:
        self._writers: dict[str, str] = {}
        self._readers: dict[str, set[str]] = {}

    def acquire(self, workspace_id: str, run_id: str, *, read_only: bool = False) -> None:
        if read_only:
            self._readers.setdefault(workspace_id, set()).add(run_id)
            return
        holder = self._writers.get(workspace_id)
        if holder is not None and holder != run_id:
            raise WorkspaceBusyError(
                f"Workspace '{workspace_id}' already has an active writer run: {holder}"
            )
        self._writers[workspace_id] = run_id

    def release(self, workspace_id: str, run_id: str) -> None:
        if self._writers.get(workspace_id) == run_id:
            del self._writers[workspace_id]
        readers = self._readers.get(workspace_id)
        if readers is not None:
            readers.discard(run_id)
            if not readers:
                del self._readers[workspace_id]

    def active_writer(self, workspace_id: str) -> str | None:
        return self._writers.get(workspace_id)


class RunSupervisor:
    """Coordinates concurrent Harness runs across workspaces/devices with clean shutdown."""

    def __init__(self, *, max_concurrent_runs: int = 8) -> None:
        self.max_concurrent_runs = max(1, max_concurrent_runs)
        self.guard = WorkspaceGuard()
        self._handles: dict[str, RunHandle] = {}
        self._run_workspace: dict[str, str] = {}
        self._recovering: set[str] = set()

    def active_run_ids(self) -> tuple[str, ...]:
        return tuple(rid for rid, h in self._handles.items() if not h.done)

    def resumable_handles(self) -> tuple[RunHandle, ...]:
        return tuple(h for h in self._handles.values() if not h.status.is_terminal)

    def get(self, run_id: str) -> RunHandle | None:
        return self._handles.get(run_id)

    def start(
        self,
        harness: Harness,
        prompt: str,
        *,
        workspace_id: str = "default",
        read_only: bool = False,
        parts: tuple[ContentPart, ...] = (),
        user_metadata: Mapping[str, Any] | None = None,
        mission: Mapping[str, Any] | None = None,
        pinned_facts: Sequence[str] = (),
        metadata: Mapping[str, Any] | None = None,
        prior_messages: tuple[Message, ...] | list[Message] = (),
        thread_id: str | None = None,
        deps: Mapping[str, Any] | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunHandle:
        self._check_capacity()
        if not read_only and self.guard.active_writer(workspace_id) is not None:
            raise WorkspaceBusyError(f"Workspace '{workspace_id}' already has an active writer run")
        handle = harness.start(
            prompt,
            parts=parts,
            user_metadata=user_metadata,
            mission=mission,
            pinned_facts=pinned_facts,
            metadata=metadata,
            prior_messages=prior_messages,
            thread_id=thread_id,
            deps=deps,
            cancel=cancel,
        )
        self.guard.acquire(workspace_id, handle.run_id, read_only=read_only)
        return self._track(handle, workspace_id, read_only)

    async def resume(
        self,
        harness: Harness,
        run_id: str,
        *,
        workspace_id: str = "default",
        read_only: bool = False,
        prompt: str = "",
        deps: Mapping[str, Any] | None = None,
        cancel: CancellationToken | None = None,
    ) -> RunHandle:
        """Reserve a workspace and concurrency slot before reading a durable checkpoint."""
        self._check_capacity()
        old = self._handles.get(run_id)
        if run_id in self._recovering or (old is not None and (not old.done or not old.status.is_terminal)):
            raise RuntimeError(f"run {run_id!r} is already managed by this supervisor")
        self.guard.acquire(workspace_id, run_id, read_only=read_only)
        self._recovering.add(run_id)
        try:
            handle = await harness.resume(run_id, prompt=prompt, deps=deps, cancel=cancel)
        except BaseException:
            self.guard.release(workspace_id, run_id)
            raise
        finally:
            self._recovering.remove(run_id)
        return self._track(handle, workspace_id, read_only)

    resume_from_checkpoint = resume

    def _check_capacity(self) -> None:
        if len(self.active_run_ids()) + len(self._recovering) >= self.max_concurrent_runs:
            raise RuntimeError(f"max concurrent runs reached ({self.max_concurrent_runs})")

    def _track(self, handle: RunHandle, workspace_id: str, read_only: bool) -> RunHandle:
        self._handles[handle.run_id] = handle
        self._run_workspace[handle.run_id] = workspace_id
        run_id = handle.run_id

        def _release(_: object) -> None:
            # A callback queued by the previous segment must not unlock its replacement.
            if self._handles.get(run_id) is handle and handle.done:
                self.guard.release(workspace_id, run_id)

        def _acquire() -> None:
            self._check_capacity()
            self.guard.acquire(workspace_id, run_id, read_only=read_only)

        if handle.done:
            self.guard.release(workspace_id, run_id)
        handle.bind_restart(_acquire, lambda: handle.add_done_callback(_release))
        handle.add_done_callback(_release)
        return handle

    def cancel(self, run_id: str, reason: str = "cancelled") -> bool:
        handle = self._handles.get(run_id)
        if handle is None:
            return False
        handle.cancel(reason)
        return True

    async def close(self) -> None:
        for handle in list(self._handles.values()):
            if not handle.done:
                handle.cancel("supervisor shutdown")
        for handle in list(self._handles.values()):
            try:
                await handle.wait()
            except Exception:
                pass
