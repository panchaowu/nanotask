"""HostRegistry: manages local, SSH Remote Daemon (Mode A), and Agentless SSH (Mode B) hosts."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from nanotask.app.config import HostConfig
from nanotask.core import ExecutionTarget
from nanotask.platform import LocalTarget, RemoteDaemonTunnel, SSHTarget, parse_ssh_config


@dataclass(frozen=True, slots=True)
class HostStatus:
    id: str
    mode: Literal["local", "ssh_daemon", "ssh_agentless"]
    host: str
    workspace: str
    connected: bool
    ws_url: str = ""


class HostRegistry:
    """Unified multi-host registry supporting local + dual-mode SSH remote targets."""

    def __init__(self, hosts: list[HostConfig] | None = None, *, discover_ssh_config: bool = True) -> None:
        self._configs: dict[str, HostConfig] = {
            "local": HostConfig(id="local", mode="local", workspace=str(Path.cwd()))
        }
        if discover_ssh_config:
            for ssh_host in parse_ssh_config():
                hid = f"ssh://{ssh_host.alias}"
                self._configs[hid] = HostConfig(
                    id=hid,
                    mode="ssh_agentless",
                    host=ssh_host.alias,
                    workspace="/",
                    port=ssh_host.port,
                    identity_file=ssh_host.identity_file,
                )
        for cfg in hosts or ():
            self._configs[cfg.id] = cfg
        self._tunnels: dict[str, RemoteDaemonTunnel] = {}

    def register(self, cfg: HostConfig) -> None:
        self._configs[cfg.id] = cfg

    async def remove(self, host_id: str) -> bool:
        if host_id == "local":
            raise ValueError("cannot remove the built-in 'local' host")
        if host_id not in self._configs:
            return False
        tunnel = self._tunnels.pop(host_id, None)
        if tunnel is not None:
            await tunnel.close()
        self._configs.pop(host_id, None)
        return True

    def list_hosts(self) -> list[HostStatus]:
        statuses: list[HostStatus] = []
        for cfg in self._configs.values():
            tunnel = self._tunnels.get(cfg.id)
            connected = True if cfg.mode == "local" else (tunnel.is_running if tunnel else False)
            statuses.append(
                HostStatus(
                    id=cfg.id,
                    mode=cfg.mode,
                    host=cfg.host or "localhost",
                    workspace=cfg.workspace,
                    connected=connected,
                    ws_url=tunnel.local_ws_url if tunnel and tunnel.is_running else "",
                )
            )
        return statuses

    def get_config(self, host_id: str) -> HostConfig:
        cfg = self._configs.get(host_id)
        if cfg is None:
            raise KeyError(f"unknown host_id: {host_id}")
        return cfg

    def resolve_host_id(self, ref: str) -> str:
        """Resolve fuzzy device references ('mac', 'ios', 'android', IP, 'ssh://mac', 'local') to a registered host_id."""
        needle = ref.strip()
        if not needle:
            return "local"
        if needle in self._configs:
            return needle
        lower = needle.casefold()
        if lower in {"local", "localhost", "this", "host"} and "local" in self._configs:
            return "local"
        with_scheme = f"ssh://{needle}"
        if with_scheme in self._configs:
            return with_scheme
        for hid, cfg in self._configs.items():
            short = hid.removeprefix("ssh://").casefold()
            host_cf = cfg.host.casefold()
            host_only = host_cf.split("@", 1)[-1]
            if lower in {hid.casefold(), short, host_cf, host_only}:
                return hid
        available = ", ".join(self._configs.keys())
        raise KeyError(f"Unknown device '{ref}'. Available devices: {available}")

    def create_execution_target(
        self,
        host_id: str,
        *,
        workspace: str | None = None,
        unrestricted_remote: bool = False,
    ) -> ExecutionTarget:
        cfg = self.get_config(host_id)
        ws = workspace or cfg.workspace
        if cfg.mode == "local":
            return LocalTarget(ws, name=cfg.id)
        return SSHTarget(
            cfg.host,
            ws,
            port=cfg.port,
            identity_file=cfg.identity_file or None,
            password=cfg.password or None,
            allow_outside_read=unrestricted_remote,
            allow_outside_write=unrestricted_remote,
        )

    async def ensure_daemon_tunnel(self, host_id: str) -> RemoteDaemonTunnel:
        cfg = self.get_config(host_id)
        if cfg.mode != "ssh_daemon":
            raise ValueError(f"host '{host_id}' is mode '{cfg.mode}', not 'ssh_daemon'")
        tunnel = self._tunnels.get(host_id)
        if tunnel is not None and tunnel.is_running:
            return tunnel
        tunnel = RemoteDaemonTunnel(
            cfg.host,
            remote_python=cfg.remote_python,
            port=cfg.port,
            identity_file=cfg.identity_file or None,
        )
        await tunnel.start()
        self._tunnels[host_id] = tunnel
        return tunnel

    async def close(self) -> None:
        for tunnel in list(self._tunnels.values()):
            await tunnel.close()
        self._tunnels.clear()
