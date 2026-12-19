"""Tests for sandboxed workspace tree, file read/write, live Git diff audit, and revert endpoints."""

from __future__ import annotations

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
)
from nanotask.server import ControlPlaneHub, create_web_app


async def test_workspace_tree_file_edit_changes_and_revert(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.dev"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    hosts = HostRegistry(
        [HostConfig(id="local", mode="local", workspace=str(repo))],
        discover_ssh_config=False,
    )
    harness = (
        HarnessBuilder(target=LocalTarget(repo))
        .with_provider(ReplayProvider([ProviderResponse(text="ok")]))
        .build()
    )
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    app, _ = create_web_app(hub)

    async with TestClient(TestServer(app)) as client:
        # 1. Tree lists src/ cleanly
        r_tree = await client.get("/api/workspace/tree?host_id=local&path=.")
        assert r_tree.status == 200
        tree = await r_tree.json()
        assert [e["name"] for e in tree["entries"]] == ["src"]

        # 2. Read file returns language + content
        r_read = await client.get("/api/workspace/file?host_id=local&path=src/main.py")
        assert r_read.status == 200
        f = await r_read.json()
        assert f["language"] == "python"
        assert "y = 2" in f["content"]

        # 3. Sandbox blocks reading outside workspace & writing .git
        r_esc = await client.get("/api/workspace/file?host_id=local&path=../../secret.txt")
        assert r_esc.status == 403
        r_git = await client.post(
            "/api/workspace/file",
            json={"host_id": "local", "path": ".git/config", "content": "hacked"},
        )
        assert r_git.status == 403

        # 4. Inline quick-edit saves file & shows up in live /api/workspace/changes
        r_save = await client.post(
            "/api/workspace/file",
            json={"host_id": "local", "path": "src/main.py", "content": "x = 1\ny = 99\nz = 3\n"},
        )
        assert r_save.status == 200

        # Also create an untracked file
        r_new = await client.post(
            "/api/workspace/file",
            json={"host_id": "local", "path": "notes.md", "content": "# hello\n"},
        )
        assert r_new.status == 200

        r_chg = await client.get("/api/workspace/changes?host_id=local")
        assert r_chg.status == 200
        chg = await r_chg.json()
        assert chg["is_git_repo"] is True
        by_path = {item["path"]: item for item in chg["files"]}
        assert "src/main.py" in by_path and by_path["src/main.py"]["added"] == 2 and by_path["src/main.py"]["removed"] == 1
        assert "notes.md" in by_path and by_path["notes.md"]["status"] == "?"

        # 5. Revert tracked file & delete untracked file
        r_rev = await client.post(
            "/api/workspace/revert",
            json={"host_id": "local", "path": "src/main.py", "status": "M"},
        )
        assert r_rev.status == 200
        assert (repo / "src" / "main.py").read_text(encoding="utf-8") == "x = 1\ny = 2\n"

        r_rev_u = await client.post(
            "/api/workspace/revert",
            json={"host_id": "local", "path": "notes.md", "status": "?"},
        )
        assert r_rev_u.status == 200
        assert not (repo / "notes.md").exists()


async def test_workspace_search_upload_and_attachment_auto_injection(tmp_path: Path) -> None:
    import asyncio
    import base64

    from nanotask.core import ImagePart

    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "algo.py").write_text("line1\nSECRET_CONST = 42\nline3\n", encoding="utf-8")

    provider = ReplayProvider([ProviderResponse(text="Got your file and image!")])
    harness = HarnessBuilder(target=LocalTarget(ws)).with_provider(provider).build()
    hosts = HostRegistry([HostConfig(id="local", mode="local", workspace=str(ws))], discover_ssh_config=False)
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    app, _ = create_web_app(hub)

    async with TestClient(TestServer(app)) as client:
        # 1. Fuzzy file search
        sr = await client.get("/api/workspace/search?host_id=local&q=algo")
        assert sr.status == 200
        assert (await sr.json())["paths"] == ["src/algo.py"]

        # 2. Upload PNG screenshot
        png_bytes = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
        )
        ur = await client.post(
            "/api/workspace/upload",
            json={
                "filename": "shot.png",
                "mime_type": "image/png",
                "data_b64": base64.b64encode(png_bytes).decode("ascii"),
            },
        )
        assert ur.status == 200
        uploaded = await ur.json()
        assert uploaded["is_image"] is True
        img_get = await client.get(uploaded["url"])
        assert img_get.status == 200

        # 3. Start run with file range + image + pasted attachments
        async with client.ws_connect("/ws") as ws_conn:
            await ws_conn.receive_json()
            await ws_conn.send_json({
                "type": "cmd.run.start",
                "payload": {
                    "prompt": "Explain these",
                    "attachments": [
                        {"kind": "range", "path": "src/algo.py", "start_line": 2, "end_line": 2},
                        {"kind": "image", "upload_id": uploaded["upload_id"], "label": "shot.png", "mime_type": "image/png", "url": uploaded["url"]},
                        {"kind": "pasted", "label": "trace.log", "content": "stack line 1\nstack line 2"},
                    ],
                },
            })
            run_id = ""
            for _ in range(30):
                msg = await asyncio.wait_for(ws_conn.receive_json(), timeout=3.0)
                if msg["type"] == "state.patch" and msg["payload"]["event"]["kind"] == "run.finished":
                    run_id = str(msg["payload"]["run_id"])
                    break
            assert run_id

        # Verify LLM actually received auto-injected snippet + ImagePart + pasted block
        sent_msg = provider.calls[0].messages[0]
        assert "SECRET_CONST = 42" in sent_msg.plain_text()
        assert "stack line 1" in sent_msg.plain_text()
        assert any(isinstance(p, ImagePart) for p in sent_msg.parts)

        # Verify UI timeline received compact clean chips!
        user_entry = hub.projection.snapshot.runs[run_id].timeline[0]
        assert user_entry.text == "Explain these"
        assert [a.kind for a in user_entry.attachments] == ["range", "image", "pasted"]

        # 4. Reading a cleaned-up self-dev worktree path falls back seamlessly to the merged main workspace file
        wt_resp = await client.get(
            "/api/workspace/file?path=.nanotask/worktrees/rich-tool-cards-be41a5/src/algo.py"
        )
        assert wt_resp.status == 200
        wt_data = await wt_resp.json()
        assert wt_data["path"] == "src/algo.py"
        assert "SECRET_CONST = 42" in wt_data["content"]
