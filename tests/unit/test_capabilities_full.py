"""Integration tests for full product wiring: Skills, MCP import/config, Policy, Read-Only mode, Terminal/Processes, and Thread rename."""

from __future__ import annotations

import asyncio
import json
import sys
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
from nanotask.storage import SQLiteStore


async def test_skills_preload_mcp_import_policy_readonly_rename_and_terminal(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    skills_dir = tmp_path / "my_skills" / "demo_re"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text(
        "---\nname: demo_re\ndescription: Reverse engineering discipline\ntags: [re, trace]\n---\nAlways verify bit-exact output.\n",
        encoding="utf-8",
    )

    store = SQLiteStore(tmp_path / "full.sqlite3")
    provider = ReplayProvider([
        ProviderResponse(text="Skill and custom instructions received!"),
        ProviderResponse(text="Read-only inspection complete!"),
    ])
    harness = HarnessBuilder(target=LocalTarget(ws)).with_provider(provider).with_store(store).build()
    hosts = HostRegistry([HostConfig(id="local", mode="local", workspace=str(ws))], discover_ssh_config=False)
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    app, _ = create_web_app(hub)

    try:
        async with TestClient(TestServer(app)) as client:
            # 1. Add skill path & enable preload -> verify scanned and injected into Block 0!
            res_add = await hub.handle_command({"type": "cmd.skills.add_path", "payload": {"path": str(tmp_path / "my_skills")}})
            assert res_add["ok"] is True and res_add["skill_count"] == 1
            await hub.handle_command({"type": "cmd.skills.toggle", "payload": {"name": "demo_re", "enabled": True, "preload": True}})

            # 2. Import MCP JSON config (disabled server so it doesn't try spawning external binary in unit test)
            mcp_json = json.dumps({
                "mcpServers": {
                    "trace": {"command": "python", "args": ["-m", "trace_mcp"], "enabled": False}
                }
            })
            res_mcp = await hub.handle_command({"type": "cmd.mcp.import_json", "payload": {"json": mcp_json}})
            assert res_mcp["imported"] == ["trace"]
            assert hub.projection.snapshot.settings.mcp_servers[0].name == "trace"

            # 3. Update policy & global custom instructions
            await hub.handle_command({
                "type": "cmd.policy.update",
                "payload": {"default_exec_policy": "ask", "max_turns": 15, "media_retention_turns": 5},
            })
            await hub.handle_command({
                "type": "cmd.settings.update",
                "payload": {"custom_system_prompt": "Reply in concise Chinese."},
            })
            # Re-bind ReplayProvider after settings update swapped OpenAIProvider
            hub.harness.engine.provider = provider
            hub._host_harnesses.clear()

            # 4. Run task & verify Block 0 contains preloaded skill + custom instructions + search_skills/load_skill/discover_dynamic_tools!
            res_start = await hub.handle_command({"type": "cmd.run.start", "payload": {"prompt": "Check setup"}})
            tid = str(res_start["thread_id"])
            rid = str(res_start["run_id"])
            handle = hub.supervisor.get(rid)
            assert handle is not None
            await handle.wait()

            call0 = provider.calls[0]
            assert "Always verify bit-exact output." in call0.system_prompt
            assert "Reply in concise Chinese." in call0.system_prompt
            assert "search_skills" in call0.tool_names
            assert "discover_dynamic_tools" in call0.tool_names

            # 5. Read-Only mode strips write & exec tools!
            res_ro = await hub.handle_command({
                "type": "cmd.run.start",
                "payload": {"prompt": "Inspect only", "thread_id": tid, "read_only": True},
            })
            ro_handle = hub.supervisor.get(str(res_ro["run_id"]))
            assert ro_handle is not None
            await ro_handle.wait()
            call1 = provider.calls[1]
            assert "read" in call1.tool_names
            assert "write" not in call1.tool_names
            assert "exec" not in call1.tool_names

            # 6. Thread rename
            await hub.handle_command({"type": "cmd.thread.rename", "payload": {"thread_id": tid, "title": "RE Investigation"}})
            assert hub.projection.snapshot.threads[tid].title == "RE Investigation"

            # 7. Ad-hoc terminal exec + background process list endpoint
            ex = await client.post(
                "/api/workspace/exec",
                json={"host_id": "local", "command": f'"{sys.executable}" -c "print(12345)"'},
            )
            assert ex.status == 200
            ex_data = await ex.json()
            assert ex_data["ok"] is True and "12345" in ex_data["stdout"]

            pr = await client.get("/api/workspace/processes")
            assert pr.status == 200
            assert "processes" in await pr.json()

            await asyncio.sleep(0.01)
    finally:
        store.close()
