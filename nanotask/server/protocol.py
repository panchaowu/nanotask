"""Authoritative Pydantic V2 protocol schemas and deterministic TypeScript codegen."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ProtocolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HostView(ProtocolModel):
    id: str
    mode: Literal["local", "ssh_daemon", "ssh_agentless"]
    host: str
    workspace: str
    port: int | None = None
    identity_file: str = ""
    has_password: bool = False
    connected: bool
    os_info: str = ""
    last_error: str = ""


class ProviderSettingsView(ProtocolModel):
    kind: Literal["openai", "anthropic"] = "openai"
    base_url: str = "http://127.0.0.1:8765/v1"
    model: str = "gpt-5.6-sol"
    api_surface: Literal["responses", "chat"] = "responses"
    reasoning_effort: Literal["off", "minimal", "low", "medium", "high", "xhigh"] = "off"
    available_models: list[str] = Field(default_factory=list)
    healthy: bool = False
    last_error: str = ""


class MCPServerView(ProtocolModel):
    name: str
    transport: Literal["stdio", "sse", "streamableHttp"] = "stdio"
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    tool_timeout: float = 30.0
    health: Literal["online", "degraded", "error", "offline"] = "offline"
    tool_count: int = 0
    tools: list[str] = Field(default_factory=list)
    error: str = ""


class SkillItemView(ProtocolModel):
    name: str
    path: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True
    preload: bool = False


class PolicySettingsView(ProtocolModel):
    default_exec_policy: Literal["allow", "ask", "deny"] = "allow"
    ask_tools: list[str] = Field(default_factory=list)
    deny_tools: list[str] = Field(default_factory=list)
    redact_secrets: bool = True
    max_turns: int = 0
    max_seconds: float = 0.0
    context_window_tokens: int = 128_000
    media_retention_turns: int = 3
    self_dev_enabled: bool = False
    self_dev_require_approval: bool = True


class SettingsView(ProtocolModel):
    provider: ProviderSettingsView = Field(default_factory=ProviderSettingsView)
    custom_system_prompt: str = ""
    skill_paths: list[str] = Field(default_factory=list)
    skills: list[SkillItemView] = Field(default_factory=list)
    mcp_servers: list[MCPServerView] = Field(default_factory=list)
    policy: PolicySettingsView = Field(default_factory=PolicySettingsView)


class TodoItemView(ProtocolModel):
    id: str
    content: str
    status: Literal["pending", "in_progress", "completed", "cancelled"] = "pending"


class MissionPhaseView(ProtocolModel):
    id: str
    title: str
    status: Literal["planned", "in_progress", "completed", "skipped"] = "planned"
    objective: str = ""
    outcome: str = ""


class MissionDiscoveryView(ProtocolModel):
    id: str
    fact: str
    evidence: str = ""
    status: Literal["verified", "hypothesis"] = "verified"


class MissionView(ProtocolModel):
    goal: str = ""
    phases: list[MissionPhaseView] = Field(default_factory=list)
    discoveries: list[MissionDiscoveryView] = Field(default_factory=list)
    dead_ends: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    replan_log: list[str] = Field(default_factory=list)


class ArtifactView(ProtocolModel):
    id: str
    kind: str
    title: str
    path: str = ""
    mime_type: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class ToolCallView(ProtocolModel):
    call_id: str
    name: str
    status: Literal["running", "completed", "error", "waiting_approval"] = "running"
    arguments: dict[str, Any] = Field(default_factory=dict)
    preview: str = ""
    output: str = ""
    duration_ms: int = 0
    is_error: bool = False
    started_at: str = ""


class AttachmentView(ProtocolModel):
    id: str = ""
    kind: Literal["file", "folder", "range", "image", "pasted", "changes"] = "file"
    label: str = ""
    path: str = ""
    start_line: int | None = None
    end_line: int | None = None
    preview: str = ""
    url: str = ""
    mime_type: str = ""
    line_count: int = 0


class TimelineEntry(ProtocolModel):
    seq: int
    kind: str
    turn: int = 0
    role: str = ""
    text: str = ""
    reasoning_summary: str = ""
    tool_name: str = ""
    call_id: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: str = ""
    duration_ms: int = 0
    is_error: bool = False
    pinned: bool = False
    artifact_id: str = ""
    attachments: list[AttachmentView] = Field(default_factory=list)
    timestamp: str = ""


class ApprovalView(ProtocolModel):
    approval_id: str
    run_id: str
    call_id: str
    tool: str
    reason: str
    risk: str = "medium"


class ContextMeterView(ProtocolModel):
    estimated_tokens: int = 0
    context_window_tokens: int = 128_000
    total_tokens: int = 0
    compactions: int = 0
    last_real_input_tokens: int = 0
    last_cached_tokens: int = 0
    occupancy_pct: float = 0.0
    cache_hit_pct: float = 0.0
    decayed_images: int = 0
    pinned_facts: list[str] = Field(default_factory=list)


class ThreadView(ProtocolModel):
    thread_id: str
    host_id: str = "local"
    workspace: str = "."
    title: str = "New Session"
    run_ids: list[str] = Field(default_factory=list)
    updated_at: str = ""


class RunView(ProtocolModel):
    run_id: str
    thread_id: str
    parent_run_id: str | None = None
    role: str = ""
    background: bool = False
    host_id: str = "local"
    workspace: str = "."
    model: str = ""
    system_prompt: str = ""
    tools: list[str] = Field(default_factory=list)
    user_prompt: str = ""
    checkpoint_snapshot_id: str = ""
    checkpoint_backend: str = ""
    status: str = "created"
    outcome: str | None = None
    turn: int = 0
    streaming_text: str = ""
    final_text: str = ""
    error: str | None = None
    pending_approval: ApprovalView | None = None
    human_request_reason: str = ""
    context: ContextMeterView = Field(default_factory=ContextMeterView)
    timeline: list[TimelineEntry] = Field(default_factory=list)
    tool_calls: list[ToolCallView] = Field(default_factory=list)
    artifacts: list[ArtifactView] = Field(default_factory=list)
    todos: list[TodoItemView] = Field(default_factory=list)
    mission: MissionView | None = None


class UIStateSnapshot(ProtocolModel):
    seq: int = 0
    active_host_id: str = "local"
    active_thread_id: str = ""
    active_run_id: str = ""
    last_undo_snapshot_id: str = ""
    last_undo_label: str = ""
    hosts: list[HostView] = Field(default_factory=list)
    threads: dict[str, ThreadView] = Field(default_factory=dict)
    runs: dict[str, RunView] = Field(default_factory=dict)
    settings: SettingsView = Field(default_factory=SettingsView)


class DebugTelemetry(ProtocolModel):
    url: str = ""
    active_panel: str = "timeline"
    active_run_id: str = ""
    client_seq: int = 0
    window_errors: list[str] = Field(default_factory=list)
    console_errors: list[str] = Field(default_factory=list)
    store_summary: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = ""


class ClientCommand(ProtocolModel):
    type: Literal[
        "cmd.run.start",
        "cmd.run.cancel",
        "cmd.run.steer",
        "cmd.run.fork",
        "cmd.run.resume",
        "cmd.approval.decide",
        "cmd.human.respond",
        "cmd.host.switch",
        "cmd.host.configure",
        "cmd.host.upsert",
        "cmd.host.delete",
        "cmd.host.test",
        "cmd.thread.create",
        "cmd.thread.select",
        "cmd.thread.rename",
        "cmd.thread.delete",
        "cmd.context.pin",
        "cmd.settings.update",
        "cmd.settings.test_provider",
        "cmd.mcp.upsert",
        "cmd.mcp.delete",
        "cmd.mcp.test",
        "cmd.mcp.import_json",
        "cmd.skills.add_path",
        "cmd.skills.remove_path",
        "cmd.skills.toggle",
        "cmd.policy.update",
        "debug.telemetry",
        "debug.action_ack",
    ]
    request_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class ServerMessage(ProtocolModel):
    type: Literal["state.snapshot", "state.patch", "debug.action", "error"]
    seq: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)


def generate_typescript_protocol() -> str:
    """Deterministically generate `ui/src/generated/protocol.ts` from Pydantic schemas."""
    return """// AUTO-GENERATED by `nanotask codegen` from nanotask/server/protocol.py.
