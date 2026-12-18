"""Integration tests for Phase 4 & 5: SDK HarnessBuilder/Profile/Supervisor, Server WS/Debug Bridge, and CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from typer.testing import CliRunner

from examples.mobile_automation_mock import run_demo
from nanotask import (
    HarnessBuilder,
    HostConfig,
    HostRegistry,
    ProviderResponse,
    ReplayProvider,
    RunStatus,
    RunSupervisor,
    ToolCall,
    tool,
)
from nanotask.app import WorkspaceBusyError
from nanotask.cli import app as cli_app
from nanotask.packs import PolicyPack
from nanotask.server import ControlPlaneHub, create_web_app
from nanotask.storage import SQLiteStore


async def test_external_mobile_automation_sdk_example(tmp_path: Path) -> None:
    summary = await run_demo(tmp_path)
    assert summary.startswith("completed:Now reached home_done!:artifacts=")


async def test_supervisor_workspace_guard_and_handle_fork_and_reject() -> None:
    @tool(name="pay")
    async def pay(amount: int) -> str:
        return f"paid {amount}"

    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("p1", "pay", {"amount": 99}),)),
        ProviderResponse(text="understood, cancelled payment"),
    ])
    harness = (
        HarnessBuilder()
        .with_provider(provider)
        .with_tool(pay)
        .with_pack(PolicyPack(ask_tools={"pay"}))
        .build()
    )
    sup = RunSupervisor()
    h1 = sup.start(harness, "buy item", workspace_id="ws_a", read_only=False)
    paused = await h1.wait()
    assert paused.status == RunStatus.WAITING_APPROVAL

    # Fork from turn 1
    forked = h1.fork_state(at_turn=1)
    assert forked.parent_run_id == h1.run_id

    # Reject pending payment and resume cleanly
    h1.reject_and_resume("too expensive")
    done = await h1.wait()
    assert done.status == RunStatus.COMPLETED
    assert done.final_text == "understood, cancelled payment"

    # WorkspaceGuard single-writer enforcement
    sup.guard.acquire("ws_lock", "run_w1", read_only=False)
    sup.guard.acquire("ws_lock", "run_r1", read_only=True)
    try:
        sup.guard.acquire("ws_lock", "run_w2", read_only=False)
        raise AssertionError("expected WorkspaceBusyError")
    except WorkspaceBusyError:
        pass
    sup.guard.release("ws_lock", "run_w1")
    await sup.close()

    # HostRegistry registration
    hosts = HostRegistry(
        [HostConfig(id="ssh://dev", mode="ssh_agentless", host="dev", workspace="/srv/app")],
        discover_ssh_config=False,
    )
    target = hosts.create_execution_target("ssh://dev")
    assert target.name == "ssh://dev"


async def test_server_ws_projection_auth_and_ai_debug_bridge(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "srv.sqlite3")
    provider = ReplayProvider([ProviderResponse(text="hello from server")], stream_chunk_size=5)
    harness = HarnessBuilder().with_provider(provider).with_store(store).build()
    hub = ControlPlaneHub(harness=harness)
    web_app, token = create_web_app(hub, token="test-session-token-123456")

    async with TestClient(TestServer(web_app)) as client:
        # 1. Unauthorized rejected fail-closed
        unauth = await client.get("/api/debug/ui-state")
        assert unauth.status == 401

        # 2. Health endpoint open
        health = await client.get("/api/health")
        assert health.status == 200

        # 3. Single WebSocket receives initial snapshot, starts run, receives patches, and handles debug bridge
        async with client.ws_connect(f"/ws?token={token}") as ws:
            snap_msg = await ws.receive_json()
            assert snap_msg["type"] == "state.snapshot"

            await ws.send_json({"type": "cmd.run.start", "payload": {"prompt": "say hi"}})

            run_id = ""
            saw_finished = False
            for _ in range(30):
                msg = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
                if msg["type"] == "state.snapshot" and msg["payload"].get("active_run_id"):
                    run_id = str(msg["payload"]["active_run_id"])
                elif msg["type"] == "state.patch":
                    run_id = str(msg["payload"]["run_id"])
                    if msg["payload"]["event"]["kind"] == "run.finished":
                        saw_finished = True
                        break
            assert saw_finished and run_id

            # 4. Send client telemetry with a leaked secret -> verify DebugBridge scrubs it!
            await ws.send_json({
                "type": "debug.telemetry",
                "payload": {
                    "active_panel": "timeline",
                    "active_run_id": run_id,
                    "client_seq": hub.projection.snapshot.seq,
                    "console_errors": ["Authorization: Bearer topsecret_token_xyz"],
                    "store_summary": {"run_count": 1},
                },
            })
            await asyncio.sleep(0.05)

            dbg_resp = await client.get(
                "/api/debug/ui-state?diff=1",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert dbg_resp.status == 200
            dbg_data = await dbg_resp.json()
            assert dbg_data["diff"]["in_sync"] is True
            assert "topsecret_token_xyz" not in json.dumps(dbg_data)

            # 5. Semantic UI action round-trip via Debug Bridge
            action_task = asyncio.create_task(
                client.post(
                    "/api/debug/ui-action",
                    json={"type": "select_panel", "panel": "artifacts"},
                    headers={"Authorization": f"Bearer {token}"},
                )
            )
            ws_action = await asyncio.wait_for(ws.receive_json(), timeout=2.0)
            assert ws_action["type"] == "debug.action"
            req_id = ws_action["payload"]["request_id"]
            await ws.send_json({
                "type": "debug.action_ack",
                "request_id": req_id,
                "payload": {"active_panel": "artifacts"},
            })
            action_resp = await action_task
            assert action_resp.status == 200
            assert (await action_resp.json())["ack"]["active_panel"] == "artifacts"

            # 6. Fixture export endpoint returns valid JSONL
            fix_resp = await client.get(
                f"/api/fixtures/{run_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert fix_resp.status == 200
            lines = [json.loads(line) for line in (await fix_resp.text()).splitlines() if line.strip()]
            assert lines[0]["kind"] == "run.started"

            # 7. Artifact serving endpoint serves registered image and rejects unregistered IDs
            img = tmp_path / "shot.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nimg")
            from nanotask.server import ArtifactView

            hub.projection.snapshot.runs[run_id].artifacts.append(
                ArtifactView(id="art_img", kind="image", title="shot", path=str(img))
            )
            art_ok = await client.get(
                f"/api/artifacts/{run_id}/art_img",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert art_ok.status == 200
            assert await art_ok.read() == b"\x89PNG\r\n\x1a\nimg"
            art_404 = await client.get(
                f"/api/artifacts/{run_id}/not_registered",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert art_404.status == 404

            # 8. cmd.context.pin updates authoritative projection immediately
            await ws.send_json({
                "type": "cmd.context.pin",
                "payload": {"run_id": run_id, "fact": "pinned_invariant_42"},
            })
            pin_snap = await asyncio.wait_for(ws.receive_json(), timeout=2.0)
            assert pin_snap["type"] == "state.snapshot"
            assert "pinned_invariant_42" in pin_snap["payload"]["runs"][run_id]["context"]["pinned_facts"]

    # Open default mode (no token required) works directly
    open_app, empty_token = create_web_app(ControlPlaneHub(harness=harness))
    assert empty_token == ""
    async with TestClient(TestServer(open_app)) as open_client:
        ok_open = await open_client.get("/api/debug/ui-state")
        assert ok_open.status == 200

    store.close()


def test_cli_doctor_codegen_inspect_replay_and_db(tmp_path: Path) -> None:
    runner = CliRunner()

    # doctor
    doc_res = runner.invoke(cli_app, ["doctor", "--json"])
    assert doc_res.exit_code == 0
    assert "discovered_hosts" in json.loads(doc_res.output)

    # codegen + --check
    ts_out = tmp_path / "protocol.ts"
    cg_res = runner.invoke(cli_app, ["codegen", "--out", str(ts_out)])
    assert cg_res.exit_code == 0 and ts_out.exists()
    chk_res = runner.invoke(cli_app, ["codegen", "--out", str(ts_out), "--check"])
    assert chk_res.exit_code == 0

    # replay from fixture jsonl
    fixture = tmp_path / "events.jsonl"
    fixture.write_text(
        json.dumps({"run_id": "r1", "seq": 1, "kind": "run.started", "payload": {"turn": 0}, "timestamp": ""}) + "\n"
        + json.dumps({"run_id": "r1", "seq": 2, "kind": "model.delta", "payload": {"text": "hi"}, "timestamp": ""}) + "\n"
        + json.dumps({"run_id": "r1", "seq": 3, "kind": "run.finished", "payload": {"status": "completed", "outcome": "success"}, "timestamp": ""}) + "\n",
        encoding="utf-8",
    )
    rep_res = runner.invoke(cli_app, ["replay", str(fixture)])
    assert rep_res.exit_code == 0
    assert json.loads(rep_res.output)["runs"]["r1"]["status"] == "completed"
