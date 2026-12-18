"""RemoteHostsPack: gives the AI first-class tools to connect, inspect, execute, and transfer files across all configured devices in one session."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

from nanotask.core import ExecutionTarget, PackRegistrar, ToolContext, ToolResult, tool


class HostDirectory(Protocol):
    """Protocol bridging multi-host registry & live UI status into RemoteHostsPack."""

    def list_hosts_info(self) -> list[dict[str, Any]]: ...

    def resolve_host_id(self, ref: str) -> str: ...

    def get_target(self, host_id: str) -> ExecutionTarget: ...

    async def probe_host(self, host_id: str) -> dict[str, Any]: ...

    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None: ...

    def record_exec_finish(
        self,
        task_id: str | None,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool,
    ) -> None: ...


class RemoteHostsPack:
    """Composable pack enabling cross-device collaboration (local, macOS, iOS, Android, Linux SSH) within any single session."""

    name = "hosts"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        directory: HostDirectory,
        *,
        read_only: bool = False,
        default_timeout: float = 60.0,
        max_timeout: float = 600.0,
    ) -> None:
        self.directory = directory
        self.read_only = read_only
        self.default_timeout = default_timeout
        self.max_timeout = max_timeout

    async def _run_host_exec(
        self,
        host: str,
        command: str,
        cwd: str,
        timeout: float,
        ctx: ToolContext | None,
    ) -> ToolResult:
        hid = self.directory.resolve_host_id(host)
        target = self.directory.get_target(hid)
        bounded = max(1.0, min(float(timeout), self.max_timeout))
        task_id = self.directory.record_exec_start(hid, command, cwd)
        try:
            res = await target.exec_command(
                command,
                cwd=cwd,
                timeout=bounded,
                cancel=ctx.cancel if ctx else None,
            )
        except BaseException as exc:
            self.directory.record_exec_finish(
                task_id, exit_code=-1, stdout="", stderr=str(exc), timed_out=False
            )
            raise
        self.directory.record_exec_finish(
            task_id,
            exit_code=res.exit_code,
            stdout=res.stdout,
            stderr=res.stderr,
            timed_out=res.timed_out,
        )
        header = f"host={hid} exit_code={res.exit_code} timed_out={res.timed_out} duration={res.duration_seconds:.2f}s"
        parts = [header]
        if res.stdout:
            parts.append(f"[stdout]\n{res.stdout}")
        if res.stderr:
            parts.append(f"[stderr]\n{res.stderr}")
        body = "\n".join(parts)
        if res.timed_out or res.exit_code != 0:
            return ToolResult.error(body, call_id=ctx.call_id if ctx else "", name="host_exec")
        return ToolResult.ok(body, call_id=ctx.call_id if ctx else "", name="host_exec")

    def register(self, registrar: PackRegistrar) -> None:
        directory = self.directory
        default_timeout = self.default_timeout

        @tool(
            name="host_list",
            description="List all configured execution devices (local + SSH hosts like mac, ios, android) with workspace, OS info, and connection status.",
            read_only=True,
        )
        async def host_list() -> str:
            return json.dumps(directory.list_hosts_info(), ensure_ascii=False, indent=2)

        @tool(
            name="host_connect",
            description="Connect and probe a device by name, alias, or IP (e.g. 'mac', 'ios', 'android', 'ssh://mac', 'local'). Detects remote $HOME & OS.",
            read_only=True,
        )
        async def host_connect(host: str) -> str:
            hid = directory.resolve_host_id(host)
            res = await directory.probe_host(hid)
            return json.dumps(res, ensure_ascii=False, indent=2)

        @tool(
            name="host_list_dir",
            description="List files and subdirectories in a path on any configured device (local or SSH).",
            read_only=True,
        )
        async def host_list_dir(host: str, path: str = ".") -> str:
            hid = directory.resolve_host_id(host)
            target = directory.get_target(hid)
            entries = await target.list_dir(path)
            return json.dumps(
                {
                    "host": hid,
                    "path": path,
                    "entries": [
                        {"path": e.path, "is_dir": e.is_dir, "size": e.size}
                        for e in entries[:300]
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )

        @tool(
            name="host_read",
            description="Read a text file with line numbers from any configured device (local or SSH).",
            read_only=True,
        )
        async def host_read(host: str, path: str, offset: int = 1, limit: int = 200) -> str:
            hid = directory.resolve_host_id(host)
            target = directory.get_target(hid)
            raw = await target.read_bytes(path)
            text = raw.decode("utf-8", errors="replace")
            lines = text.splitlines()
            start = max(1, offset) - 1
            end = min(len(lines), start + max(1, limit))
            numbered = [f"{idx + 1:>6}|{lines[idx]}" for idx in range(start, end)]
            header = f"[{hid}] {path} (lines {start + 1}-{end} of {len(lines)}, {len(raw)} bytes)"
            return header + "\n" + "\n".join(numbered)

        registrar.add_tool(host_list)
        registrar.add_tool(host_connect)
        registrar.add_tool(host_list_dir)
        registrar.add_tool(host_read)

        if self.read_only:
            return

        @tool(
            name="host_exec",
            description="Execute a shell command on ANY configured device (e.g. host='mac', 'ios', 'android', or 'local') without leaving the current session.",
        )
        async def host_exec(
            host: str,
            command: str,
            cwd: str = ".",
            timeout: float = default_timeout,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await self._run_host_exec(host, command, cwd, timeout, ctx)

        @tool(
            name="host_write",
            description="Create or overwrite a UTF-8 text file on any configured device (local or SSH).",
        )
        async def host_write(host: str, path: str, content: str) -> str:
            hid = directory.resolve_host_id(host)
            target = directory.get_target(hid)
            data = content.encode("utf-8")
            await target.write_bytes(path, data)
            return json.dumps({"ok": True, "host": hid, "path": path, "bytes": len(data)}, ensure_ascii=False)

        @tool(
            name="host_transfer",
            description="Copy ANY file (binary or text) directly between two devices (e.g. src_host='mac' -> dst_host='ios', or 'ios' -> 'local'). Verified by SHA-256.",
        )
        async def host_transfer(
            src_host: str,
            src_path: str,
            dst_host: str,
            dst_path: str,
        ) -> str:
            src_id = directory.resolve_host_id(src_host)
            dst_id = directory.resolve_host_id(dst_host)
            src_target = directory.get_target(src_id)
            dst_target = directory.get_target(dst_id)
            data = await src_target.read_bytes(src_path)
            digest = hashlib.sha256(data).hexdigest()
            await dst_target.write_bytes(dst_path, data)
            return json.dumps(
                {
                    "ok": True,
                    "src": f"{src_id}:{src_path}",
                    "dst": f"{dst_id}:{dst_path}",
                    "bytes": len(data),
                    "sha256": digest,
                },
                ensure_ascii=False,
            )

        registrar.add_tool(host_exec)
        registrar.add_tool(host_write)
        registrar.add_tool(host_transfer)
