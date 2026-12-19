from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from nanotask import HarnessBuilder, ProviderResponse, ReplayProvider, tool
from nanotask.app import HostConfig, HostRegistry, coding_harness
from nanotask.core import EventKind
from nanotask.providers import OpenAIProvider
from nanotask.server import ControlPlaneHub
from nanotask.server.protocol import MissionView
from nanotask.storage import SQLiteStore


def cmd(kind: str, **payload: object) -> dict[str, object]:
    return {"type": kind, "payload": payload}


async def test_quick_settings_preserve_auth_and_skip_cached_probe(tmp_path: Path) -> None:
    provider = OpenAIProvider(api_key="test-fixture-token")
    hub = ControlPlaneHub(harness=coding_harness(tmp_path, provider=provider))
    settings = hub.projection.snapshot.settings.provider
    settings.available_models = ["fast", "deep"]
    probe = AsyncMock()
    hub._probe_provider = probe
    try:
        await hub.handle_command(cmd("cmd.settings.update", model="deep", reasoning_effort="high"))
        assert provider.model == "deep" and provider.reasoning_effort == "high"
        assert provider.configured_key == "test-fixture-token"
        assert settings.available_models == ["fast", "deep"]
        probe.assert_not_awaited()
        for model in ("deepseek-v3", "zhuzhu-deepseek-v4.1-flash", "zhuzhu-glm-5.4", "zhuzhu-kimi-k3.1-pro",
                      "zhuzhu-qwen4-max", "zhuzhu-minimax-m4", "zhuzhu-grok-4.7", "zhuzhu-hy4flash",
                      "hunyuan", "zhuzhu-mimo-v2.6-pro", "zhuzhu-step-5", "claude-sonnet", "gemini-3"):
            await hub.handle_command(cmd("cmd.settings.update", model=model))
            assert provider.api_surface == settings.api_surface == "chat"
        for model in ("openai/GPT-5", "zhuzhu-gpt-6.2-sol", "zhuzhu-gpt-6.1-terra", "o1", "o3-mini", "zhuzhu-o4-mini", "codex-mini-latest"):
            await hub.handle_command(cmd("cmd.settings.update", model=model))
            assert provider.api_surface == settings.api_surface == "responses"
        await hub.handle_command(cmd("cmd.settings.update", model="gpt-4.1", api_surface="chat"))
        assert provider.api_surface == settings.api_surface == "chat"
        await hub.handle_command(cmd("cmd.settings.update", refresh_models=True))
        probe.assert_awaited_once_with(broadcast=False)
    finally:
        await hub.close()


async def test_window_update_reaches_running_engine_and_projection(tmp_path: Path) -> None:
    harness = coding_harness(tmp_path, provider=ReplayProvider([ProviderResponse(text="done")]))
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    try:
        started = await hub.handle_command(cmd("cmd.run.start", prompt="test"))
        handle = hub.supervisor.get(started["run_id"])
        assert handle is not None
        context = hub.projection.snapshot.runs[handle.run_id].context
        context.last_real_input_tokens = 16000
        await hub.handle_command(cmd("cmd.policy.update", context_window_tokens=64000))
        assert handle.engine.budget.context_window_tokens == 64000
        assert handle.engine.context_assembler.context_window_tokens == 64000
        assert context.context_window_tokens == 64000 and context.occupancy_pct == 25.0
        await handle.wait()
    finally:
        await hub.close()


