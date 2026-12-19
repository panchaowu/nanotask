"""End-to-end tests for async background subagents, SSH inheritance, model override, and live UI projection."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from nanotask.app import HostConfig, HostRegistry, RunSupervisor, coding_harness
from nanotask.core import (
    ExecutionTarget,
    ProviderResponse,
    ReplayProvider,
    ToolCall,
)
from nanotask.packs import SubagentRegistry
from nanotask.platform import LocalTarget
from nanotask.providers import OpenAIProvider
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore


class _StubHostDir:
    def __init__(self, roots: dict[str, Path]) -> None:
        self._roots = roots

    def list_hosts_info(self) -> list[dict[str, Any]]:
        return [
            {"id": hid, "host": hid, "workspace": str(p), "connected": True, "os_info": "TestOS"}
            for hid, p in self._roots.items()
        ]

    def resolve_host_id(self, ref: str) -> str:
        if ref in self._roots:
            return ref
        if f"ssh://{ref}" in self._roots:
            return f"ssh://{ref}"
        raise KeyError(ref)

    def get_target(self, host_id: str) -> ExecutionTarget:
        return LocalTarget(self._roots[host_id], name=host_id)

    async def probe_host(self, host_id: str) -> dict[str, Any]:
        return {"ok": True, "host_id": host_id}

    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None:
        return None

    def record_exec_finish(
        self,
        task_id: str | None,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool,
    ) -> None:
        return None


def test_provider_with_model_preserves_endpoint_and_overrides_model() -> None:
    parent = OpenAIProvider(
        base_url="http://127.0.0.1:8765/v1",
        model="zhuzhu-hy4flash",
        api_key="sk-test-secret",
        api_surface="responses",
    )
    assert parent.with_model("") is parent
    assert parent.with_model("zhuzhu-hy4flash") is parent

    child = parent.with_model("zhuzhu-gpt-6.1-sol")
    assert child is not parent
    assert child.model == "zhuzhu-gpt-6.1-sol"
    assert child.transport.base_url == "http://127.0.0.1:8765/v1"
    assert child.transport.headers.get("Authorization") == "Bearer sk-test-secret"
    assert child.api_surface == "responses"


async def test_async_subagent_inherits_ssh_and_streams_to_hub_projection(tmp_path: Path) -> None:
    local_ws = tmp_path / "local"
    mac_ws = tmp_path / "mac"
    local_ws.mkdir()
    mac_ws.mkdir()
    (mac_ws / "hello.txt").write_text("from-mac-device\n", encoding="utf-8")

    # Shared ReplayProvider serves parent turn 1 (spawn async), child turn 1 (read mac file),
    # child turn 2 (final report), parent turn 2 (subagent_wait), parent turn 3 (final summary).
    # We use a tiny router provider so parent and child responses never interleave nondeterministically.
    class _RoleRoutingProvider(ReplayProvider):
        def __init__(self) -> None:
            super().__init__([])
            self.parent_step = 0
            self.child_step = 0
            self.child_seen_tools: list[str] = []
            self.model = "zhuzhu-hy4flash"

        def with_model(self, model: str) -> _RoleRoutingProvider:
            clone = _RoleRoutingProvider()
            clone.model = model
            clone.child_seen_tools = self.child_seen_tools
            return clone

        async def complete(self, system_prompt: str, messages: Any, tools: Any, **kwargs: Any) -> ProviderResponse:
            tool_names = [t.name for t in tools]
            is_child = "spawn_subagent" not in tool_names
            if is_child:
                self.child_seen_tools[:] = tool_names
                self.child_step += 1
                if self.child_step == 1:
                    await asyncio.sleep(0.05)
                    return ProviderResponse(
                        text="",
                        tool_calls=[
                            ToolCall(id="child_tc1", name="host_read", arguments={"host": "mac", "path": "hello.txt"})
                        ],
                    )
                return ProviderResponse(text="Child inspected mac: hello.txt says from-mac-device.")

            self.parent_step += 1
            if self.parent_step == 1:
                return ProviderResponse(
                    text="",
                    tool_calls=[
                        ToolCall(
                            id="p_tc1",
                            name="spawn_subagent",
                            arguments={
                                "prompt": "Check hello.txt on mac",
                                "role": "explore",
                                "host": "mac",
                                "model": "zhuzhu-gpt-6.1-sol",
                                "background": True,
                            },
                        )
                    ],
                )
            if self.parent_step == 2:
                return ProviderResponse(
                    text="",
                    tool_calls=[ToolCall(id="p_tc2", name="subagent_wait", arguments={"timeout": 10})],
                )
            return ProviderResponse(text="Async subagent completed on mac.")

    provider = _RoleRoutingProvider()
    db = tmp_path / "nanotask.db"
    store = SQLiteStore(db)
    hosts = HostRegistry(
        [HostConfig(id="local", mode="local", workspace=str(local_ws))],
        discover_ssh_config=False,
    )
    stub_dir = _StubHostDir({"local": local_ws, "ssh://mac": mac_ws})
    shared_registry = SubagentRegistry(max_concurrency=3)

    base = coding_harness(local_ws, provider=provider, store=store)
    hub = ControlPlaneHub(harness=base, supervisor=RunSupervisor(), hosts=hosts)

    harness = coding_harness(
        local_ws,
        provider=provider,
        target=LocalTarget(local_ws, name="local"),
        store=store,
        host_directory=stub_dir,
        subagent_registry=shared_registry,
        child_event_listener=hub._on_run_event,
        on_child_started=hub._on_child_started,
    )
    harness.event_bus.add_listener(hub._on_run_event)
    hub.projection.register_run("run_root", "th_1", host_id="local", workspace=str(local_ws), prompt="Check mac async")

    res = await harness.run("Check mac async", run_id="run_root", thread_id="th_1")
    assert res.status.value == "completed"

    # Child inherited multi-device SSH tools (host_list/host_connect/host_read/host_list_dir)
    assert {"host_list", "host_connect", "host_read", "host_list_dir"} <= set(provider.child_seen_tools)

    # Child was registered live into UIProjection with parent_run_id, role, background, host_id, model
    child_views = [r for r in hub.projection.snapshot.runs.values() if r.parent_run_id == "run_root"]
    assert len(child_views) == 1
    cv = child_views[0]
    assert cv.role == "explore"
    assert cv.background is True
    assert cv.host_id == "ssh://mac"
    assert cv.model == "zhuzhu-gpt-6.1-sol"
    assert cv.status == "completed"
    assert "from-mac-device" in cv.final_text
    assert len(cv.tool_calls) == 1
    assert cv.tool_calls[0].name == "host_read"

    # Child did NOT pollute parent thread's top-level run_ids
    assert cv.run_id not in hub.projection.snapshot.threads["th_1"].run_ids

    # Shared SubagentRegistry still remembers the child for subsequent turns
    listed = shared_registry.list_for_thread("th_1")
    assert len(listed) == 1
    assert json.loads(json.dumps(listed[0].snapshot()))["status"] == "completed"


async def test_audit_fixes_isolated_cache_key_bounded_child_turns_scope_validation_and_shell_info(
    tmp_path: Path,
) -> None:
    import pytest

    from nanotask.core import RunBudget
    from nanotask.packs.subagents.roles import WriteScopeRegistry

    # 1. WriteScopeRegistry rejects prose descriptions and normalizes paths
    reg = WriteScopeRegistry()
    with pytest.raises(RuntimeError, match="Invalid write scope"):
        reg.acquire("root1", "c1", "Only .nanotask/worktrees/foo; app runtime and core only")
    reg.acquire("root1", "c1", "./ui/src/")
    with pytest.raises(RuntimeError, match="overlaps"):
        reg.acquire("root1", "c2", "ui/src/panels")

    # 2. Block 0 includes Local Execution Environment (shell dialect + active Python)
    seen_cache_keys: list[tuple[bool, str | None]] = []

    class _CacheKeyProbe(ReplayProvider):
        def __init__(self) -> None:
            super().__init__([])
            self.root_done = False
            self.child_turn = 0

        async def complete(self, system_prompt: str, messages: Any, tools: Any, **kwargs: Any) -> ProviderResponse:
            is_child = "spawn_subagent" not in [t.name for t in tools]
            seen_cache_keys.append((is_child, kwargs.get("cache_key")))
            if is_child:
                self.child_turn += 1
                # Vary arguments so AntiThrashHook doesn't stop at 4 repeats, testing the 20-turn cap directly!
                return ProviderResponse(
                    text="",
                    tool_calls=[ToolCall(id=f"loop_{self.child_turn}", name="glob", arguments={"pattern": f"*.py{self.child_turn}"})],
                )
            if not self.root_done:
                self.root_done = True
                return ProviderResponse(
                    text="",
                    tool_calls=[
                        ToolCall(
                            id="sp1",
                            name="spawn_subagent",
                            arguments={"prompt": "loop forever", "role": "explore", "scope": "."},
                        )
                    ],
                )
            return ProviderResponse(text="done")

    probe = _CacheKeyProbe()
    harness = coding_harness(
        tmp_path,
        provider=probe,
        budget=RunBudget(max_turns=0),  # Unlimited root run!
    )
    assert "[Local Execution Environment]" in harness.system_prompt

    res = await harness.run("test child cap", run_id="r_root", thread_id="th_shared")
    assert res.status.value == "completed"

    root_keys = {k for is_child, k in seen_cache_keys if not is_child}
    child_keys = {k for is_child, k in seen_cache_keys if is_child}
    assert root_keys == {"th_shared"}
    assert len(child_keys) == 1
    child_key = next(iter(child_keys))
    assert child_key is not None and child_key.startswith("th_shared:sub_")
    # Child must have stopped at 20 turns (NOT 0/unlimited!)
    child_turn_calls = sum(1 for is_child, _ in seen_cache_keys if is_child)
    assert child_turn_calls == 20
