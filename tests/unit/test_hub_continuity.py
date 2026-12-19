from __future__ import annotations

import asyncio
from pathlib import Path

from nanotask import HarnessBuilder, ProviderResponse, ReplayProvider, tool
from nanotask.core import EventKind
from nanotask.server import ControlPlaneHub
from nanotask.server.protocol import MissionView
from nanotask.storage import SQLiteStore


def cmd(kind: str, **payload: object) -> dict[str, object]:
    return {"type": kind, "payload": payload}


async def test_fork_and_pins_survive_hydration(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "continuity.sqlite3")
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([
        ProviderResponse(text="first result"), ProviderResponse(text="second result"),
    ])).build()
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _: harness)
    first = await hub.handle_command(cmd("cmd.run.start", prompt="first", host_id="remote"))
    handle = hub.supervisor.get(first["run_id"])
    assert handle is not None
    await handle.wait()
    view = hub.projection.snapshot.runs[first["run_id"]]
    view.mission = MissionView(goal="finish project")
    await hub.handle_command(cmd("cmd.context.pin", run_id=first["run_id"], fact="verified evidence"))
    fork = await hub.handle_command(cmd("cmd.run.fork", run_id=first["run_id"]))
    await hub.close()

    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _: harness)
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
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _: harness)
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
