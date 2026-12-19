"""SelfDevPack: live diagnostics (read_lints), structured todo progress, isolated worktree self-dev, Canary verification & supervised reload."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from nanotask.core import (
    Artifact,
    ExecutionTarget,
    PackRegistrar,
    ToolContext,
    ToolResult,
    new_id,
    tool,
)
from nanotask.packs.selfdev.diagnostics import run_diagnostics
from nanotask.packs.selfdev.worktree import SelfDevManager

ReloadCallback = Callable[[str], Awaitable[dict[str, Any]]]


def _coerce_str_list(raw: list[str] | str | None) -> list[str]:
    if isinstance(raw, list):
        return [str(p) for p in raw]
    if not isinstance(raw, str) or not raw.strip():
        return []
    stripped = raw.strip()
    if stripped.startswith("["):
        try:
            loaded = json.loads(stripped)
            if isinstance(loaded, list):
                return [str(p) for p in loaded]
        except ValueError:
            pass
    return [stripped]


def _coerce_todo_items(raw: list[dict[str, Any]] | str) -> list[dict[str, str]]:
    items: list[Any] = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str) and raw.strip():
        stripped = raw.strip()
        if stripped.startswith("["):
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, list):
                    items = loaded
            except ValueError:
                pass
        if not items:
            items = [
                {"id": f"t{i}", "content": ln.lstrip("0123456789.-* )").strip(), "status": "pending"}
                for i, ln in enumerate(stripped.splitlines(), start=1)
                if ln.strip()
            ]
    normalized: list[dict[str, str]] = []
    for idx, item in enumerate(items[:40], start=1):
        if not isinstance(item, dict):
            continue
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        status = str(item.get("status", "pending")).strip().lower()
        if status not in {"pending", "in_progress", "completed", "cancelled"}:
            status = "pending"
        normalized.append({
            "id": str(item.get("id") or f"t{idx}"),
            "content": content,
            "status": status,
        })
    return normalized


class SelfDevPack:
    """Self-iteration capability pack: diagnostics, structured plans, worktree isolation, Canary verification, and supervised reload."""

    name = "selfdev"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        target: ExecutionTarget,
        *,
        read_only: bool = False,
        manager: SelfDevManager | None = None,
        on_reload: ReloadCallback | None = None,
    ) -> None:
        self.target = target
        self.read_only = read_only
        self.manager = manager
        self.on_reload = on_reload

    def register(self, registrar: PackRegistrar) -> None:
        target = self.target
        manager = self.manager
        on_reload = self.on_reload

        @tool(
            name="read_lints",
            description="Run fast static diagnostics (ruff, mypy, tsc) on specified workspace file paths and return exact line-numbered errors.",
            read_only=True,
        )
        async def read_lints(paths: list[str] | str | None = None) -> str:
            report = await run_diagnostics(target, _coerce_str_list(paths))
            return json.dumps(report, ensure_ascii=False, indent=2)

        @tool(
            name="todo_write",
            description="Create or update the structured task checklist for this run so multi-step plans stay visible in the UI.",
        )
        async def todo_write(
            items: list[dict[str, Any]] | str,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            normalized = _coerce_todo_items(items)
            if ctx is not None:
                ctx.state.pack_data["todos"] = normalized
                ctx.emit_artifact(
                    Artifact(
                        id=new_id("todos"),
                        kind="todos",
                        title="Task Progress",
                        data={"items": normalized},
                    )
                )
            done = sum(1 for x in normalized if x["status"] == "completed")
            return ToolResult.ok(
                json.dumps(
                    {"ok": True, "completed": done, "total": len(normalized), "items": normalized},
                    ensure_ascii=False,
                ),
                call_id=ctx.call_id if ctx else "",
                name="todo_write",
            )

        registrar.add_tool(read_lints)
        registrar.add_tool(todo_write)

        if self.read_only or manager is None:
            return

        self._register_worktree_tools(registrar, manager, on_reload)

    @staticmethod
    def _register_worktree_tools(
        registrar: PackRegistrar,
        manager: SelfDevManager,
        on_reload: ReloadCallback | None,
    ) -> None:
        @tool(
            name="selfdev_start",
            description="Create an isolated Git worktree & branch for safe self-iteration without touching the running process.",
        )
        async def selfdev_start(name: str, base_ref: str = "HEAD") -> str:
            wt = await manager.start(name, base_ref=base_ref)
            return json.dumps(wt.snapshot(), ensure_ascii=False, indent=2)

        @tool(
            name="selfdev_list",
            description="List active isolated self-development Git worktrees and their verification status.",
            read_only=True,
        )
        async def selfdev_list() -> str:
            return json.dumps(manager.list_worktrees(), ensure_ascii=False, indent=2)

        @tool(
            name="selfdev_diff",
            description="Inspect git status, diff stat, and unified diff for a self-development worktree.",
            read_only=True,
        )
        async def selfdev_diff(worktree_id: str) -> str:
            return json.dumps(await manager.diff(worktree_id), ensure_ascii=False, indent=2)

        @tool(
            name="selfdev_verify",
            description="Run full verification gate inside a worktree: pytest (with architecture invariants), ruff, mypy, codegen check, UI build, and ephemeral Canary server boot.",
            read_only=True,
        )
        async def selfdev_verify(worktree_id: str, run_canary: bool = True) -> str:
            report = await manager.verify(worktree_id, run_canary=run_canary)
            return json.dumps(report, ensure_ascii=False, indent=2)

        @tool(
            name="selfdev_apply",
            description="Commit and merge a VERIFIED self-development worktree into the main branch after recording a last-known-good rollback ref.",
        )
        async def selfdev_apply(worktree_id: str, commit_message: str = "") -> str:
            res = await manager.apply(worktree_id, commit_message=commit_message)
            return json.dumps(res, ensure_ascii=False, indent=2)

        @tool(
            name="selfdev_discard",
            description="Discard and remove an isolated self-development worktree and its temporary branch.",
        )
        async def selfdev_discard(worktree_id: str) -> str:
            res = await manager.discard(worktree_id)
            return json.dumps(res, ensure_ascii=False, indent=2)

        registrar.add_tool(selfdev_start)
        registrar.add_tool(selfdev_list)
        registrar.add_tool(selfdev_diff)
        registrar.add_tool(selfdev_verify)
        registrar.add_tool(selfdev_apply)
        registrar.add_tool(selfdev_discard)

        if on_reload is not None:

            @tool(
                name="selfdev_reload",
                description="Trigger a graceful supervised hot-reload of NanoTask (under --supervised watchdog with automatic rollback if health check fails).",
            )
            async def selfdev_reload(reason: str = "apply verified self-dev changes") -> str:
                res = await on_reload(reason)
                return json.dumps(res, ensure_ascii=False)

            registrar.add_tool(selfdev_reload)
