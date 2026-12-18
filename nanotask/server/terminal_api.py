"""Interactive PTY & Live Agent Task Terminal Manager + WebSocket/REST endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from aiohttp import WSMsgType, web

from nanotask.core import new_id, utc_now_iso
from nanotask.platform import (
    PTYSession,
    build_ssh_auth_env,
    build_ssh_pty_argv,
    default_local_shell,
    spawn_pty,
)
from nanotask.server.hub import ControlPlaneHub


@dataclass(slots=True)
class TerminalEntry:
    terminal_id: str
    title: str
    host_id: str
    cwd: str
    shell: str
    session: PTYSession
    created_at: str = field(default_factory=utc_now_iso)

    def snapshot(self) -> dict[str, Any]:
        alive = self.session.is_alive
        return {
            "terminal_id": self.terminal_id,
            "kind": "pty",
            "title": self.title,
            "command": self.shell,
            "host_id": self.host_id,
            "cwd": self.cwd,
            "shell": self.shell,
            "pid": self.session.pid or 0,
            "status": "running" if alive else "exited",
            "exit_code": self.session.exit_code,
            "read_only": False,
            "created_at": self.created_at,
        }


class TerminalManager:
    """Manages interactive local/SSH PTY sessions alongside hub.processes agent tasks."""

    def __init__(self, hub: ControlPlaneHub) -> None:
        self.hub = hub
        self._sessions: dict[str, TerminalEntry] = {}

    def list_all(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = [entry.snapshot() for entry in self._sessions.values()]
        for task in self.hub.processes.list_all_tasks():
            kind = str(task.get("kind") or "agent_bg")
            cmd = str(task.get("command") or "")
            items.append({
                "terminal_id": str(task["process_id"]),
                "kind": kind,
                "title": cmd[:48] if cmd else str(task["process_id"]),
                "command": cmd,
                "host_id": self.hub.projection.snapshot.active_host_id,
                "cwd": str(task.get("cwd") or ""),
                "shell": "agent",
                "pid": int(task.get("pid") or 0),
                "status": str(task.get("status") or "running"),
                "exit_code": task.get("exit_code"),
                "elapsed_seconds": task.get("elapsed_seconds", 0.0),
                "output_bytes": task.get("output_bytes", 0),
                "read_only": True,
            })
        return items

    def create(
        self,
        *,
        host_id: str = "local",
        title: str = "",
        cols: int = 120,
        rows: int = 30,
        initial_command: str = "",
    ) -> TerminalEntry:
        cfg = self.hub.hosts.get_config(host_id)
        pty_env: dict[str, str] | None = None
        if cfg.mode == "local":
            cwd = Path(cfg.workspace).expanduser().resolve()
            if not cwd.is_dir():
                cwd = Path.cwd()
            argv, shell_name = default_local_shell()
            display_title = title.strip() or shell_name
        else:
            cwd = Path.cwd()
            argv = build_ssh_pty_argv(
                cfg.host,
                workspace=cfg.workspace,
                ssh_port=cfg.port,
                identity_file=cfg.identity_file or None,
                password=cfg.password or None,
            )
            pty_env = build_ssh_auth_env(cfg.password or None)
            shell_name = f"ssh:{cfg.id}"
            display_title = title.strip() or f"ssh · {cfg.id.removeprefix('ssh://')}"

        pty_session = spawn_pty(
            cwd=cwd,
            argv=argv,
            shell_name=shell_name,
            cols=cols,
            rows=rows,
            env=pty_env,
        )
        if initial_command.strip():
            pty_session.write(initial_command.rstrip("\r\n") + "\r")

        tid = new_id("term")
        entry = TerminalEntry(
            terminal_id=tid,
            title=display_title,
            host_id=host_id,
            cwd=str(cwd if cfg.mode == "local" else cfg.workspace),
            shell=shell_name,
            session=pty_session,
        )
        self._sessions[tid] = entry
        return entry

    def get(self, terminal_id: str) -> TerminalEntry | None:
        return self._sessions.get(terminal_id)

    async def remove_or_kill(self, terminal_id: str) -> bool:
        entry = self._sessions.pop(terminal_id, None)
        if entry is not None:
            entry.session.close()
            return True
        job = self.hub.processes.get_job(terminal_id)
        if job is not None:
            if job.status == "running":
                await self.hub.processes.kill(terminal_id)
            else:
                self.hub.processes.dismiss_task(terminal_id)
            return True
        return self.hub.processes.dismiss_task(terminal_id)

    def clear_finished(self) -> int:
        removed = 0
        for tid in [k for k, v in self._sessions.items() if not v.session.is_alive]:
            entry = self._sessions.pop(tid, None)
            if entry is not None:
                entry.session.close()
                removed += 1
        removed += self.hub.processes.clear_finished()
        return removed

    def close_all(self) -> None:
        for entry in list(self._sessions.values()):
            entry.session.close()
        self._sessions.clear()


def _normalize_crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


TERMINAL_MANAGER_KEY: web.AppKey[TerminalManager] = web.AppKey("terminal_manager", TerminalManager)

_COMMON_COMMANDS: tuple[tuple[str, str], ...] = (
    ("ls -la", "List files with permissions"),
    ("cd ", "Change directory"),
    ("pwd", "Print working directory"),
    ("cat ", "Print file contents"),
    ("tail -f ", "Follow log file output"),
    ("grep -rn ", "Recursive text search"),
    ("find . -name ", "Find files by pattern"),
    ("ps aux", "List running processes"),
    ("git status", "Git working tree status"),
    ("git diff", "Git unstaged changes"),
    ("git log --oneline -n 20", "Recent git commits"),
    ("pytest -q", "Run Python test suite"),
    ("python3 ", "Run Python 3"),
    ("pip list", "List Python packages"),
    ("npm run build", "Build frontend bundle"),
    ("dpkg -l", "List installed Debian/iOS packages"),
    ("frida-ps -Uai", "List Frida attachable apps"),
    ("frida-server", "Start Frida server"),
    ("adb devices", "List connected Android devices"),
    ("otool -L ", "Inspect Mach-O linked libraries"),
    ("readelf -a ", "Inspect ELF headers"),
    ("objdump -d ", "Disassemble binary"),
    ("strings ", "Extract printable strings"),
    ("chmod +x ", "Mark file executable"),
    ("lsof -i", "List open network ports"),
    ("netstat -tulnp", "Show listening sockets"),
    ("uname -a", "Kernel & architecture info"),
    ("whoami", "Current user"),
    ("id", "User & group IDs"),
)


async def _complete_terminal_line(
    hub: ControlPlaneHub,
    entry: TerminalEntry,
    line: str,
    dir_cache: dict[tuple[str, str], tuple[float, list[tuple[str, bool]]]],
) -> list[dict[str, str]]:
    """Return smart command + filesystem path completions for Local or SSH terminals."""
    stripped = line.lstrip()
    if not stripped:
        return [
            {"label": cmd, "insert_text": cmd, "kind": "command", "detail": desc}
            for cmd, desc in _COMMON_COMMANDS[:8]
        ]

    suggestions: list[dict[str, str]] = []
    seen: set[str] = set()

    # 1. Command prefix suggestions (first token or multi-word command prefix)
    low = stripped.casefold()
    for cmd, desc in _COMMON_COMMANDS:
        if cmd.casefold().startswith(low) and cmd.casefold() != low:
            suffix = cmd[len(stripped) :]
            if suffix and cmd not in seen:
                seen.add(cmd)
                suggestions.append({
                    "label": cmd,
                    "insert_text": suffix,
                    "kind": "command",
                    "detail": desc,
                })

    # 2. Filesystem path completion on the terminal's actual host (Local OR SSH!)
    has_space = " " in stripped
    trailing_space = line.endswith(" ")
    if has_space or stripped.startswith(("/", "./", "../", "~/", ".\\")):
        token = "" if trailing_space else stripped.split()[-1]
        path_items = await _complete_paths(hub, entry, token, dir_cache)
        for item in path_items:
            if item["label"] not in seen:
                seen.add(item["label"])
                suggestions.append(item)

    return suggestions[:10]


async def _complete_paths(
    hub: ControlPlaneHub,
    entry: TerminalEntry,
    token: str,
    dir_cache: dict[tuple[str, str], tuple[float, list[tuple[str, bool]]]],
) -> list[dict[str, str]]:
    cfg = hub.hosts.get_config(entry.host_id)
    is_local = cfg.mode == "local"
    sep = "\\" if (is_local and "\\" in token) else "/"

    if "/" in token or "\\" in token:
        norm = token.replace("\\", "/")
        dir_part, prefix = norm.rsplit("/", 1)
        if not dir_part:
            search_dir = "/"
        elif dir_part == "~":
            search_dir = entry.cwd
        elif dir_part.startswith("/"):
            search_dir = dir_part
        else:
            search_dir = (
                str(Path(entry.cwd) / dir_part)
                if is_local
                else str(PurePosixPath(entry.cwd) / dir_part)
            )
    else:
        search_dir = entry.cwd
        prefix = token

    cache_key = (entry.host_id, search_dir)
    now = time.monotonic()
    cached = dir_cache.get(cache_key)
    entries: list[tuple[str, bool]]
    if cached is not None and now - cached[0] < 4.0:
        entries = cached[1]
    else:
        try:
            target = hub.hosts.create_execution_target(entry.host_id, unrestricted_remote=True)
            stats = await asyncio.wait_for(target.list_dir(search_dir), timeout=2.5)
            entries = [
                (
                    PurePosixPath(st.path.replace("\\", "/")).name,
                    st.is_dir,
                )
                for st in stats
                if st.path
            ]
            dir_cache[cache_key] = (now, entries)
        except Exception:
            return []

    prefix_cf = prefix.casefold()
    results: list[dict[str, str]] = []
    for name, is_dir in entries:
        if not name or (not prefix and name.startswith(".")):
            continue
        if prefix_cf and not name.casefold().startswith(prefix_cf):
            continue
        completion = f"{name}{sep if is_dir else ''}"
        suffix = completion[len(prefix) :]
        if not suffix:
            continue
        results.append({
            "label": completion,
            "insert_text": suffix,
            "kind": "path",
            "detail": "dir" if is_dir else "file",
        })
        if len(results) >= 8:
            break
    return results


async def _handle_terminal_ws(
    request: web.Request, manager: TerminalManager, hub: ControlPlaneHub
) -> web.WebSocketResponse:
    tid = request.match_info["terminal_id"]
    ws = web.WebSocketResponse(heartbeat=20.0)
    await ws.prepare(request)

    entry = manager.get(tid)
    if entry is not None:
        await _serve_pty_ws(ws, entry)
        return ws
    if hub.processes.get_job(tid) is not None:
        await _serve_bg_job_ws(ws, hub, tid)
        return ws
    if hub.processes.get_foreground_task(tid) is not None:
        await _serve_fg_task_ws(ws, hub, tid)
        return ws

    await ws.send_json({"type": "error", "message": f"Terminal '{tid}' not found"})
    await ws.close()
    return ws


def register_terminal_routes(app: web.Application, hub: ControlPlaneHub) -> TerminalManager:
    """Register interactive PTY + live agent task terminal REST & WS routes."""
    manager = TerminalManager(hub)
    app[TERMINAL_MANAGER_KEY] = manager
    dir_cache: dict[tuple[str, str], tuple[float, list[tuple[str, bool]]]] = {}

    async def _on_shutdown(_: web.Application) -> None:
        manager.close_all()

    app.on_shutdown.append(_on_shutdown)

    async def list_terminals(_: web.Request) -> web.Response:
        return web.json_response({"terminals": manager.list_all()})

    async def create_terminal(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        try:
            entry = manager.create(
                host_id=host_id,
                title=str(body.get("title") or ""),
                cols=int(body.get("cols") or 120),
                rows=int(body.get("rows") or 30),
                initial_command=str(body.get("command") or ""),
            )
            return web.json_response({"ok": True, "terminal": entry.snapshot()})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_terminal(request: web.Request) -> web.Response:
        tid = request.match_info["terminal_id"]
        if not await manager.remove_or_kill(tid):
            return web.json_response({"ok": False, "error": f"unknown terminal: {tid}"}, status=404)
        return web.json_response({"ok": True})

    async def clear_finished_terminals(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "removed": manager.clear_finished()})

    async def resize_terminal(request: web.Request) -> web.Response:
        tid = request.match_info["terminal_id"]
        entry = manager.get(tid)
        if entry is None:
            return web.json_response({"ok": False, "error": f"unknown pty terminal: {tid}"}, status=404)
        body = await request.json()
        entry.session.resize(int(body.get("cols") or 120), int(body.get("rows") or 30))
        return web.json_response({"ok": True})

    async def complete_terminal(request: web.Request) -> web.Response:
        tid = request.match_info["terminal_id"]
        entry = manager.get(tid)
        if entry is None:
            return web.json_response({"suggestions": []})
        body = await request.json() if request.can_read_body else {}
        items = await _complete_terminal_line(hub, entry, str(body.get("line") or ""), dir_cache)
        return web.json_response({"suggestions": items})

    async def ws_terminal(request: web.Request) -> web.WebSocketResponse:
        return await _handle_terminal_ws(request, manager, hub)

    app.add_routes([
        web.get("/api/terminals", list_terminals),
        web.post("/api/terminals", create_terminal),
        web.post("/api/terminals/clear-finished", clear_finished_terminals),
        web.delete("/api/terminals/{terminal_id}", delete_terminal),
        web.post("/api/terminals/{terminal_id}/resize", resize_terminal),
        web.post("/api/terminals/{terminal_id}/complete", complete_terminal),
        web.get("/ws/terminal/{terminal_id}", ws_terminal),
    ])
    return manager


async def _serve_pty_ws(ws: web.WebSocketResponse, entry: TerminalEntry) -> None:
    loop = asyncio.get_running_loop()
    sub_id, replay, queue = entry.session.subscribe(loop)
    try:
        if replay:
            await ws.send_json({"type": "replay", "data": replay})

        async def _writer() -> None:
            while True:
                chunk = await queue.get()
                if chunk is None:
                    if not ws.closed:
                        await ws.send_json({"type": "exit", "exit_code": entry.session.exit_code})
                    return
                if not ws.closed:
                    await ws.send_json({"type": "output", "data": chunk})

        writer_task = asyncio.create_task(_writer())
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    payload = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                msg_type = payload.get("type")
                if msg_type == "input":
                    data = payload.get("data")
                    if isinstance(data, str):
                        entry.session.write(data)
                elif msg_type == "resize":
                    cols = int(payload.get("cols") or 120)
                    rows = int(payload.get("rows") or 30)
                    entry.session.resize(cols, rows)
        finally:
            writer_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await writer_task
    finally:
        entry.session.unsubscribe(sub_id)


async def _serve_bg_job_ws(ws: web.WebSocketResponse, hub: ControlPlaneHub, proc_id: str) -> None:
    job = hub.processes.get_job(proc_id)
    if job is None:
        return
    await ws.send_json({
        "type": "output",
        "data": _normalize_crlf(f"\x1b[90m$ {job.command}  (pid {job.pid}, cwd {job.cwd})\x1b[0m\n"),
    })
    offset = 0

    async def _tail() -> None:
        nonlocal offset
        while not ws.closed:
            try:
                text, next_offset, status, exit_code = hub.processes.read_chunk_at(
                    proc_id, offset=offset
                )
            except KeyError:
                return
            offset = next_offset
            if text:
                await ws.send_json({"type": "output", "data": _normalize_crlf(text)})
            if status != "running" and not text:
                await ws.send_json({
                    "type": "output",
                    "data": _normalize_crlf(f"\n\x1b[90m[background process {status}, exit_code={exit_code}]\x1b[0m\n"),
                })
                await ws.send_json({"type": "exit", "exit_code": exit_code})
                return
            await asyncio.sleep(0.15)

    tail_task = asyncio.create_task(_tail())
    try:
        async for _ in ws:
            pass
    finally:
        tail_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await tail_task


async def _serve_fg_task_ws(ws: web.WebSocketResponse, hub: ControlPlaneHub, task_id: str) -> None:
    sent_len = 0

    async def _watch() -> None:
        nonlocal sent_len
        while not ws.closed:
            task = hub.processes.get_foreground_task(task_id)
            if task is None:
                return
            cur = task.output
            if len(cur) > sent_len:
                delta = cur[sent_len:]
                sent_len = len(cur)
                await ws.send_json({"type": "output", "data": _normalize_crlf(delta)})
            if task.status != "running":
                await ws.send_json({"type": "exit", "exit_code": task.exit_code})
                return
            await asyncio.sleep(0.15)

    watch_task = asyncio.create_task(_watch())
    try:
        async for _ in ws:
            pass
    finally:
        watch_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watch_task
