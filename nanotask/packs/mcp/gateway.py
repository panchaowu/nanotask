"""Zero-mixin MCPGateway: immutable catalog snapshot, secret:// resolution, and per-server health isolation."""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from nanotask.packs.mcp.client import MCPClientProtocol, MCPServerSpec, MCPToolInfo, StdMCPClient
from nanotask.platform import SecretStore

HealthState = Literal["online", "degraded", "error"]


@dataclass(frozen=True, slots=True)
class MCPServerHealth:
    server: str
    state: HealthState
    tool_count: int = 0
    error: str = ""


class MCPGateway:
    """Owns MCP client connections and isolates failures per server (no mixins, no silent fallback)."""

    def __init__(
        self,
        servers: Mapping[str, MCPServerSpec] | None = None,
        *,
        secret_store: SecretStore | None = None,
        client_factory: Callable[[], MCPClientProtocol] = StdMCPClient,
    ) -> None:
        self._specs = dict(servers or {})
        self._secret_store = secret_store
        self._client_factory = client_factory
        self._clients: dict[str, MCPClientProtocol] = {}
        self._catalog: dict[str, MCPToolInfo] = {}
        self._health: dict[str, MCPServerHealth] = {}

    @property
    def catalog(self) -> tuple[MCPToolInfo, ...]:
        return tuple(self._catalog.values())

    @property
    def health(self) -> dict[str, MCPServerHealth]:
        return dict(self._health)

    async def start(self) -> None:
        for name, spec in self._specs.items():
            await self.connect_server(name, spec)

    async def connect_server(self, name: str, spec: MCPServerSpec) -> MCPServerHealth:
        client = self._client_factory()
        try:
            env = self._resolve_secrets(spec.env)
            headers = self._resolve_secrets(spec.headers)
            await client.connect(spec, resolved_env=env, resolved_headers=headers)
            raw_tools = await client.list_tools()
            added = 0
            for item in raw_tools:
                remote_name = str(item["name"])
                public_name = f"mcp_{name}_{remote_name}"
                if not _is_enabled(spec.enabled_tools, remote_name, public_name):
                    continue
                if public_name in self._catalog:
                    raise ValueError(f"duplicate MCP tool name: {public_name}")
                self._catalog[public_name] = MCPToolInfo(
                    public_name=public_name,
                    server_name=name,
                    remote_name=remote_name,
                    description=str(item.get("description", "")),
                    input_schema=dict(item.get("inputSchema") or {"type": "object"}),
                    timeout=spec.tool_timeout,
                )
                added += 1
            self._clients[name] = client
            status = MCPServerHealth(server=name, state="online", tool_count=added)
            self._health[name] = status
            return status
        except Exception as exc:
            await client.close()
            status = MCPServerHealth(server=name, state="error", tool_count=0, error=str(exc))
            self._health[name] = status
            return status

    def discover(self, query: str = "", *, server: str = "") -> list[MCPToolInfo]:
        q = query.strip().casefold()
        out: list[MCPToolInfo] = []
        for info in self._catalog.values():
            if server and info.server_name != server:
                continue
            if q and q not in f"{info.public_name} {info.description}".casefold():
                continue
            out.append(info)
        return out

    async def call_tool(self, public_name: str, arguments: Mapping[str, object]) -> str:
        info = self._catalog.get(public_name)
        if info is None:
            raise KeyError(f"unknown MCP tool: {public_name}")
        client = self._clients.get(info.server_name)
        if client is None:
            raise RuntimeError(f"MCP server '{info.server_name}' is offline")
        try:
            return await client.call_tool(info.remote_name, arguments, timeout=info.timeout)
        except Exception as exc:
            prev = self._health.get(info.server_name)
            count = prev.tool_count if prev else 0
            self._health[info.server_name] = MCPServerHealth(
                server=info.server_name,
                state="degraded",
                tool_count=count,
                error=str(exc),
            )
            raise

    async def close(self) -> None:
        for client in list(self._clients.values()):
            await client.close()
        self._clients.clear()

    def _resolve_secrets(self, mapping: Mapping[str, str]) -> dict[str, str]:
        resolved: dict[str, str] = {}
        for key, value in mapping.items():
            if value.startswith("secret://"):
                if self._secret_store is None:
                    raise RuntimeError(f"secret reference '{value}' requires a configured SecretStore")
                secret = self._secret_store.get(value)
                if secret is None:
                    raise RuntimeError(f"missing secret for reference '{value}'")
                resolved[key] = secret
            else:
                resolved[key] = value
        return resolved


def _is_enabled(patterns: tuple[str, ...], remote_name: str, public_name: str) -> bool:
    return any(
        fnmatch.fnmatch(remote_name, p) or fnmatch.fnmatch(public_name, p)
        for p in patterns
    )
