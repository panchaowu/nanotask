"""Background process table with streaming log files and byte-offset paging."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nanotask.core import new_id, utc_now_iso
from nanotask.platform import (
    ManagedProcess,
    decode_stream_chunk,
    format_command,
    spawn_managed_process,
)


@dataclass(slots=True)
class BackgroundJob:
    id: str
    command: str
    cwd: str
    log_path: Path
    pid: int
    started_at: str
    status: str = "running"
    exit_code: int | None = None
    read_offset: int = 0
    encoding: str | None = None
    _managed: ManagedProcess | None = field(default=None, repr=False)
    _watcher: asyncio.Task[None] | None = field(default=None, repr=False)
    _started_mono: float = field(default_factory=time.monotonic, repr=False)

    def snapshot(self) -> dict[str, Any]:
        return {
            "process_id": self.id,
            "command": self.command,
            "cwd": self.cwd,
            "pid": self.pid,
            "status": self.status,
            "exit_code": self.exit_code,
            "elapsed_seconds": round(time.monotonic() - self._started_mono, 1),
            "output_bytes": self.log_path.stat().st_size if self.log_path.exists() else 0,
        }


@dataclass(slots=True)
class ForegroundTask:
    id: str
    command: str
    cwd: str
    started_at: str
    status: str = "running"
    exit_code: int | None = None
    output: str = ""
    _started_mono: float = field(default_factory=time.monotonic, repr=False)
    _finished_mono: float | None = field(default=None, repr=False)

    def snapshot(self) -> dict[str, Any]:
        end = self._finished_mono if self._finished_mono is not None else time.monotonic()
        return {
            "process_id": self.id,
            "kind": "agent_exec",
            "command": self.command,
            "cwd": self.cwd,
            "pid": 0,
            "status": self.status,
            "exit_code": self.exit_code,
            "elapsed_seconds": round(end - self._started_mono, 1),
            "output_bytes": len(self.output.encode("utf-8", errors="ignore")),
        }


class BackgroundProcessManager:
    """Manages detached local background processes & observable agent shell tasks."""

    def __init__(self, logs_dir: str | Path) -> None:
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, BackgroundJob] = {}
        self._fg_tasks: dict[str, ForegroundTask] = {}

    async def start(self, command: str | list[str], *, cwd: Path) -> BackgroundJob:
        proc_id = new_id("proc")
        log_path = self.logs_dir / f"{proc_id}.log"
        log_fh = log_path.open("wb")
        managed = await spawn_managed_process(
            command,
            cwd=cwd,
            stdout=log_fh,
            stderr=log_fh,
        )
        job = BackgroundJob(
            id=proc_id,
            command=format_command(command),
            cwd=str(cwd),
            log_path=log_path,
            pid=managed.pid,
            started_at=utc_now_iso(),
            _managed=managed,
        )

        async def _watch() -> None:
            try:
                rc = await managed.process.wait()
                job.exit_code = rc
                if job.status == "running":
                    job.status = "exited"
            finally:
                log_fh.close()
                if managed.job is not None:
                    managed.job.close()

        job._watcher = asyncio.create_task(_watch())
        self._jobs[proc_id] = job
        return job

    def list_jobs(self) -> list[dict[str, Any]]:
        return [job.snapshot() for job in self._jobs.values()]

    def list_all_tasks(self) -> list[dict[str, Any]]:
        """List both background jobs and recent foreground agent shell executions."""
        bg = [{**job.snapshot(), "kind": "agent_bg"} for job in self._jobs.values()]
        fg = [task.snapshot() for task in self._fg_tasks.values()]
        return [*bg, *fg]

    def record_foreground_start(self, command: str, *, cwd: str) -> str:
        task_id = new_id("exec")
        self._fg_tasks[task_id] = ForegroundTask(
            id=task_id,
            command=command,
            cwd=cwd,
            started_at=utc_now_iso(),
            output=f"$ {command}\n",
        )
        # Keep the last 40 foreground tasks bounded in memory.
        while len(self._fg_tasks) > 40:
            oldest = next(iter(self._fg_tasks))
            if self._fg_tasks[oldest].status == "running":
                break
            self._fg_tasks.pop(oldest, None)
        return task_id

    def record_foreground_finish(
        self,
        task_id: str,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool = False,
    ) -> None:
        task = self._fg_tasks.get(task_id)
        if task is None:
            return
        task.exit_code = exit_code
        task.status = "timeout" if timed_out else ("exited" if exit_code == 0 else "failed")
        task._finished_mono = time.monotonic()
        chunks = [f"$ {task.command}\n"]
        if stdout:
            chunks.append(stdout)
            if not stdout.endswith("\n"):
                chunks.append("\n")
        if stderr:
            chunks.append(stderr)
            if not stderr.endswith("\n"):
                chunks.append("\n")
        chunks.append(f"\n[process exited with code {exit_code}]\n")
        task.output = "".join(chunks)

    def get_foreground_task(self, task_id: str) -> ForegroundTask | None:
        return self._fg_tasks.get(task_id)

    def get_job(self, process_id: str) -> BackgroundJob | None:
        return self._jobs.get(process_id)

    def read_chunk_at(
        self, process_id: str, *, offset: int = 0, max_bytes: int = 65_536
    ) -> tuple[str, int, str, int | None]:
        """Non-destructive byte-offset read for live terminal viewers (does not mutate agent cursor)."""
        job = self._jobs.get(process_id)
        if job is None:
            raise KeyError(f"unknown process_id: {process_id}")
        if not job.log_path.exists():
            return "", offset, job.status, job.exit_code
        with job.log_path.open("rb") as fh:
            fh.seek(offset)
            chunk = fh.read(max_bytes)
        if not chunk:
            return "", offset, job.status, job.exit_code
        final = job.status != "running" and len(chunk) < max_bytes
        text, consumed, _ = decode_stream_chunk(chunk, final=final, encoding=job.encoding)
        return text, offset + consumed, job.status, job.exit_code

    def read_output(self, process_id: str, *, max_bytes: int = 16_384, reset: bool = False) -> dict[str, Any]:
        job = self._jobs.get(process_id)
        if job is None:
            raise KeyError(f"unknown process_id: {process_id}")
        if reset:
            job.read_offset = 0
        if not job.log_path.exists():
            return {"status": job.status, "exit_code": job.exit_code, "output": "", "offset": job.read_offset}
        with job.log_path.open("rb") as fh:
            fh.seek(job.read_offset)
            chunk = fh.read(max_bytes)
        final = job.status != "running" and len(chunk) < max_bytes
        text, consumed, enc = decode_stream_chunk(chunk, final=final, encoding=job.encoding)
        job.read_offset += consumed
        job.encoding = enc
        return {
            "status": job.status,
            "exit_code": job.exit_code,
            "output": text,
            "offset": job.read_offset,
        }

    def dismiss_task(self, task_id: str) -> bool:
        """Remove a finished foreground task or exited background job from the observable list."""
        if task_id in self._fg_tasks:
            self._fg_tasks.pop(task_id, None)
            return True
        job = self._jobs.get(task_id)
        if job is not None and job.status != "running":
            self._jobs.pop(task_id, None)
            return True
        return False

    def clear_finished(self) -> int:
        """Remove all non-running foreground tasks and exited background jobs."""
        removed = 0
        for tid in [k for k, v in self._fg_tasks.items() if v.status != "running"]:
            self._fg_tasks.pop(tid, None)
            removed += 1
        for pid in [k for k, v in self._jobs.items() if v.status != "running"]:
            self._jobs.pop(pid, None)
            removed += 1
        return removed

    async def kill(self, process_id: str) -> dict[str, Any]:
        job = self._jobs.get(process_id)
        if job is None:
            raise KeyError(f"unknown process_id: {process_id}")
        job.status = "killed"
        if job._managed is not None:
            await job._managed.terminate_tree()
        if job._watcher is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await job._watcher
        return job.snapshot()

    async def close(self) -> None:
        for proc_id in list(self._jobs.keys()):
            job = self._jobs[proc_id]
            if job.status == "running":
                await self.kill(proc_id)
