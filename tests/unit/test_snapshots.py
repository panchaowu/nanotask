"""Unit & HTTP integration tests for Git Shadow Index AND Non-Git CAS time-machine snapshots."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from nanotask import (
    HarnessBuilder,
    HostConfig,
    HostRegistry,
    LocalTarget,
    ProviderResponse,
    ReplayProvider,
    ToolCall,
)
from nanotask.packs import FsPack
from nanotask.platform import WorkspaceSnapshotManager
from nanotask.server import ControlPlaneHub, create_web_app


async def test_git_shadow_index_preserves_uncommitted_work_and_supports_undo(tmp_path: Path) -> None:
    repo = tmp_path / "git_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.dev"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    (repo / "app.py").write_text("v = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)

    # User has their OWN uncommitted edits & untracked file before AI runs!
    (repo / "app.py").write_text("v = 1\n# user uncommitted edit\n", encoding="utf-8")
    (repo / "my_notes.txt").write_text("keep me!\n", encoding="utf-8")

    mgr = WorkspaceSnapshotManager(tmp_path / "snaps")
    target = LocalTarget(repo)
    snap = await mgr.create_snapshot(target, label="before AI task")
    assert snap.backend == "git"

    # AI messes up app.py, deletes user's untracked file, and creates junk file
    (repo / "app.py").write_text("BROKEN_BY_AI\n", encoding="utf-8")
    (repo / "my_notes.txt").unlink()
    (repo / "ai_junk.py").write_text("junk = True\n", encoding="utf-8")

    preview = await mgr.preview_restore(target, snap.snapshot_id)
    by_path = {f.path: f.action for f in preview.files}
    assert by_path == {"app.py": "modify", "my_notes.txt": "restore", "ai_junk.py": "delete"}

    outcome = await mgr.restore_snapshot(target, snap.snapshot_id)
    assert outcome.backend == "git"
    assert outcome.modified_count == 1
    assert outcome.restored_count == 1
    assert outcome.deleted_count == 1
    # User's uncommitted edit AND untracked file are 100% preserved, AI junk is gone!
    assert (repo / "app.py").read_text(encoding="utf-8") == "v = 1\n# user uncommitted edit\n"
    assert (repo / "my_notes.txt").read_text(encoding="utf-8") == "keep me!\n"
    assert not (repo / "ai_junk.py").exists()

    # Verify git log & git stash list stayed 100% clean!
    log_out = subprocess.run(["git", "log", "--oneline"], cwd=repo, capture_output=True, text=True, check=True)
    assert len(log_out.stdout.strip().splitlines()) == 1
    stash_out = subprocess.run(["git", "stash", "list"], cwd=repo, capture_output=True, text=True, check=True)
    assert stash_out.stdout.strip() == ""

    # Undo Restore brings back the pre-restore state cleanly!
    await mgr.restore_snapshot(target, outcome.undo_snapshot_id)
    assert (repo / "app.py").read_text(encoding="utf-8") == "BROKEN_BY_AI\n"
    assert (repo / "ai_junk.py").exists()


async def test_non_git_cas_snapshot_full_preview_restore_and_undo(tmp_path: Path) -> None:
    folder = tmp_path / "plain_folder"
    (folder / "sub").mkdir(parents=True)
    (folder / "main.py").write_text("line1\nline2\n", encoding="utf-8")
    (folder / "sub" / "data.txt").write_text("original data\n", encoding="utf-8")

    mgr = WorkspaceSnapshotManager(tmp_path / "snaps")
    target = LocalTarget(folder)
    snap = await mgr.create_snapshot(target, label="non-git baseline")
    assert snap.backend == "cas"

    # AI modifies, deletes, and creates files in a non-git folder
    (folder / "main.py").write_text("line1\nCHANGED\nEXTRA\n", encoding="utf-8")
    (folder / "sub" / "data.txt").unlink()
    (folder / "ai_new.py").write_text("new_file = 1\n", encoding="utf-8")

    preview = await mgr.preview_restore(target, snap.snapshot_id)
    by_path = {f.path: f for f in preview.files}
    assert by_path["main.py"].action == "modify"
    assert by_path["sub/data.txt"].action == "restore"
    assert by_path["ai_new.py"].action == "delete"

    outcome = await mgr.restore_snapshot(target, snap.snapshot_id)
    assert outcome.backend == "cas"
    assert (folder / "main.py").read_text(encoding="utf-8") == "line1\nline2\n"
    assert (folder / "sub" / "data.txt").read_text(encoding="utf-8") == "original data\n"
    assert not (folder / "ai_new.py").exists()

    # Undo Restore reverses the restore cleanly!
    await mgr.restore_snapshot(target, outcome.undo_snapshot_id)
    assert (folder / "main.py").read_text(encoding="utf-8") == "line1\nCHANGED\nEXTRA\n"
    assert (folder / "ai_new.py").exists()


async def test_http_control_plane_auto_snapshot_restore_and_undo(tmp_path: Path) -> None:
    folder = tmp_path / "non_git_ws"
    folder.mkdir()
    (folder / "hello.py").write_text("greeting = 'hi'\n", encoding="utf-8")

    target = LocalTarget(folder)
    provider = ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("w1", "write", {"path": "hello.py", "content": "greeting = 'WRONG'\n"}),)),
        ProviderResponse(text="Updated greeting"),
    ])
    harness = HarnessBuilder(target=target).with_provider(provider).with_pack(FsPack(target)).build()
    hosts = HostRegistry([HostConfig(id="local", mode="local", workspace=str(folder))], discover_ssh_config=False)
    hub = ControlPlaneHub(
        harness=harness,
        hosts=hosts,
        snapshots=WorkspaceSnapshotManager(tmp_path / "snaps"),
    )
    app, _ = create_web_app(hub)

    async with TestClient(TestServer(app)) as client:
        async with client.ws_connect("/ws") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "cmd.run.start", "payload": {"prompt": "Change greeting nicely"}})
            run_id = ""
            snap_id = ""
            for _ in range(30):
                msg = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
                if msg["type"] == "state.snapshot" and msg["payload"].get("active_run_id"):
                    run_id = str(msg["payload"]["active_run_id"])
                    snap_id = str(msg["payload"]["runs"][run_id]["checkpoint_snapshot_id"])
                elif msg["type"] == "state.patch" and msg["payload"]["event"]["kind"] == "run.finished":
                    break
            assert run_id and snap_id
            assert (folder / "hello.py").read_text(encoding="utf-8") == "greeting = 'WRONG'\n"

            # Preview restore
            prev_r = await client.get(f"/api/workspace/snapshots/preview?snapshot_id={snap_id}&host_id=local")
            assert prev_r.status == 200
            prev = await prev_r.json()
            assert prev["backend"] == "cas"
            assert prev["files"][0]["path"] == "hello.py"

            # Restore files + chat & get prompt_to_refill
            rst_r = await client.post(
                "/api/workspace/snapshots/restore",
                json={"snapshot_id": snap_id, "run_id": run_id, "host_id": "local", "mode": "files_and_chat"},
            )
            assert rst_r.status == 200
            rst = await rst_r.json()
            assert rst["prompt_to_refill"] == "Change greeting nicely"
            assert (folder / "hello.py").read_text(encoding="utf-8") == "greeting = 'hi'\n"
            assert run_id not in hub.projection.snapshot.runs

            # Undo Restore via endpoint
            undo_r = await client.post(
                "/api/workspace/snapshots/undo",
                json={"snapshot_id": rst["undo_snapshot_id"], "host_id": "local"},
            )
            assert undo_r.status == 200
            assert (folder / "hello.py").read_text(encoding="utf-8") == "greeting = 'WRONG'\n"
