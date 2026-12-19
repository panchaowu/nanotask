"""SelfDevPack: workspace diagnostics, Git worktrees, and opt-in NanoTask tracing and reload."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from nanotask.core import (
    ExecutionTarget,
    PackRegistrar,
    Store,
    ToolContext,
    ToolResult,
    tool,
)
from nanotask.packs.selfdev.diagnostics import run_diagnostics
from nanotask.packs.selfdev.trace import DEFAULT_TRACE_LIMIT, read_run_trace
from nanotask.packs.selfdev.worktree import SelfDevManager
from nanotask.platform.target import LocalTarget, active_worktree_target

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


class SelfDevPack:
    """Layered dev pack: always-on diagnostics, Git-only worktrees, and opt-in self-development tools."""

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
        on_reload: ReloadCallback | None = None,
    ) -> None:
        self.target = target
        self.read_only = read_only
        self.store = store
        self.manager = manager
        self.self_dev_enabled = self_dev_enabled
        self.on_reload = on_reload

    def register(self, registrar: PackRegistrar) -> None:
        target = self.target

        @tool(
            name="read_lints",
            description="Run fast static diagnostics (ruff, mypy, tsc) on specified workspace file paths and return exact line-numbered errors.",
            read_only=True,
        )
        async def read_lints(paths: list[str] | str | None = None, ctx: ToolContext | None = None) -> str:
            report = await run_diagnostics(active_worktree_target(target, ctx), _coerce_str_list(paths))
            return json.dumps(report, ensure_ascii=False, indent=2)

        registrar.add_tool(read_lints)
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

    def _register_worktree_tool(
        self,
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
                "'discard' (worktree_id), 'activate' (worktree_id), 'deactivate'. "
                "Start and activate set the default local tool root to the worktree."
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
            ctx: ToolContext | None = None,
        ) -> str:
            act = action.strip().lower()
            state = ctx.state.pack_data if ctx is not None else None
            if act in {"start", "activate"}:
                wt = (await manager.start(name or "change", base_ref=base_ref or "HEAD")
                      if act == "start" else manager.require_worktree(worktree_id))
                snapshot = wt.snapshot()
                if state is not None and isinstance(self.target, LocalTarget):
                    rel_path = wt.path.relative_to(self.target.workspace).as_posix()
                    scope = self.target.scoped(rel_path)
                    state["active_worktree"] = {
                        "worktree_id": wt.worktree_id, "path": scope.workspace, "rel_path": rel_path,
                    }
                    snapshot["rel_path"] = rel_path
                return json.dumps(snapshot, ensure_ascii=False, indent=2)
            if act == "deactivate":
                if state is not None:
                    state.pop("active_worktree", None)
                return '{"active_worktree": null}'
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
            if act in {"apply", "discard"}:
                res = (await manager.apply(worktree_id, commit_message=commit_message)
                       if act == "apply" else await manager.discard(worktree_id))
                if state is not None and state.get("active_worktree", {}).get("worktree_id") == worktree_id:
                    state.pop("active_worktree")
                return json.dumps(res, ensure_ascii=False, indent=2)
            raise ValueError(
                f"unsupported worktree action '{action}'; use start|list|diff|verify|apply|discard|activate|deactivate"
            )

        registrar.add_tool(worktree)
