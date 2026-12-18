"""MCP client adapter (stdio / SSE / streamableHttp) with optional mcp dependency."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

MCPTransportKind = Literal["stdio", "sse", "streamableHttp"]


@dataclass(frozen=True, slots=True)
class MCPServerSpec:
    name: str
    transport: MCPTransportKind = "stdio"
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    enabled_tools: tuple[str, ...] = ("*",)
    tool_timeout: float = 30.0


@dataclass(frozen=True, slots=True)
class MCPToolInfo:
    public_name: str
    server_name: str
    remote_name: str
    description: str
    input_schema: dict[str, Any]
    timeout: float = 30.0


class MCPClientProtocol(Protocol):
    async def connect(self, spec: MCPServerSpec, *, resolved_env: Mapping[str, str], resolved_headers: Mapping[str, str]) -> None: ...
    async def list_tools(self) -> list[dict[str, Any]]: ...
    async def call_tool(self, name: str, arguments: Mapping[str, Any], *, timeout: float) -> str: ...
    async def close(self) -> None: ...


class StdMCPClient:
    """Thin wrapper over the official `mcp` Python SDK (imported lazily when nanotask[mcp] is installed)."""

    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        self._session: Any = None

    async def connect(
        self,
        spec: MCPServerSpec,
        *,
        resolved_env: Mapping[str, str],
        resolved_headers: Mapping[str, str],
    ) -> None:
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError as exc:
            raise RuntimeError("MCPPack requires 'mcp'; install with `pip install nanotask[mcp]`") from exc

        stack = AsyncExitStack()
        try:
            if spec.transport == "stdio":
                params = StdioServerParameters(
                    command=spec.command,
                    args=list(spec.args),
                    env=dict(resolved_env) or None,
                )
                read_s, write_s = await stack.enter_async_context(stdio_client(params))
            elif spec.transport == "sse":
                from mcp.client.sse import sse_client

                read_s, write_s = await stack.enter_async_context(
                    sse_client(spec.url, headers=dict(resolved_headers))
                )
            else:
                from mcp.client.streamable_http import streamablehttp_client

                read_s, write_s, _ = await stack.enter_async_context(
                    streamablehttp_client(spec.url, headers=dict(resolved_headers))
                )

            session = await stack.enter_async_context(ClientSession(read_s, write_s))
            await session.initialize()
            self._stack = stack
            self._session = session
        except BaseException:
            await stack.aclose()
            raise

    async def list_tools(self) -> list[dict[str, Any]]:
        if self._session is None:
            raise RuntimeError("MCP client is not connected")
        resp = await self._session.list_tools()
        return [
            {
                "name": str(t.name),
                "description": str(t.description or ""),
                "inputSchema": dict(t.inputSchema or {"type": "object"}),
            }
            for t in resp.tools
        ]

    async def call_tool(self, name: str, arguments: Mapping[str, Any], *, timeout: float) -> str:
        if self._session is None:
            raise RuntimeError("MCP client is not connected")
        resp = await asyncio.wait_for(
            self._session.call_tool(name, arguments=dict(arguments)),
            timeout=timeout,
        )
        chunks: list[str] = []
        for item in getattr(resp, "content", ()) or ():
            text = getattr(item, "text", None)
            if isinstance(text, str):
                chunks.append(text)
            else:
                dumper = getattr(item, "model_dump", None)
                dumped = dumper() if callable(dumper) else str(item)
                chunks.append(json.dumps(dumped, ensure_ascii=False))
        return "\n".join(chunks)

    async def close(self) -> None:
        stack, self._stack = self._stack, None
        self._session = None
        if stack is not None:
            with contextlib.suppress(Exception):
                await stack.aclose()
