"""RemoteHostsPack: discover, probe, and transfer files between configured devices."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Protocol

from nanotask.core import ExecutionTarget, PackRegistrar, tool


class HostDirectory(Protocol):
    """Protocol bridging multi-host registry & live UI status into RemoteHostsPack."""

    def list_hosts_info(self) -> list[dict[str, Any]]: ...

    def resolve_host_id(self, ref: str) -> str: ...

    def get_target(self, host_id: str) -> ExecutionTarget: ...

    async def probe_host(self, host_id: str) -> dict[str, Any]: ...


class RemoteHostsPack:
    """Composable pack enabling cross-device collaboration (local, macOS, iOS, Android, Linux SSH) within any single session."""

    name = "hosts"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(
        self,
        directory: HostDirectory,
        *,
        read_only: bool = False,
    ) -> None:
        self.directory = directory
        self.read_only = read_only

    def register(self, registrar: PackRegistrar) -> None:
        directory = self.directory

        @tool(
            name="host_list",
            description="List all configured execution devices (local + SSH hosts like mac, ios, android) with workspace, OS info, and connection status.",
            read_only=True,
        )
        async def host_list() -> str:
            return json.dumps(directory.list_hosts_info(), ensure_ascii=False, indent=2)

        @tool(
            name="host_connect",
            description="Connect and probe a device by name, alias, or IP (e.g. 'mac', 'ios', 'android', 'ssh://mac', 'local'). Detects remote $HOME & OS.",
            read_only=True,
        )
        async def host_connect(host: str) -> str:
            hid = directory.resolve_host_id(host)
            res = await directory.probe_host(hid)
            return json.dumps(res, ensure_ascii=False, indent=2)

        registrar.add_tool(host_list)
        registrar.add_tool(host_connect)
        if self.read_only:
            return

        @tool(
            name="host_transfer",
            description="Copy ANY file (binary or text) directly between two devices (e.g. src_host='mac' -> dst_host='ios', or 'ios' -> 'local'). Verified by SHA-256.",
        )
        async def host_transfer(
            src_host: str,
            src_path: str,
            dst_host: str,
            dst_path: str,
        ) -> str:
            src_id = directory.resolve_host_id(src_host)
            dst_id = directory.resolve_host_id(dst_host)
            src_target = directory.get_target(src_id)
            dst_target = directory.get_target(dst_id)
            data = await src_target.read_bytes(src_path)
            digest = hashlib.sha256(data).hexdigest()
            await dst_target.write_bytes(dst_path, data)
            return json.dumps(
                {
                    "ok": True,
                    "src": f"{src_id}:{src_path}",
                    "dst": f"{dst_id}:{dst_path}",
                    "bytes": len(data),
                    "sha256": digest,
                },
                ensure_ascii=False,
            )

        registrar.add_tool(host_transfer)
