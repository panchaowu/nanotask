"""Cross-platform process-tree runner (Win32 JobObject / POSIX setsid+killpg) with log streaming."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nanotask.core.cancellation import CancellationToken, RunCancelledError
from nanotask.core.protocols import CommandResult
from nanotask.platform.encoding import decode_output

# Win32 JobObject constants
_JOB_OBJECT_EXTENDED_LIMIT_INFO = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001


class _WinJobObject:
    """Attaches a spawned process to a Win32 JobObject so killing wipes the entire process tree."""

    def __init__(self, pid: int) -> None:
        self._handle: int = 0
        if sys.platform != "win32":
            return
        kernel32: Any = ctypes.windll.kernel32
        job: int = int(kernel32.CreateJobObjectW(None, None))
        if not job:
            return
        if not self._configure_kill_on_close(kernel32, job):
            kernel32.CloseHandle(job)
            return
        proc_h: int = int(kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid))
        if not proc_h:
            kernel32.CloseHandle(job)
            return
        try:
            assigned = bool(kernel32.AssignProcessToJobObject(job, proc_h))
        finally:
            kernel32.CloseHandle(proc_h)
        if not assigned:
            kernel32.CloseHandle(job)
            return
        self._handle = job

    @staticmethod
    def _configure_kill_on_close(kernel32: Any, job: int) -> bool:
        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(f"f{i}", ctypes.c_uint64) for i in range(6)]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = bool(
            kernel32.SetInformationJobObject(
                job,
                _JOB_OBJECT_EXTENDED_LIMIT_INFO,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )
        return ok

    def terminate(self, exit_code: int = 1) -> None:
        if sys.platform != "win32" or not self._handle:
            return
        kernel32: Any = ctypes.windll.kernel32
        kernel32.TerminateJobObject(self._handle, exit_code)

    def close(self) -> None:
        if sys.platform != "win32" or not self._handle:
            return
        handle, self._handle = self._handle, 0
        kernel32: Any = ctypes.windll.kernel32
        kernel32.CloseHandle(handle)


def format_command(command: str | Sequence[str]) -> str:
    if isinstance(command, str):
        return command
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def _validate_argv(argv: Sequence[str]) -> None:
    if not argv or any(not isinstance(arg, str) or "\x00" in arg for arg in argv):
        raise ValueError("argv must be a non-empty sequence of NUL-free strings")
    if not argv[0]:
        raise ValueError("argv executable cannot be empty")
    if os.name == "nt":
        exe = Path(argv[0])
        resolved = shutil.which(argv[0])
        if exe.suffix.casefold() in {".bat", ".cmd"} or (
            resolved and Path(resolved).suffix.casefold() in {".bat", ".cmd"}
        ):
            raise ValueError("Windows .bat/.cmd files require shell execution mode")


@dataclass(slots=True)
class ManagedProcess:
    process: asyncio.subprocess.Process
    job: _WinJobObject | None = None

    @property
    def pid(self) -> int:
        return self.process.pid

    async def terminate_tree(self, *, grace_seconds: float = 1.5) -> None:
        if self.process.returncode is not None:
            if self.job is not None:
                self.job.close()
            return
        if sys.platform == "win32":
            with contextlib.suppress(OSError, ProcessLookupError):
                self.process.send_signal(signal.CTRL_BREAK_EVENT)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.process.wait(), timeout=grace_seconds)
            if self.process.returncode is None:
                if self.job is not None:
                    self.job.terminate(1)
                with contextlib.suppress(ProcessLookupError):
                    self.process.kill()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.process.wait(), timeout=2.0)
            if self.job is not None:
                self.job.close()
            return

        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.process.wait(), timeout=grace_seconds)
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(os.getpgid(self.process.pid), signal.SIGKILL)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.process.wait(), timeout=2.0)


def local_shell_info() -> dict[str, str]:
    """Return local OS, default shell dialect for string commands, and active Python executable."""
    return {
        "os": sys.platform,
        "shell": "cmd.exe" if os.name == "nt" else "/bin/sh",
        "python": sys.executable,
    }


def _env_with_venv_first(env: Mapping[str, str] | None) -> dict[str, str]:
    merged = {**os.environ, **(env or {})}
    py_bin_dir = str(Path(sys.executable).resolve().parent)
    cur_path = merged.get("PATH", "")
    first = cur_path.split(os.pathsep, 1)[0] if cur_path else ""
    if os.path.normcase(first) != os.path.normcase(py_bin_dir):
        merged["PATH"] = f"{py_bin_dir}{os.pathsep}{cur_path}" if cur_path else py_bin_dir
    return merged


async def spawn_managed_process(
    command: str | Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    stdout: Any = asyncio.subprocess.PIPE,
    stderr: Any = asyncio.subprocess.PIPE,
    stdin: Any = asyncio.subprocess.DEVNULL,
) -> ManagedProcess:
    merged_env = _env_with_venv_first(env)
    win_pg = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if isinstance(command, str):
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=cwd,
            env=merged_env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            creationflags=win_pg if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
    else:
        _validate_argv(command)
        kwargs: dict[str, Any] = (
            {"creationflags": win_pg}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=cwd,
            env=merged_env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            **kwargs,
        )
    job = _WinJobObject(proc.pid) if os.name == "nt" else None
    return ManagedProcess(process=proc, job=job)


async def run_command(
    command: str | Sequence[str],
    *,
    cwd: Path,
    timeout: float = 60.0,
    env: Mapping[str, str] | None = None,
    cancel: CancellationToken | None = None,
) -> CommandResult:
    """Execute one command to completion with guaranteed process-tree cleanup on timeout or cancel."""
    started = time.monotonic()
    managed = await spawn_managed_process(command, cwd=cwd, env=env)
    comm_task = asyncio.create_task(managed.process.communicate())
    cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None

    try:
        tasks: set[asyncio.Task[Any]] = {comm_task}
        if cancel_task is not None:
            tasks.add(cancel_task)
        done, _ = await asyncio.wait(
            tasks,
            timeout=timeout if timeout > 0 else None,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancel_task is not None and cancel_task in done:
            await managed.terminate_tree()
            comm_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await comm_task
            raise RunCancelledError(cancel.reason if cancel else "cancelled")

        if comm_task not in done:
            await managed.terminate_tree()
            comm_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await comm_task
            return CommandResult(
                exit_code=-1,
                stdout="",
                stderr=f"Command timed out after {timeout:.1f}s",
                timed_out=True,
                duration_seconds=round(time.monotonic() - started, 3),
            )

        out_bytes, err_bytes = comm_task.result()
        return CommandResult(
            exit_code=managed.process.returncode if managed.process.returncode is not None else -1,
            stdout=decode_output(out_bytes),
            stderr=decode_output(err_bytes),
            timed_out=False,
            duration_seconds=round(time.monotonic() - started, 3),
        )
    finally:
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await cancel_task
        if managed.job is not None:
            managed.job.close()
