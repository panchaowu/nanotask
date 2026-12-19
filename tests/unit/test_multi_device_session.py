"""End-to-end tests for session-agnostic multi-device orchestration (RemoteHostsPack + ControlPlaneHub)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from nanotask.app import HostConfig, HostRegistry, RunSupervisor, coding_harness
from nanotask.core import (
    CancellationToken,
    ExecutionTarget,
    ProviderResponse,
    ReplayProvider,
    RunState,
    ToolCall,
    ToolContext,
)
from nanotask.platform import LocalTarget
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore


class _FakeMultiDeviceDirectory:
    """Deterministic local-backed multi-device directory simulating local + mac + ios + android."""

    def __init__(self, roots: dict[str, Path]) -> None:
        self._roots = roots
        self.connected: dict[str, bool] = {"local": True}
        self.exec_log: list[tuple[str, str]] = []

    def list_hosts_info(self) -> list[dict[str, Any]]:
        return [
            {
                "id": hid,
                "host": hid.removeprefix("ssh://"),
                "workspace": str(root),
                "connected": self.connected.get(hid, False),
                "os_info": "Darwin arm64" if "mac" in hid else ("iOS arm64" if "ios" in hid else "Linux"),
            }
            for hid, root in self._roots.items()
        ]

    def resolve_host_id(self, ref: str) -> str:
        if ref in self._roots:
            return ref
        if f"ssh://{ref}" in self._roots:
            return f"ssh://{ref}"
        raise KeyError(f"unknown device: {ref}")

    def get_target(self, host_id: str) -> ExecutionTarget:
        return LocalTarget(self._roots[host_id], name=host_id)

    async def probe_host(self, host_id: str) -> dict[str, Any]:
        self.connected[host_id] = True
        return {"ok": True, "host_id": host_id, "workspace": str(self._roots[host_id])}

    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None:
        self.exec_log.append((host_id, command))
        return f"task_{len(self.exec_log)}"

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


async def test_single_session_cross_device_mac_to_ios_workflow(tmp_path: Path) -> None:
    local_dir = tmp_path / "local"
    mac_dir = tmp_path / "mac"
    ios_dir = tmp_path / "ios"
    for d in (local_dir, mac_dir, ios_dir):
        d.mkdir()

    directory = _FakeMultiDeviceDirectory({
        "local": local_dir,
        "ssh://mac": mac_dir,
        "ssh://ios": ios_dir,
    })

    provider = ReplayProvider([
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(id="c1", name="host_connect", arguments={"host": "mac"}),
                ToolCall(id="c2", name="host_connect", arguments={"host": "ios"}),
            ],
        ),
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(
                    id="c3",
                    name="write",
                    arguments={"host": "mac", "path": "hook.js", "content": "console.log('from-mac');\n"},
                ),
            ],
        ),
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(
                    id="c4",
                    name="host_transfer",
                    arguments={
                        "src_host": "mac",
                        "src_path": "hook.js",
                        "dst_host": "ios",
                        "dst_path": "deployed/hook.js",
                    },
                ),
            ],
        ),
        ProviderResponse(
            text="",
            tool_calls=[
                ToolCall(id="c5", name="read", arguments={"host": "ios", "path": "deployed/hook.js"}),
            ],
        ),
        ProviderResponse(text="Connected mac & ios, edited hook.js on mac, transferred to ios and verified."),
    ])

    harness = coding_harness(
        local_dir,
        provider=provider,
        host_directory=directory,
    )
    assert "[Multi-Device Collaboration]" in harness.system_prompt
    assert "ssh://mac" in harness.system_prompt
    assert "ssh://ios" in harness.system_prompt

    res = await harness.run("Connect mac and ios, write hook.js on mac, push it to ios and verify.")
    assert res.status.value == "completed"
    assert directory.connected["ssh://mac"] is True
    assert directory.connected["ssh://ios"] is True
    assert (mac_dir / "hook.js").read_text(encoding="utf-8") == "console.log('from-mac');\n"
    assert (ios_dir / "deployed" / "hook.js").read_text(encoding="utf-8") == "console.log('from-mac');\n"

    # Read-Only mode keeps read/inspect/connect tools and strips write/exec/transfer tools
    ro_harness = coding_harness(
        local_dir,
        provider=ReplayProvider([]),
        read_only=True,
        host_directory=directory,
    )
    ro_tools = set(ro_harness.engine.tools.names())
    assert {"host_list", "host_connect", "list_dir", "read"} <= ro_tools
    assert "process" not in ro_tools
    assert "write" not in ro_tools
    assert "host_transfer" not in ro_tools


async def test_hub_wires_multi_device_tools_and_fuzzy_resolution(tmp_path: Path) -> None:
    db = tmp_path / "nanotask.db"
    hosts = HostRegistry(
        [
            HostConfig(id="local", mode="local", workspace=str(tmp_path)),
            HostConfig(id="ssh://mac", mode="ssh_agentless", host="192.0.2.10", workspace="/Users/devuser"),
            HostConfig(id="ssh://ios", mode="ssh_agentless", host="root@192.0.2.11", workspace="/var/mobile"),
            HostConfig(id="ssh://android", mode="ssh_agentless", host="root@192.0.2.12", workspace="/data/ssh/root"),
        ],
        discover_ssh_config=False,
    )
    assert hosts.resolve_host_id("mac") == "ssh://mac"
    assert hosts.resolve_host_id("IOS") == "ssh://ios"
    assert hosts.resolve_host_id("192.0.2.12") == "ssh://android"
    assert hosts.resolve_host_id("localhost") == "local"

    base = coding_harness(tmp_path, provider=ReplayProvider([]), store=SQLiteStore(db))
    hub = ControlPlaneHub(harness=base, supervisor=RunSupervisor(), hosts=hosts)
    built = hub._harness_for_host("local", read_only=False)
    tools = set(built.engine.tools.names())
    assert {
        "host_list",
        "host_connect",
        "list_dir",
        "read",
        "write",
        "exec",
        "edit",
        "glob",
        "grep",
        "host_transfer",
    } <= tools

    # Test binary file transfer SHA-256 verification via host_transfer on local -> local
    src_bin = tmp_path / "sample.bin"
    payload = bytes(range(256))
    src_bin.write_bytes(payload)
    transfer_tool = built.engine.tools.get("host_transfer")
    assert transfer_tool is not None
    res_t = await transfer_tool.execute(
        {
            "src_host": "local",
            "src_path": "sample.bin",
            "dst_host": "local",
            "dst_path": "copy.bin",
        },
        ToolContext(
            run_id="r_test",
            call_id="c_test",
            turn=1,
            cancel=CancellationToken(),
            state=RunState(run_id="r_test", thread_id="t_test"),
        ),
    )
    parsed = json.loads(res_t.plain_text())
    assert parsed["ok"] is True
    assert parsed["bytes"] == 256
    assert parsed["sha256"] == hashlib.sha256(payload).hexdigest()
    assert (tmp_path / "copy.bin").read_bytes() == payload