// DO NOT EDIT BY HAND.

export type HostMode = "local" | "ssh_daemon" | "ssh_agentless";
export type ApiSurface = "responses" | "chat";
export type ReasoningEffort = "off" | "minimal" | "low" | "medium" | "high" | "xhigh";

export interface HostView {
  id: string;
  mode: HostMode;
  host: string;
  workspace: string;
  port: number | null;
  identity_file: string;
  has_password: boolean;
  connected: boolean;
  os_info: string;
  last_error: string;
}

export interface ProviderSettingsView {
  kind: "openai" | "anthropic";
  base_url: string;
  model: string;
  api_surface: ApiSurface;
  reasoning_effort: ReasoningEffort;
  available_models: string[];
  healthy: boolean;
  last_error: string;
}

export interface MCPServerView {
  name: string;
  transport: "stdio" | "sse" | "streamableHttp";
  command: string;
  args: string[];
  url: string;
  env: Record<string, string>;
  headers: Record<string, string>;
  enabled: boolean;
  tool_timeout: number;
  health: "online" | "degraded" | "error" | "offline";
  tool_count: number;
  tools: string[];
  error: string;
}

export interface SkillItemView {
  name: string;
  path: string;
  description: string;
  tags: string[];
  enabled: boolean;
  preload: boolean;
}

export interface PolicySettingsView {
  default_exec_policy: "allow" | "ask" | "deny";
  ask_tools: string[];
  deny_tools: string[];
  redact_secrets: boolean;
  max_turns: number;
  max_seconds: number;
  context_window_tokens: number;
  media_retention_turns: number;
  self_dev_enabled: boolean;
  self_dev_require_approval: boolean;
}

export interface SettingsView {
  provider: ProviderSettingsView;
  custom_system_prompt: string;
  skill_paths: string[];
  skills: SkillItemView[];
  mcp_servers: MCPServerView[];
  policy: PolicySettingsView;
}

