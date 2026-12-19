"""Live MCPGateway, SkillLibrary, and Policy/Settings operations for ControlPlaneHub."""

from __future__ import annotations

import json
from typing import Any, Literal, cast

from nanotask.packs import MCPGateway, MCPServerSpec, SkillLibrary
from nanotask.server.protocol import (
    MCPServerView,
    PolicySettingsView,
    SettingsView,
    SkillItemView,
)


def refresh_skills_view(settings: SettingsView) -> list[SkillItemView]:
    """Scan all configured skill_paths while preserving per-skill enabled/preload toggles."""
    prev_by_name = {s.name: s for s in settings.skills}
    lib = SkillLibrary(list(settings.skill_paths))
    items: list[SkillItemView] = []
    for entry in lib.list_all():
        old = prev_by_name.get(entry.name)
        items.append(
            SkillItemView(
                name=entry.name,
                path=entry.path.as_posix(),
                description=entry.description,
                tags=list(entry.tags),
                enabled=old.enabled if old is not None else True,
                preload=old.preload if old is not None else False,
            )
        )
    settings.skills = items
    return items


def load_preloaded_skill_bodies(settings: SettingsView) -> list[tuple[str, str]]:
    """Read bodies of skills marked enabled=True & preload=True for Block 0 static prompt injection."""
    enabled_paths = [s.path for s in settings.skills if s.enabled]
    if not enabled_paths:
        return []
    lib = SkillLibrary(enabled_paths)
    loaded: list[tuple[str, str]] = []
    for skill in settings.skills:
        if not (skill.enabled and skill.preload):
            continue
        try:
            body, _ = lib.load_body(skill.name, max_chars=32_000)
            loaded.append((skill.name, body))
        except Exception:
            continue
    return loaded


def enabled_skill_paths(settings: SettingsView) -> list[str]:
    if settings.skills:
        return [s.path for s in settings.skills if s.enabled]
    return list(settings.skill_paths)


def parse_mcp_json_import(raw_json: str) -> list[MCPServerView]:
    """Parse standard Claude Desktop / Cursor `{"mcpServers": {...}}` JSON into MCPServerViews."""
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("MCP import JSON must be an object")
    servers_obj = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else data
    if not isinstance(servers_obj, dict):
        raise ValueError("No mcpServers mapping found in JSON")

    parsed: list[MCPServerView] = []
    for name, raw_cfg in servers_obj.items():
        if not isinstance(raw_cfg, dict):
            continue
        url = str(raw_cfg.get("url", "")).strip()
        cmd = str(raw_cfg.get("command", "")).strip()
        raw_type = str(raw_cfg.get("type") or raw_cfg.get("transport") or "").strip()
        if raw_type in {"stdio", "sse", "streamableHttp"}:
            transport = cast(Literal["stdio", "sse", "streamableHttp"], raw_type)
        else:
            transport = "streamableHttp" if url else "stdio"
        args = [str(a) for a in (raw_cfg.get("args") or ()) if isinstance(a, (str, int, float))]
        env = {str(k): str(v) for k, v in (raw_cfg.get("env") or {}).items()} if isinstance(raw_cfg.get("env"), dict) else {}
        headers = {str(k): str(v) for k, v in (raw_cfg.get("headers") or {}).items()} if isinstance(raw_cfg.get("headers"), dict) else {}
        parsed.append(
            MCPServerView(
                name=str(name).strip(),
                transport=transport,
                command=cmd,
                args=args,
                url=url,
                env=env,
                headers=headers,
                enabled=bool(raw_cfg.get("enabled", True)),
                tool_timeout=float(raw_cfg.get("tool_timeout", 30.0)),
            )
        )
    return parsed


def to_mcp_spec(view: MCPServerView) -> MCPServerSpec:
    return MCPServerSpec(
        name=view.name,
        transport=view.transport,
        command=view.command,
        args=tuple(view.args),
        env=dict(view.env),
        url=view.url,
        headers=dict(view.headers),
        tool_timeout=view.tool_timeout,
    )


async def rebuild_mcp_gateway(
    old_gateway: MCPGateway | None,
    settings: SettingsView,
) -> MCPGateway:
    """Close previous MCP connections and connect all enabled MCP servers, updating health views."""
    if old_gateway is not None:
        await old_gateway.close()
    specs = {s.name: to_mcp_spec(s) for s in settings.mcp_servers if s.enabled}
    gateway = MCPGateway(specs)
    await gateway.start()
    sync_mcp_health(gateway, settings)
    return gateway


def sync_mcp_health(gateway: MCPGateway, settings: SettingsView) -> None:
    health_map = gateway.health
    tools_by_server: dict[str, list[str]] = {}
    for info in gateway.catalog:
        tools_by_server.setdefault(info.server_name, []).append(info.public_name)
    for srv in settings.mcp_servers:
        if not srv.enabled:
            srv.health = "offline"
            srv.tool_count = 0
            srv.tools = []
            srv.error = ""
            continue
        st = health_map.get(srv.name)
        if st is None:
            srv.health = "offline"
            srv.tool_count = 0
            srv.tools = []
            srv.error = ""
        else:
            srv.health = st.state
            srv.tool_count = st.tool_count
            srv.tools = tools_by_server.get(srv.name, [])
            srv.error = st.error


def apply_policy_update(policy: PolicySettingsView, payload: dict[str, Any]) -> PolicySettingsView:
    if payload.get("default_exec_policy") in {"allow", "ask", "deny"}:
        policy.default_exec_policy = cast(
            Literal["allow", "ask", "deny"], payload["default_exec_policy"]
        )
    if isinstance(payload.get("ask_tools"), list):
        policy.ask_tools = [str(x).strip() for x in payload["ask_tools"] if str(x).strip()]
    if isinstance(payload.get("deny_tools"), list):
        policy.deny_tools = [str(x).strip() for x in payload["deny_tools"] if str(x).strip()]
    if "redact_secrets" in payload:
        policy.redact_secrets = bool(payload["redact_secrets"])
    if "max_turns" in payload:
        policy.max_turns = max(0, int(payload["max_turns"]))
    if "max_seconds" in payload:
        policy.max_seconds = max(0.0, float(payload["max_seconds"]))
    if "context_window_tokens" in payload:
        policy.context_window_tokens = max(4_000, int(payload["context_window_tokens"]))
    if "media_retention_turns" in payload:
        policy.media_retention_turns = max(0, int(payload["media_retention_turns"]))
    if "self_dev_enabled" in payload:
        policy.self_dev_enabled = bool(payload["self_dev_enabled"])
    if "self_dev_require_approval" in payload:
        policy.self_dev_require_approval = bool(payload["self_dev_require_approval"])
    return policy
