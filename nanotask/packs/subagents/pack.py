"""SubagentPack: sync & async background child runs with roles, SSH inheritance, model override, and write-scope isolation."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nanotask.core import (
    CancellationToken,
    PackRegistrar,
    RunResult,
    ToolContext,
    ToolResult,
    new_id,
    tool,
)
from nanotask.packs.subagents.roles import DEFAULT_ROLES, SubagentRole, WriteScopeRegistry


@dataclass(frozen=True, slots=True)
class ChildRunRequest:
    child_run_id: str
    parent_run_id: str
    root_run_id: str
    role: SubagentRole
    prompt: str
    scope: str
    depth: int
    cancel: CancellationToken
    thread_id: str = ""
    host: str = ""
    model: str = ""
    background: bool = False


ChildRunner = Callable[[ChildRunRequest], Awaitable[RunResult]]


@dataclass(slots=True)
class ManagedSubagent:
    child_run_id: str
    parent_run_id: str
    root_run_id: str
    thread_id: str
    role: str
    prompt: str
    scope: str
    host: str
    model: str
    background: bool
    cancel: CancellationToken
    task: asyncio.Task[RunResult] | None = None
    result: RunResult | None = None
    error: str | None = None
    started_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None

    @property
    def status(self) -> str:
        if self.result is not None:
            return self.result.status.value
        if self.error is not None:
            return "failed"
        if self.cancel.is_cancelled:
            return "cancelled"
        if self.task is not None and self.task.done():
            return "completed"
        return "running"

    def snapshot(self, *, include_full_text: bool = False) -> dict[str, Any]:
        end = self.finished_at if self.finished_at is not None else time.monotonic()
        res = self.result
        text = res.final_text if res is not None else ""
        return {
            "child_run_id": self.child_run_id,
            "parent_run_id": self.parent_run_id,
            "role": self.role,
            "host": self.host or "inherited",
            "model": self.model or "inherited",
            "scope": self.scope,
            "background": self.background,
            "status": self.status,
            "outcome": res.outcome.value if res and res.outcome else None,
            "turns": res.turns if res is not None else 0,
            "elapsed_seconds": round(end - self.started_at, 1),
            "final_text": text if include_full_text else text[:400],
            "error": self.error or (res.error if res is not None else None),
        }


class SubagentRegistry:
    """Shared registry tracking async & sync subagents across multi-turn conversations."""

    def __init__(self, *, max_concurrency: int = 3) -> None:
        self.sem = asyncio.Semaphore(max(1, max_concurrency))
        self.scopes = WriteScopeRegistry()
        self.children: dict[str, ManagedSubagent] = {}

    def list_for_thread(self, thread_id: str) -> list[ManagedSubagent]:
        if not thread_id:
            return list(self.children.values())
        return [c for c in self.children.values() if c.thread_id == thread_id or not c.thread_id]

    async def cancel_one(self, child_run_id: str) -> dict[str, Any]:
        rec = self.children.get(child_run_id)
        if rec is None:
            raise KeyError(f"unknown child_run_id: {child_run_id}")
        rec.cancel.cancel("cancelled via subagent_cancel")
        if rec.task is not None and not rec.task.done():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(asyncio.shield(rec.task), timeout=3.0)
        return rec.snapshot(include_full_text=False)

    async def close_all(self) -> None:
        for rec in list(self.children.values()):
            if rec.task is not None and not rec.task.done():
                rec.cancel.cancel("registry closed")
                rec.task.cancel()
        for rec in list(self.children.values()):
            if rec.task is not None and not rec.task.done():
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await rec.task


class SubagentPack:
    name = "subagents"
    version = "2.1.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        child_runner: ChildRunner,
        *,
        roles: dict[str, SubagentRole] | None = None,
        max_depth: int = 2,
        max_concurrency: int = 3,
        registry: SubagentRegistry | None = None,
    ) -> None:
        self.child_runner = child_runner
        self.roles = dict(roles or DEFAULT_ROLES)
        self.max_depth = max_depth
        self._owns_registry = registry is None
        self.registry = registry or SubagentRegistry(max_concurrency=max_concurrency)

    def _launch_child(
        self,
        req: ChildRunRequest,
        *,
        locked_scope: bool,
    ) -> ManagedSubagent:
        rec = ManagedSubagent(
            child_run_id=req.child_run_id,
            parent_run_id=req.parent_run_id,
            root_run_id=req.root_run_id,
            thread_id=req.thread_id,
            role=req.role.name,
            prompt=req.prompt,
            scope=req.scope,
            host=req.host,
            model=req.model,
            background=req.background,
            cancel=req.cancel,
        )
        self.registry.children[req.child_run_id] = rec

        async def _execute() -> RunResult:
            try:
                async with self.registry.sem:
                    res = await self.child_runner(req)
                rec.result = res
                return res
            except BaseException as exc:
                rec.error = str(exc)
                raise
            finally:
                rec.finished_at = time.monotonic()
                if locked_scope:
                    self.registry.scopes.release(req.root_run_id, req.child_run_id)

        rec.task = asyncio.create_task(_execute(), name=f"subagent-{req.child_run_id}")
        return rec

    async def _handle_spawn(
        self,
        *,
        prompt: str,
        role: str,
        scope: str,
        host: str,
        model: str,
        background: bool,
        ctx: ToolContext | None,
    ) -> ToolResult:
        if ctx is None:
            return ToolResult.error("missing ToolContext", name="spawn_subagent")
        role_spec = self.roles.get(role)
        if role_spec is None:
            return ToolResult.error(
                f"unknown subagent role: {role}", call_id=ctx.call_id, name="spawn_subagent"
            )

        cur_depth = int(ctx.state.pack_data.get("subagent_depth", 0))
        if cur_depth >= self.max_depth:
            return ToolResult.error(
                f"subagent depth limit reached ({cur_depth} >= {self.max_depth})",
                call_id=ctx.call_id,
                name="spawn_subagent",
            )

        root_id = str(ctx.state.pack_data.get("root_run_id") or ctx.state.run_id)
        child_id = new_id("sub")
        locked_scope = False
        if role_spec.can_write:
            try:
                self.registry.scopes.acquire(root_id, child_id, scope)
                locked_scope = True
            except RuntimeError as exc:
                return ToolResult.error(str(exc), call_id=ctx.call_id, name="spawn_subagent")

        # Background subagents get an independent CancellationToken so they survive after the parent's turn ends.
        child_cancel = CancellationToken() if background else ctx.cancel.child()
        req = ChildRunRequest(
            child_run_id=child_id,
            parent_run_id=ctx.state.run_id,
            root_run_id=root_id,
            thread_id=ctx.state.thread_id,
            role=role_spec,
            prompt=prompt,
            scope=scope,
            depth=cur_depth + 1,
            cancel=child_cancel,
            host=host.strip(),
            model=model.strip(),
            background=background,
        )
        rec = self._launch_child(req, locked_scope=locked_scope)

        if background:
            return ToolResult.ok(
                json.dumps(rec.snapshot(include_full_text=False), ensure_ascii=False),
                call_id=ctx.call_id,
                name="spawn_subagent",
            )

        assert rec.task is not None
        res = await rec.task
        payload = {
            "child_run_id": res.run_id,
            "role": role_spec.name,
            "host": req.host or "inherited",
            "model": req.model or "inherited",
            "status": res.status.value,
            "outcome": res.outcome.value if res.outcome else None,
            "turns": res.turns,
            "final_text": res.final_text,
            "error": res.error,
        }
        return ToolResult.ok(
            json.dumps(payload, ensure_ascii=False),
            call_id=ctx.call_id,
            name="spawn_subagent",
        )

    async def _handle_wait(
        self,
        *,
        child_run_id: str,
        timeout: float,
        ctx: ToolContext | None,
    ) -> ToolResult:
        cid = child_run_id.strip()
        targets: list[ManagedSubagent]
        if cid:
            rec = self.registry.children.get(cid)
            if rec is None:
                return ToolResult.error(
                    f"unknown child_run_id: {cid}",
                    call_id=ctx.call_id if ctx else "",
                    name="subagent_wait",
                )
            targets = [rec]
        else:
            tid = ctx.state.thread_id if ctx else ""
            targets = [
                c
                for c in self.registry.list_for_thread(tid)
                if c.task is not None and not c.task.done()
            ]
            if not targets:
                all_recs = self.registry.list_for_thread(tid)
                return ToolResult.ok(
                    json.dumps(
                        {"waited": 0, "subagents": [r.snapshot(include_full_text=True) for r in all_recs[-10:]]},
                        ensure_ascii=False,
                    ),
                    call_id=ctx.call_id if ctx else "",
                    name="subagent_wait",
                )

        pending = [r.task for r in targets if r.task is not None and not r.task.done()]
        if pending:
            bounded = max(1.0, min(float(timeout), 600.0))
            await asyncio.wait(pending, timeout=bounded)

        return ToolResult.ok(
            json.dumps(
                {
                    "waited": len(targets),
                    "subagents": [r.snapshot(include_full_text=True) for r in targets],
                },
                ensure_ascii=False,
            ),
            call_id=ctx.call_id if ctx else "",
            name="subagent_wait",
        )

    def register(self, registrar: PackRegistrar) -> None:
        role_list = ", ".join(
            f"{r.name} ({'rw' if r.can_write else 'ro'})" for r in self.roles.values()
        )
        pack = self

        @tool(
            name="spawn_subagent",
            description=(
                f"Spawn an isolated child agent (inherits all SSH device connections & parent model by default). "
                f"Available roles: {role_list}. Set background=True for non-blocking async execution; "
                f"optionally specify host (e.g. 'mac', 'ios', 'android') or model override."
            ),
        )
        async def spawn_subagent(
            prompt: str,
            role: str = "explore",
            scope: str = ".",
            host: str = "",
            model: str = "",
            background: bool = False,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await pack._handle_spawn(
                prompt=prompt,
                role=role,
                scope=scope,
                host=host,
                model=model,
                background=background,
                ctx=ctx,
            )

        @tool(
            name="subagent_list",
            description="List all sync & async subagents spawned in the current session with live status, role, host, model, and progress.",
            read_only=True,
        )
        async def subagent_list(ctx: ToolContext | None = None) -> str:
            tid = ctx.state.thread_id if ctx else ""
            items = [r.snapshot(include_full_text=False) for r in pack.registry.list_for_thread(tid)]
            return json.dumps(items, ensure_ascii=False, indent=2)

        @tool(
            name="subagent_status",
            description="Check the live status and output of a specific subagent by child_run_id.",
            read_only=True,
        )
        async def subagent_status(child_run_id: str) -> str:
            rec = pack.registry.children.get(child_run_id.strip())
            if rec is None:
                return json.dumps({"error": f"unknown child_run_id: {child_run_id}"})
            return json.dumps(rec.snapshot(include_full_text=True), ensure_ascii=False, indent=2)

        @tool(
            name="subagent_wait",
            description="Wait for a specific async background subagent (or all running background subagents if child_run_id is empty) to finish and return full results.",
            read_only=True,
        )
        async def subagent_wait(
            child_run_id: str = "",
            timeout: float = 120.0,
            ctx: ToolContext | None = None,
        ) -> ToolResult:
            return await pack._handle_wait(child_run_id=child_run_id, timeout=timeout, ctx=ctx)

        @tool(
            name="subagent_cancel",
            description="Cancel a specific running async subagent without affecting the parent conversation.",
        )
        async def subagent_cancel(child_run_id: str) -> str:
            snap = await pack.registry.cancel_one(child_run_id.strip())
            return json.dumps(snap, ensure_ascii=False)

        registrar.add_tool(spawn_subagent)
        registrar.add_tool(subagent_list)
        registrar.add_tool(subagent_status)
        registrar.add_tool(subagent_wait)
        registrar.add_tool(subagent_cancel)
        if self._owns_registry:
            registrar.on_close(pack.registry.close_all)