export interface TodoItemView {
  id: string;
  content: string;
  status: "pending" | "in_progress" | "completed" | "cancelled";
}

export interface MissionPhaseView {
  id: string;
  title: string;
  status: "planned" | "in_progress" | "completed" | "skipped";
  objective: string;
  outcome: string;
}

export interface MissionDiscoveryView {
  id: string;
  fact: string;
  evidence: string;
  status: "verified" | "hypothesis";
}

export interface MissionView {
  goal: string;
  phases: MissionPhaseView[];
  discoveries: MissionDiscoveryView[];
  dead_ends: string[];
  open_questions: string[];
  replan_log: string[];
}

export interface ArtifactView {
  id: string;
  kind: string;
  title: string;
  path: string;
  mime_type: string;
  data: Record<string, unknown>;
}

export interface ToolCallView {
  call_id: string;
  name: string;
  status: "running" | "completed" | "error" | "waiting_approval";
  arguments: Record<string, unknown>;
  preview: string;
  output: string;
  duration_ms: number;
  is_error: boolean;
  started_at?: string;
}

export type AttachmentKind = "file" | "folder" | "range" | "image" | "pasted" | "changes";

export interface AttachmentView {
  id: string;
  kind: AttachmentKind;
  label: string;
  path: string;
  start_line: number | null;
  end_line: number | null;
  preview: string;
  url: string;
  mime_type: string;
  line_count: number;
}

export interface TimelineEntry {
  seq: number;
  kind: string;
  turn: number;
  role: string;
  text: string;
  reasoning_summary: string;
  tool_name: string;
  call_id: string;
  arguments: Record<string, unknown>;
  output: string;
  duration_ms: number;
  is_error: boolean;
  pinned: boolean;
  artifact_id: string;
  attachments: AttachmentView[];
  timestamp: string;
}

export interface ApprovalView {
  approval_id: string;
  run_id: string;
  call_id: string;
  tool: string;
  reason: string;
  risk: string;
}

export interface ContextMeterView {
  estimated_tokens: number;
  context_window_tokens: number;
  total_tokens: number;
  compactions: number;
  last_real_input_tokens: number;
  last_cached_tokens: number;
  occupancy_pct: number;
  cache_hit_pct: number;
  decayed_images: number;
  pinned_facts: string[];
}

export interface ThreadView {
  thread_id: string;
  host_id: string;
  workspace: string;
  title: string;
  run_ids: string[];
  updated_at: string;
}

export interface RunView {
  run_id: string;
  thread_id: string;
  parent_run_id: string | null;
  role: string;
  background: boolean;
  host_id: string;
  workspace: string;
  model: string;
  system_prompt: string;
  tools: string[];
  user_prompt: string;
  checkpoint_snapshot_id: string;
  checkpoint_backend: string;
  status: string;
  outcome: string | null;
  turn: number;
  streaming_text: string;
  final_text: string;
  error: string | null;
  pending_approval: ApprovalView | null;
  human_request_reason: string;
  context: ContextMeterView;
  timeline: TimelineEntry[];
  tool_calls: ToolCallView[];
  artifacts: ArtifactView[];
  todos: TodoItemView[];
  mission: MissionView | null;
}

export interface UIStateSnapshot {
  seq: number;
  active_host_id: string;
  active_thread_id: string;
  active_run_id: string;
  last_undo_snapshot_id: string;
  last_undo_label: string;
  hosts: HostView[];
  threads: Record<string, ThreadView>;
  runs: Record<string, RunView>;
  settings: SettingsView;
}

export interface DebugTelemetry {
  url: string;
  active_panel: string;
  active_run_id: string;
  client_seq: number;
  window_errors: string[];
  console_errors: string[];
  store_summary: Record<string, unknown>;
  timestamp: string;
}

export type ClientCommandType =
  | "cmd.run.start"
  | "cmd.run.cancel"
  | "cmd.run.steer"
  | "cmd.run.fork"
  | "cmd.run.resume"
  | "cmd.approval.decide"
  | "cmd.human.respond"
  | "cmd.host.switch"
  | "cmd.host.configure"
  | "cmd.host.upsert"
  | "cmd.host.delete"
  | "cmd.host.test"
  | "cmd.thread.create"
  | "cmd.thread.select"
  | "cmd.thread.rename"
  | "cmd.thread.delete"
  | "cmd.context.pin"
  | "cmd.settings.update"
  | "cmd.settings.test_provider"
  | "cmd.mcp.upsert"
  | "cmd.mcp.delete"
  | "cmd.mcp.test"
  | "cmd.mcp.import_json"
  | "cmd.skills.add_path"
  | "cmd.skills.remove_path"
  | "cmd.skills.toggle"
  | "cmd.policy.update"
  | "debug.telemetry"
  | "debug.action_ack";

export interface ClientCommand {
  type: ClientCommandType;
  request_id?: string;
  payload: Record<string, unknown>;
}

export interface ServerMessage {
  type: "state.snapshot" | "state.patch" | "debug.action" | "error";
  seq: number;
  payload: Record<string, unknown>;
}
"""
