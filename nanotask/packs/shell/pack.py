"""ShellPack: foreground shell/argv execution on any ExecutionTarget + local background processes."""

from __future__ import annotations

import json
from pathlib import Path

from nanotask.core import ExecutionTarget, PackRegistrar, ToolContext, ToolResult, tool
from nanotask.packs.shell.manager import BackgroundProcessManager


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
    ) -> None:
        self.target = target
        self.default_timeout = default_timeout
        self.max_timeout = max_timeout
        self.bg = BackgroundProcessManager(logs_dir) if logs_dir is not None else None

    async def _run_and_record(
        self,
        command: str | list[str],
        *,
        cwd: str,
        timeout: float,
        tool_name: str,
        ctx: ToolContext | None,
    ) -> ToolResult:
        bounded = max(1.0, min(float(timeout), self.max_timeout))
        cmd_label = command if isinstance(command, str) else " ".join(command)
        fg_id = (
            self.bg.record_foreground_start(cmd_label, cwd=cwd)
            if self.bg is not None
            else None
        )
        try:
            res = await self.target.exec_command(
                command,
                cwd=cwd,
                timeout=bounded,
                cancel=ctx.cancel if ctx else None,
            )
        except BaseException as exc:
            if self.bg is not None and fg_id is not None:
                self.bg.record_foreground_finish(
                    fg_id, exit_code=-1, stdout="", stderr=str(exc), timed_out=False
                )
            raise
        if self.bg is not None and fg_id is not None:
            self.bg.record_foreground_finish(
                fg_id,
                exit_code=res.exit_code,
                stdout=res.stdout,
                stderr=res.stderr,
                timed_out=res.timed_out,
            )
        body = _format_cmd_result(
            res.exit_code, res.stdout, res.stderr, res.timed_out, res.duration_seconds
        )
        if res.timed_out or res.exit_code != 0:
            return ToolResult.error(body, call_id=ctx.call_id if ctx else "", name=tool_name)
        return ToolResult.ok(body, call_id=ctx.call_id if ctx else "", name=tool_name)

    def register(self, registrar: PackRegistrar) -> None:
        target = self.target
        default_timeout = self.default_timeout

        @tool(name="exec", description="Run a shell command in the target workspace with model-chosen timeout.")
        async def exec_shell(
            command: str,
            cwd: str = ".",
            timeout: float = default_timeout,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await self._run_and_record(
                command, cwd=cwd, timeout=timeout, tool_name="exec", ctx=ctx
            )

        @tool(name="exec_argv", description="Run an executable directly with explicit argument list (no shell interpolation).")
        async def exec_argv(
            argv: list[str],
            cwd: str = ".",
            timeout: float = default_timeout,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await self._run_and_record(
                argv, cwd=cwd, timeout=timeout, tool_name="exec_argv", ctx=ctx
            )

        registrar.add_tool(exec_shell)
        registrar.add_tool(exec_argv)

        if self.bg is None:
            return

        bg = self.bg

        @tool(name="process_start", description="Start a detached background command and return its process_id.")
        async def process_start(command: str, cwd: str = ".") -> str:
            base = Path(target.workspace)
            work = (base / cwd).resolve() if cwd != "." else base
            job = await bg.start(command, cwd=work)
            return json.dumps(job.snapshot(), ensure_ascii=False)

        @tool(name="process_output", description="Read paged output from a background process.", read_only=True)
        async def process_output(process_id: str, max_bytes: int = 16_384, reset: bool = False) -> str:
            return json.dumps(bg.read_output(process_id, max_bytes=max_bytes, reset=reset), ensure_ascii=False)

        @tool(name="process_list", description="List managed background processes.", read_only=True)
        async def process_list() -> str:
            return json.dumps(bg.list_jobs(), ensure_ascii=False)

        @tool(name="process_kill", description="Terminate a background process and its entire child tree.")
        async def process_kill(process_id: str) -> str:
            return json.dumps(await bg.kill(process_id), ensure_ascii=False)

        registrar.add_tool(process_start)
        registrar.add_tool(process_output)
        registrar.add_tool(process_list)
        registrar.add_tool(process_kill)
        registrar.on_close(bg.close)


def _format_cmd_result(
    exit_code: int, stdout: str, stderr: str, timed_out: bool, duration: float
) -> str:
    header = f"exit_code={exit_code} timed_out={timed_out} duration={duration:.2f}s"
    parts = [header]
    if stdout:
        parts.append(f"[stdout]\n{stdout}")
    if stderr:
        parts.append(f"[stderr]\n{stderr}")
    return "\n".join(parts)
