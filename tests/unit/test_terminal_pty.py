"""End-to-end tests for real interactive PTY terminals and live-streaming Agent task terminals."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from nanotask.app import Harness, HarnessBuilder, HostConfig, HostRegistry, RunSupervisor
from nanotask.core import ReplayProvider
from nanotask.platform import LocalTarget
from nanotask.server import ControlPlaneHub, create_web_app
from nanotask.storage import SQLiteStore


async def _make_hub(tmp_path: Path) -> ControlPlaneHub:
    db_path = tmp_path / "nanotask.db"
    harness: Harness = (
        HarnessBuilder()
        .with_provider(ReplayProvider([]))
        .with_target(LocalTarget(tmp_path))
        .with_store(SQLiteStore(db_path))
        .build()
    )
    hosts = HostRegistry(
        [HostConfig(id="local", mode="local", workspace=str(tmp_path))]
    )
    return ControlPlaneHub(harness=harness, supervisor=RunSupervisor(), hosts=hosts)


async def test_interactive_pty_websocket_and_agent_bg_streaming(tmp_path: Path) -> None:
    hub = await _make_hub(tmp_path)
    app, _ = create_web_app(hub, ui_dist_dir=tmp_path / "no-dist")

    async with TestServer(app) as server, TestClient(server) as client:
        # 1. Spawn a real interactive PTY shell
        create_resp = await client.post(
            "/api/terminals",
            json={"host_id": "local", "cols": 100, "rows": 24},
        )
        assert create_resp.status == 200
        created = await create_resp.json()
        assert created["ok"] is True
        tid = created["terminal"]["terminal_id"]
        assert created["terminal"]["kind"] == "pty"
        assert created["terminal"]["read_only"] is False

        # Connect WebSocket, resize, send command, and verify live PTY output
        async with client.ws_connect(f"/ws/terminal/{tid}") as ws:
            await ws.send_json({"type": "resize", "cols": 160, "rows": 28})
            await ws.send_json({"type": "input", "data": "echo PTY_OK_99\r"})
            collected = ""
            for _ in range(60):
                try:
                    msg = await asyncio.wait_for(ws.receive_json(), timeout=0.5)
                except TimeoutError:
                    if "PTY_OK_99" in collected:
                        break
                    continue
                if msg.get("type") in {"output", "replay"}:
                    collected += str(msg.get("data", ""))
                    if "PTY_OK_99" in collected:
                        break
            assert "PTY_OK_99" in collected

        # Reconnect to the SAME PTY and verify replay strips ConPTY query sequences (\x1b[c, \x1b[6n, \x1b[?1004h)
        async with client.ws_connect(f"/ws/terminal/{tid}") as ws2:
            first = await asyncio.wait_for(ws2.receive_json(), timeout=2.0)
            assert first.get("type") == "replay"
            replayed = str(first.get("data", ""))
            assert "\x1b[c" not in replayed
            assert "\x1b[6n" not in replayed
            assert "\x1b[?1004h" not in replayed
            assert "\x1b[?9001h" not in replayed

        # 2. Start a real Agent background process & stream its live output via /ws/terminal/{proc_id}
        py = sys.executable
        job = await hub.processes.start(
            [py, "-c", "import time; print('BG_LINE_1', flush=True); time.sleep(0.1); print('BG_LINE_2', flush=True)"],
            cwd=tmp_path,
        )

        # Also record a foreground Agent shell task
        fg_id = hub.processes.record_foreground_start("pytest -q", cwd=".")
        hub.processes.record_foreground_finish(
            fg_id, exit_code=0, stdout="40 passed\n", stderr="", timed_out=False
        )

        # GET /api/terminals lists interactive PTY + background job + foreground agent task together
        list_resp = await client.get("/api/terminals")
        assert list_resp.status == 200
        items = (await list_resp.json())["terminals"]
        kinds = {item["terminal_id"]: item["kind"] for item in items}
        assert kinds[tid] == "pty"
        assert kinds[job.id] == "agent_bg"
        assert kinds[fg_id] == "agent_exec"

        # Stream live output from the background job over WebSocket
        async with client.ws_connect(f"/ws/terminal/{job.id}") as ws_bg:
            bg_out = ""
            saw_exit = False
            for _ in range(30):
                msg = await asyncio.wait_for(ws_bg.receive_json(), timeout=2.0)
                if msg.get("type") == "output":
                    bg_out += str(msg.get("data", ""))
                elif msg.get("type") == "exit":
                    saw_exit = True
                    assert msg.get("exit_code") == 0
                    break
            assert "BG_LINE_1" in bg_out
            assert "BG_LINE_2" in bg_out
            assert saw_exit

        # Stream output from the recorded foreground agent task over WebSocket
        async with client.ws_connect(f"/ws/terminal/{fg_id}") as ws_fg:
            fg_out = ""
            for _ in range(10):
                msg = await asyncio.wait_for(ws_fg.receive_json(), timeout=2.0)
                if msg.get("type") == "output":
                    fg_out += str(msg.get("data", ""))
                elif msg.get("type") == "exit":
                    break
            assert "40 passed" in fg_out

        # Verify smart command + filesystem path completion endpoint
        (tmp_path / "sample_notes.txt").write_text("hi", encoding="utf-8")
        comp_cmd = await client.post(f"/api/terminals/{tid}/complete", json={"line": "pyt"})
        assert comp_cmd.status == 200
        cmd_sugs = (await comp_cmd.json())["suggestions"]
        assert any(s["label"].startswith("pytest") for s in cmd_sugs)

        comp_path = await client.post(f"/api/terminals/{tid}/complete", json={"line": "cat samp"})
        assert comp_path.status == 200
        path_sugs = (await comp_path.json())["suggestions"]
        assert any(s["label"] == "sample_notes.txt" and s["insert_text"] == "le_notes.txt" for s in path_sugs)

        # Dismiss finished foreground task & clear remaining finished tasks cleanly
        del_fg = await client.delete(f"/api/terminals/{fg_id}")
        assert del_fg.status == 200
        clr_resp = await client.post("/api/terminals/clear-finished")
        assert clr_resp.status == 200
        assert (await clr_resp.json())["ok"] is True

        # Kill & remove the interactive PTY cleanly
        del_resp = await client.delete(f"/api/terminals/{tid}")
        assert del_resp.status == 200
        assert (await del_resp.json())["ok"] is True
