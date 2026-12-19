"""Foreground execution on any ExecutionTarget and local background processes."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from nanotask.core import ExecutionTarget, PackRegistrar, ToolContext, ToolResult, tool
from nanotask.packs.shell.manager import BackgroundProcessManager
from nanotask.platform.target import LocalTarget, active_worktree_target


class ExecRecorder(Protocol):
    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None: ...

    def record_exec_finish(
        self, task_id: str, *, exit_code: int, stdout: str, stderr: str, timed_out: bool,
    ) -> None: ...


class ShellPack:
    name = "shell"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        target: ExecutionTarget,
        *,
        default_timeout: float = 60.0,
        max_timeout: float = 600.0,
        logs_dir: str | Path | None = None,
        target_resolver: Callable[[str], ExecutionTarget] | None = None,
        exec_recorder: ExecRecorder | None = None,
    ) -> None:
        self.target = target
        self.default_timeout = default_timeout
        self.max_timeout = max_timeout
        self.bg = BackgroundProcessManager(logs_dir) if logs_dir is not None else None
        self.target_resolver = target_resolver
        self.exec_recorder = exec_recorder

    async def _run_and_record(
        self, command: str, *, cwd: str, timeout: float, ctx: ToolContext | None, host: str,
    ) -> ToolResult:
        target = self.target if host else active_worktree_target(self.target, ctx)
        if host:
            if self.target_resolver is None:
                raise ValueError(f"No target resolver configured for host {host!r}")
            target = self.target_resolver(host)
        bounded = max(1.0, min(float(timeout), self.max_timeout))
        recorder = self.exec_recorder
        if recorder is not None and (host or self.bg is None):
            fg_id, finish = recorder.record_exec_start(target.name, command, cwd), recorder.record_exec_finish
        elif self.bg is not None:
            label = f"[{target.name}] {command}" if host else command
            fg_id = self.bg.record_foreground_start(label, cwd=cwd)
            finish = self.bg.record_foreground_finish
        else:
            fg_id, finish = None, None
        try:
            res = await target.exec_command(
                command, cwd=cwd, timeout=bounded, cancel=ctx.cancel if ctx else None,
            )
        except BaseException as exc:
            if finish is not None and fg_id is not None:
                finish(fg_id, exit_code=-1, stdout="", stderr=str(exc), timed_out=False)
            raise
        if finish is not None and fg_id is not None:
            finish(fg_id, exit_code=res.exit_code, stdout=res.stdout, stderr=res.stderr, timed_out=res.timed_out)
        body = _format_cmd_result(res.exit_code, res.stdout, res.stderr, res.timed_out, res.duration_seconds)
        if host:
            body = f"host={target.name} {body}"
        result = ToolResult.error if res.timed_out or res.exit_code != 0 else ToolResult.ok
        return result(body, call_id=ctx.call_id if ctx else "", name="exec")

    def register(self, registrar: PackRegistrar) -> None:
        default_timeout = self.default_timeout

        @tool(name="exec", description="Run a shell command on the default target or a configured host.")
        async def exec_shell(
            command: str, cwd: str = ".", timeout: float = default_timeout,
            host: str = "", ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await self._run_and_record(command, cwd=cwd, timeout=timeout, ctx=ctx, host=host)

        registrar.add_tool(exec_shell)
        if self.bg is None:
            return
        bg = self.bg

        @tool(
            name="process",
            description="Manage local background processes: start (command/cwd), output (process_id), list, or kill (process_id).",
        )
        async def process(
            action: str, command: str = "", cwd: str = ".", process_id: str = "",
            max_bytes: int = 16_384, reset: bool = False, ctx: ToolContext | None = None,
        ) -> str | ToolResult:
            payload: object
            if action == "start":
                if not command.strip():
                    return ToolResult.error("command is required", name="process")
                target = active_worktree_target(self.target, ctx)
                base = Path(target.workspace).resolve()
                work = (target.sandbox.resolve(cwd, must_exist=True) if isinstance(target, LocalTarget)
                        else (base / cwd).resolve())
                if not work.is_relative_to(base):
                    return ToolResult.error("cwd must be inside the workspace", name="process")
                payload = (await bg.start(command, cwd=work)).snapshot()
            elif action == "list":
                payload = bg.list_jobs()
            elif action in {"output", "kill"}:
                if not process_id.strip():
                    return ToolResult.error("process_id is required", name="process")
                payload = (bg.read_output(process_id, max_bytes=max_bytes, reset=reset)
                           if action == "output" else await bg.kill(process_id))
            else:
                return ToolResult.error("Use action=start|output|list|kill", name="process")
            return json.dumps(payload, ensure_ascii=False)

        registrar.add_tool(process)
        registrar.on_close(bg.close)


def _format_cmd_result(exit_code: int, stdout: str, stderr: str, timed_out: bool, duration: float) -> str:
    parts = [f"exit_code={exit_code} timed_out={timed_out} duration={duration:.2f}s"]
    if stdout:
        parts.append(f"[stdout]\n{stdout}")
    if stderr:
        parts.append(f"[stderr]\n{stderr}")
    return "\n".join(parts)
