"""SelfDevPack: universal everyday dev tools (read_lints, todo_write), unified Git worktree action tool, and opt-in NanoTask self-reload."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from nanotask.core import (
    Artifact,
    ExecutionTarget,
    PackRegistrar,
    Store,
    ToolContext,
    ToolResult,
    new_id,
    tool,
)
from nanotask.packs.selfdev.diagnostics import run_diagnostics
from nanotask.packs.selfdev.trace import DEFAULT_TRACE_LIMIT, read_run_trace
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
    """Layered dev pack: always-on read_lints/todo_write + Git-only `worktree` tool + opt-in NanoTask `selfdev_reload`."""

    name = "selfdev"
    version = "2.1.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        target: ExecutionTarget,
        *,
        read_only: bool = False,
        store: Store | None = None,
        manager: SelfDevManager | None = None,
        self_dev_enabled: bool = False,
        include_todo_tool: bool = False,
        on_reload: ReloadCallback | None = None,
    ) -> None:
        self.target = target
        self.read_only = read_only
        self.store = store
        self.manager = manager
        self.self_dev_enabled = self_dev_enabled
        self.include_todo_tool = include_todo_tool
        self.on_reload = on_reload

    def register(self, registrar: PackRegistrar) -> None:
        target = self.target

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
        if self.include_todo_tool:
            registrar.add_tool(todo_write)
        if self.self_dev_enabled and self.store is not None:
            self._register_trace_tool(registrar, self.store)

        if self.read_only:
            return

        if self.manager is not None:
            self._register_worktree_tool(registrar, self.manager, self.self_dev_enabled)

        if self.self_dev_enabled and self.on_reload is not None:
            on_reload = self.on_reload

            @tool(
                name="selfdev_reload",
                description="Trigger a graceful supervised hot-reload of NanoTask (under --supervised watchdog with automatic rollback if health check fails).",
            )
            async def selfdev_reload(reason: str = "apply verified self-dev changes") -> str:
                res = await on_reload(reason)
                return json.dumps(res, ensure_ascii=False)

            registrar.add_tool(selfdev_reload)

    @staticmethod
    def _register_trace_tool(registrar: PackRegistrar, store: Store) -> None:
        @tool(
            name="inspect_run_trace",
            description=(
                "Summarize stored run and checkpoint diagnostics with a page of event metadata. "
                "Omit run_id for the current run; other runs must belong to this thread. "
                "The page limit is capped at 50. Use next_after_seq as after_seq "
                "to continue when has_more is true."
            ),
            read_only=True,
        )
        async def inspect_run_trace(
            run_id: str = "",
            after_seq: int = 0,
            limit: int = DEFAULT_TRACE_LIMIT,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            if ctx is None:
                return ToolResult.error("run context is required", name="inspect_run_trace")
            run_id = ctx.run_id if run_id == "" else run_id
            try:
                report = await read_run_trace(
                    store,
                    run_id,
                    after_seq=after_seq,
                    limit=limit,
                    thread_id=ctx.state.thread_id if run_id != ctx.run_id else None,
                )
            except ValueError as exc:
                return ToolResult.error(str(exc), call_id=ctx.call_id, name="inspect_run_trace")
            return ToolResult.ok(
                json.dumps(report, ensure_ascii=False, separators=(",", ":")),
                call_id=ctx.call_id,
                name="inspect_run_trace",
            )

        registrar.add_tool(inspect_run_trace)

    @staticmethod
    def _register_worktree_tool(
        registrar: PackRegistrar,
        manager: SelfDevManager,
        self_dev_enabled: bool,
    ) -> None:
        @tool(
            name="worktree",
            description=(
                "Manage isolated Git worktrees for safe development, testing, and atomic merge. "
                "Actions: 'start' (name, base_ref), 'list', 'diff' (worktree_id), "
                "'verify' (worktree_id, verify_cmd, run_canary), 'apply' (worktree_id, commit_message), "
                "'discard' (worktree_id)."
            ),
        )
        async def worktree(
            action: str,
            name: str = "",
            worktree_id: str = "",
            base_ref: str = "HEAD",
            verify_cmd: str = "",
            run_canary: bool = True,
            commit_message: str = "",
        ) -> str:
            act = action.strip().lower()
            if act == "start":
                wt = await manager.start(name or "change", base_ref=base_ref or "HEAD")
                return json.dumps(wt.snapshot(), ensure_ascii=False, indent=2)
            if act == "list":
                return json.dumps(manager.list_worktrees(), ensure_ascii=False, indent=2)
            if act == "diff":
                return json.dumps(await manager.diff(worktree_id), ensure_ascii=False, indent=2)
            if act == "verify":
                report = await manager.verify(
                    worktree_id,
                    verify_cmd=verify_cmd,
                    self_dev_mode=self_dev_enabled,
                    run_canary=run_canary if self_dev_enabled else False,
                )
                return json.dumps(report, ensure_ascii=False, indent=2)
            if act == "apply":
                res = await manager.apply(worktree_id, commit_message=commit_message)
                return json.dumps(res, ensure_ascii=False, indent=2)
            if act == "discard":
                res = await manager.discard(worktree_id)
                return json.dumps(res, ensure_ascii=False, indent=2)
            raise ValueError(
                f"unsupported worktree action '{action}'; use start|list|diff|verify|apply|discard"
            )

        registrar.add_tool(worktree)
