"""MCPPack: lazy discover_dynamic_tools & fail-closed call_dynamic_tool meta-tools."""

from __future__ import annotations

import json
from typing import Any

from nanotask.core import PackRegistrar, ToolContext, ToolResult, tool
from nanotask.packs.mcp.gateway import MCPGateway


class MCPPack:
    name = "mcp"
    version = "2.0.0"
    dependencies: tuple[str, ...] = ()

    def __init__(self, gateway: MCPGateway) -> None:
        self.gateway = gateway

    def register(self, registrar: PackRegistrar) -> None:
        gateway = self.gateway

        @tool(
            name="discover_dynamic_tools",
            description="Search available MCP tools and record their schemas in the current run before calling them.",
            read_only=True,
            idempotent=True,
        )
        async def discover_dynamic_tools(
            query: str = "", server: str = "", ctx: ToolContext | None = None
        ) -> str:
            matches = gateway.discover(query, server=server)
            if ctx is not None:
                seen: set[str] = ctx.state.pack_data.setdefault("mcp_discovered", set())
                for item in matches:
                    seen.add(item.public_name)
            return json.dumps(
                [
                    {
                        "name": m.public_name,
                        "server": m.server_name,
                        "description": m.description,
                        "input_schema": m.input_schema,
                    }
                    for m in matches
                ],
                ensure_ascii=False,
            )

        @tool(
            name="call_dynamic_tool",
            description="Invoke an MCP tool that has been discovered in the current run.",
        )
        async def call_dynamic_tool(
            tool_name: str, arguments: dict[str, Any], ctx: ToolContext
        ) -> ToolResult:
            discovered: set[str] = ctx.state.pack_data.get("mcp_discovered", set())
            if tool_name not in discovered:
                return ToolResult.error(
                    f"MCP tool '{tool_name}' must be discovered via discover_dynamic_tools before calling.",
                    call_id=ctx.call_id,
                    name="call_dynamic_tool",
                )
            try:
                output = await gateway.call_tool(tool_name, arguments)
                return ToolResult.ok(output, call_id=ctx.call_id, name="call_dynamic_tool")
            except Exception as exc:
                return ToolResult.error(str(exc), call_id=ctx.call_id, name="call_dynamic_tool")

        registrar.add_tool(discover_dynamic_tools)
        registrar.add_tool(call_dynamic_tool)
        registrar.on_close(gateway.close)