async def test_thread_workspace_and_checkpoint_survive_repo_switch(tmp_path: Path) -> None:
    a, b = tmp_path / "repo-a", tmp_path / "repo-b"
    for path in (a, b):
        path.mkdir()
    database = tmp_path / "sessions.sqlite"

    def make_hub(root: Path, provider: ReplayProvider, store: SQLiteStore) -> ControlPlaneHub:
        hosts = HostRegistry([HostConfig(id="local", workspace=str(root))], discover_ssh_config=False)
        return ControlPlaneHub(harness=coding_harness(root, provider=provider, store=store), hosts=hosts)

    store = SQLiteStore(database)
    hub = make_hub(a, ReplayProvider([]), store)
    try:
        ta = (await hub.handle_command(cmd("cmd.thread.create")))["thread_id"]
        started = await hub.handle_command(cmd("cmd.run.start", thread_id=ta, prompt="A", read_only=True))
        rid = started["run_id"]
        run = hub.supervisor.get(rid)
        assert run is not None and run.state.metadata["read_only"] is True
        with pytest.raises(Exception, match="exhausted"):
            await run.wait()
        tb = (await hub.handle_command(cmd("cmd.thread.create")))["thread_id"]
        await hub.handle_command(cmd("cmd.host.configure", workspace=str(b)))
        await hub.handle_command(cmd("cmd.thread.select", thread_id=ta))
        assert hub.hosts.get_config("local").workspace == str(a)
        await hub.handle_command(cmd("cmd.thread.select", thread_id=tb))
        assert hub.hosts.get_config("local").workspace == str(b)
    finally:
        await hub.close()
        store.close()

    store = SQLiteStore(database)
    hub = make_hub(b, ReplayProvider([ProviderResponse(text="resumed A"), ProviderResponse(text="ran B")]), store)
    try:
        await hub.hydrate_from_store()
        snap = hub.projection.snapshot
        assert (snap.threads[ta].workspace, snap.threads[tb].workspace) == (str(a), str(b))
        await hub.handle_command(cmd("cmd.thread.select", thread_id=tb))
        await hub.handle_command(cmd("cmd.run.resume", run_id=rid))
        resumed = hub.supervisor.get(rid)
        assert resumed is not None and resumed.state.metadata["read_only"] is True
        assert (await resumed.wait()).final_text == "resumed A"
        assert hub.hosts.get_config("local").workspace == str(a)
        result = await hub.handle_command(cmd("cmd.run.start", thread_id=tb, prompt="B"))
        second = hub.supervisor.get(result["run_id"])
        assert second is not None and (await second.wait()).final_text == "ran B"
        assert snap.runs[second.run_id].workspace == str(b)
        assert hub.hosts.get_config("local").workspace == str(b)
    finally:
        await hub.close()
        store.close()


async def test_fork_and_pins_survive_hydration(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "continuity.sqlite3")
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([
        ProviderResponse(text="first result"), ProviderResponse(text="second result"),
    ])).build()
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    first = await hub.handle_command(cmd("cmd.run.start", prompt="first", host_id="remote"))
    handle = hub.supervisor.get(first["run_id"])
    assert handle is not None
    await handle.wait()
    view = hub.projection.snapshot.runs[first["run_id"]]
    view.mission = MissionView(goal="finish project")
    await hub.handle_command(cmd("cmd.context.pin", run_id=first["run_id"], fact="verified evidence"))
    fork = await hub.handle_command(cmd("cmd.run.fork", run_id=first["run_id"]))
    await hub.close()

    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    try:
        await hub.hydrate_from_store()
        assert hub.projection.snapshot.runs[first["run_id"]].host_id == "remote"
        assert hub.projection.snapshot.threads[fork["thread_id"]].run_ids == [first["run_id"]]
        second = await hub.handle_command(cmd("cmd.run.start", prompt="continue", thread_id=fork["thread_id"]))
        continued = hub.supervisor.get(second["run_id"])
        assert continued is not None
        assert [m.plain_text() for m in continued.state.messages] == ["first", "first result", "continue"]
        assert continued.state.pack_data["mission"]["goal"] == "finish project"
        assert continued.state.pinned_facts == ["verified evidence"]
        await continued.wait()
        await hub.handle_command(cmd("cmd.thread.delete", thread_id=fork["thread_id"]))
        assert first["run_id"] in hub.projection.snapshot.runs
    finally:
        await hub.close()
        store.close()


async def test_reload_drains_through_durable_finish(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "reload.sqlite3")
    requested = asyncio.Event()
    proceed = asyncio.Event()
    reloaded = asyncio.Event()

    @tool(name="ask_reload")
    async def ask_reload() -> str:
        await hub.request_supervised_reload("test")
        requested.set()
        await proceed.wait()
        return "reload queued"

    from nanotask import ToolCall

    harness = HarnessBuilder().with_store(store).with_tool(ask_reload).with_provider(ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("reload", "ask_reload"),)),
        ProviderResponse(text="complete summary"),
    ])).build()
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    hub.set_reload_trigger(reloaded.set)
    try:
        started = await hub.handle_command(cmd("cmd.run.start", prompt="upgrade"))
        await asyncio.wait_for(requested.wait(), timeout=3)
        await asyncio.sleep(0.4)
        assert not reloaded.is_set()
        proceed.set()
        await asyncio.wait_for(reloaded.wait(), timeout=3)
        summary = await store.get_run_summary(started["run_id"])
        assert summary is not None and summary["final_text"] == "complete summary"
        assert (await store.list_events(started["run_id"]))[-1].kind == EventKind.RUN_FINISHED
    finally:
        proceed.set()
        await hub.close()
        store.close()
