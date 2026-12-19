import { create } from "zustand";
import type {
  AttachmentKind,
  RunView,
  ServerMessage,
  SettingsView,
  UIStateSnapshot,
} from "../generated/protocol";

export type PanelKind =
  | "timeline"
  | "files"
  | "changes"
  | "mission"
  | "terminal"
  | "artifacts"
  | "context"
  | "subagents";
export type ConnectionState = "disconnected" | "connecting" | "connected" | "auth_required" | "fixture";

export interface ComposerAttachment {
  id: string;
  kind: AttachmentKind;
  label: string;
  path?: string;
  start_line?: number;
  end_line?: number;
  content?: string;
  upload_id?: string;
  url?: string;
  mime_type?: string;
  line_count?: number;
}

interface AppStoreState {
  snapshot: UIStateSnapshot;
  activePanel: PanelKind;
  selectedFilePath: string;
  composerDraft: string;
  composerAttachments: ComposerAttachment[];
  settingsOpen: boolean;
  connectionState: ConnectionState;
  token: string;
  lastError: string | null;
  windowErrors: string[];
  consoleErrors: string[];
  setActivePanel: (panel: PanelKind) => void;
  setSelectedFilePath: (path: string) => void;
  setComposerDraft: (text: string) => void;
  appendComposerDraft: (snippet: string) => void;
  addComposerAttachment: (att: Omit<ComposerAttachment, "id"> & { id?: string }) => void;
  removeComposerAttachment: (id: string) => void;
  clearComposerAttachments: () => void;
  setSettingsOpen: (open: boolean) => void;
  setActiveRunId: (runId: string) => void;
  setConnectionState: (state: ConnectionState) => void;
  setToken: (token: string) => void;
  setLastError: (err: string | null) => void;
  recordWindowError: (msg: string) => void;
  recordConsoleError: (msg: string) => void;
  applyServerMessage: (msg: ServerMessage) => void;
  applyFixtureJsonl: (jsonlText: string) => void;
  executeDebugAction: (action: Record<string, unknown>) => Record<string, unknown>;
  reset: () => void;
}

const DEFAULT_SETTINGS: SettingsView = {
  provider: {
    kind: "openai",
    base_url: "http://127.0.0.1:8765/v1",
    model: "gpt-5.6-sol",
    api_surface: "responses",
    reasoning_effort: "off",
    available_models: [],
    healthy: false,
    last_error: "",
  },
  custom_system_prompt: "",
  skill_paths: [],
  skills: [],
  mcp_servers: [],
  policy: {
    default_exec_policy: "allow",
    ask_tools: [],
    deny_tools: [],
    redact_secrets: true,
    max_turns: 0,
    max_seconds: 0,
    context_window_tokens: 128000,
    media_retention_turns: 3,
    self_dev_enabled: false,
    self_dev_require_approval: true,
  },
};

const EMPTY_SNAPSHOT: UIStateSnapshot = {
  seq: 0,
  active_host_id: "local",
  active_thread_id: "",
  active_run_id: "",
  last_undo_snapshot_id: "",
  last_undo_label: "",
  hosts: [
    {
      id: "local",
      mode: "local",
      host: "localhost",
      workspace: ".",
      port: null,
      identity_file: "",
      has_password: false,
      connected: true,
      os_info: "",
      last_error: "",
    },
  ],
  threads: {},
  runs: {},
  settings: DEFAULT_SETTINGS,
};

function makeEmptyRun(runId: string): RunView {
  return {
    run_id: runId,
    thread_id: runId,
    parent_run_id: null,
    role: "",
    background: false,
    host_id: "local",
    workspace: ".",
    model: "",
    system_prompt: "",
    tools: [],
    user_prompt: "",
    checkpoint_snapshot_id: "",
    checkpoint_backend: "",
    status: "running",
    outcome: null,
    turn: 0,
    streaming_text: "",
    final_text: "",
    error: null,
    pending_approval: null,
    human_request_reason: "",
    context: {
      estimated_tokens: 0,
      total_tokens: 0,
      compactions: 0,
      context_window_tokens: 128000,
      last_real_input_tokens: 0,
      last_cached_tokens: 0,
      occupancy_pct: 0,
      cache_hit_pct: 0,
      decayed_images: 0,
      pinned_facts: [],
    },
    timeline: [],
    tool_calls: [],
    artifacts: [],
    todos: [],
    mission: null,
  };
}

function reduceFixtureEvent(snap: UIStateSnapshot, row: Record<string, unknown>): void {
  const runId = String(row.run_id ?? "fixture_run");
  const seq = Number(row.seq ?? snap.seq + 1);
  const kind = String(row.kind ?? "");
  const payload = (row.payload ?? {}) as Record<string, unknown>;
  const ts = String(row.timestamp ?? "");

  if (!snap.runs[runId]) {
    snap.runs[runId] = makeEmptyRun(runId);
    snap.active_run_id = runId;
    if (!snap.threads[runId]) {
      snap.threads[runId] = {
        thread_id: runId,
        host_id: "local",
        workspace: ".",
        title: "Fixture Session",
        run_ids: [runId],
        updated_at: ts,
      };
      snap.active_thread_id = runId;
    }
  }
  const run = snap.runs[runId];
  snap.seq = Math.max(snap.seq + 1, seq);

  if (kind === "run.started") {
    run.status = "running";
    if (typeof payload.system_prompt === "string") run.system_prompt = payload.system_prompt;
    if (Array.isArray(payload.tools)) run.tools = payload.tools.map(String);
    if (typeof payload.prompt === "string") run.user_prompt = payload.prompt;
  } else if (kind === "user.message") {
    const text = String(payload.text ?? "");
    if (text) {
      run.user_prompt = text;
      snap.threads[run.thread_id].title = text.slice(0, 44);
      run.timeline.push({
        seq,
        kind,
        turn: Number(payload.turn ?? 0),
        role: "user",
        text,
        reasoning_summary: "",
        tool_name: "",
        call_id: "",
        arguments: {},
        output: "",
        duration_ms: 0,
        is_error: false,
        pinned: false,
        artifact_id: "",
        attachments: [],
        timestamp: ts,
      });
    }
  } else if (kind === "turn.started") {
    run.turn = Number(payload.turn ?? run.turn);
    run.streaming_text = "";
  } else if (kind === "context.built") {
    run.context.estimated_tokens = Number(payload.estimated_tokens ?? run.context.estimated_tokens);
    run.context.total_tokens = Number(payload.total_tokens ?? run.context.total_tokens);
    run.context.compactions = Number(payload.compactions ?? run.context.compactions);
    run.context.last_real_input_tokens = Number(payload.last_real_input_tokens ?? run.context.last_real_input_tokens);
    run.context.last_cached_tokens = Number(payload.last_cached_tokens ?? run.context.last_cached_tokens);
    run.context.occupancy_pct = Number(payload.occupancy_pct ?? run.context.occupancy_pct);
    run.context.decayed_images = Number(payload.decayed_images ?? run.context.decayed_images);
    if (run.context.last_real_input_tokens > 0) {
      run.context.cache_hit_pct = Math.round((run.context.last_cached_tokens / run.context.last_real_input_tokens) * 1000) / 10;
    }
  } else if (kind === "model.delta") {
    run.streaming_text += String(payload.text ?? "");
  } else if (kind === "model.completed") {
    const finalText = String(payload.text ?? run.streaming_text);
    const reasoning = String(payload.reasoning_summary ?? "");
    if (finalText || reasoning) {
      run.timeline.push({
        seq,
        kind,
        turn: run.turn,
        role: "assistant",
        text: finalText,
        reasoning_summary: reasoning,
        tool_name: "",
        call_id: "",
        arguments: {},
        output: "",
        duration_ms: 0,
        is_error: false,
        pinned: false,
        artifact_id: "",
        attachments: [],
        timestamp: ts,
      });
      if (finalText) run.final_text = finalText;
      run.streaming_text = "";
    }
  } else if (kind === "tool.started") {
    run.tool_calls.push({
      call_id: String(payload.call_id ?? ""),
      name: String(payload.tool ?? ""),
      status: "running",
      arguments: (payload.arguments ?? {}) as Record<string, unknown>,
      preview: "",
      output: "",
      duration_ms: 0,
      is_error: false,
      started_at: ts,
    });
  } else if (kind === "tool.completed") {
    const callId = String(payload.call_id ?? "");
    const isErr = Boolean(payload.is_error);
    const preview = String(payload.preview ?? "");
    const output = String(payload.output ?? preview);
    const duration = Number(payload.duration_ms ?? 0);
    const target = [...run.tool_calls].reverse().find((t) => t.call_id === callId);
    const args = target?.arguments ?? {};
    if (target) {
      target.status = isErr ? "error" : "completed";
      target.is_error = isErr;
      target.preview = preview;
      target.output = output;
      target.duration_ms = duration;
    }
    run.timeline.push({
      seq,
      kind,
      turn: run.turn,
      role: "tool",
      text: preview,
      reasoning_summary: "",
      tool_name: String(payload.tool ?? ""),
      call_id: callId,
      arguments: args,
      output,
      duration_ms: duration,
        is_error: isErr,
        pinned: false,
        artifact_id: "",
        attachments: [],
        timestamp: ts,
    });
  } else if (kind === "artifact.created") {
    run.artifacts.push({
      id: String(payload.artifact_id ?? ""),
      kind: String(payload.kind ?? "text"),
      title: String(payload.title ?? ""),
      path: String(payload.path ?? ""),
      mime_type: "",
      data: (payload.data ?? {}) as Record<string, unknown>,
    });
  } else if (kind === "approval.requested") {
    run.status = "waiting_approval";
    run.pending_approval = {
      approval_id: String(payload.approval_id ?? ""),
      run_id: runId,
      call_id: String(payload.call_id ?? ""),
      tool: String(payload.tool ?? ""),
      reason: String(payload.reason ?? ""),
      risk: String(payload.risk ?? "medium"),
    };
  } else if (kind === "human.requested") {
    run.status = "need_human";
    run.human_request_reason = String(payload.reason ?? "");
  } else if (kind === "run.finished") {
    run.status = String(payload.status ?? "completed");
    run.outcome = payload.outcome ? String(payload.outcome) : null;
  }
}

export const useAppStore = create<AppStoreState>((set, get) => ({
  snapshot: structuredClone(EMPTY_SNAPSHOT),
  activePanel: "timeline",
  selectedFilePath: "",
  composerDraft: "",
  composerAttachments: [],
  settingsOpen: false,
  connectionState: "disconnected",
  token: "",
  lastError: null,
  windowErrors: [],
  consoleErrors: [],

  setActivePanel: (panel) => set({ activePanel: panel }),
  setSelectedFilePath: (selectedFilePath) => set({ selectedFilePath }),
  setComposerDraft: (composerDraft) => set({ composerDraft }),
  appendComposerDraft: (snippet) =>
    set((s) => ({
      composerDraft: s.composerDraft ? `${s.composerDraft}\n${snippet}` : snippet,
    })),
  addComposerAttachment: (att) =>
    set((s) => {
      const id = att.id || `att_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
      const isDuplicate =
        att.kind === "file" || att.kind === "folder" || att.kind === "changes"
          ? s.composerAttachments.some((x) => x.kind === att.kind && x.path === att.path)
          : false;
      if (isDuplicate) return s;
      return { composerAttachments: [...s.composerAttachments, { ...att, id }] };
    }),
  removeComposerAttachment: (id) =>
    set((s) => ({
      composerAttachments: s.composerAttachments.filter((a) => a.id !== id),
    })),
  clearComposerAttachments: () => set({ composerAttachments: [] }),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setActiveRunId: (runId) =>
    set((s) => ({ snapshot: { ...s.snapshot, active_run_id: runId } })),
  setConnectionState: (connectionState) => set({ connectionState }),
  setToken: (token) => set({ token }),
  setLastError: (lastError) => set({ lastError }),

  recordWindowError: (msg) =>
    set((s) => ({ windowErrors: [...s.windowErrors.slice(-49), msg] })),
  recordConsoleError: (msg) =>
    set((s) => ({ consoleErrors: [...s.consoleErrors.slice(-49), msg] })),

  applyServerMessage: (msg) => {
    if (msg.type === "state.snapshot") {
      set({
        snapshot: msg.payload as unknown as UIStateSnapshot,
        lastError: null,
      });
      return;
    }
    if (msg.type === "state.patch") {
      const runId = String(msg.payload.run_id ?? "");
      const runData = msg.payload.run as unknown as RunView | undefined;
      if (!runId || !runData) return;
      set((s) => {
        const nextThreads = { ...s.snapshot.threads };
        const thread = nextThreads[runData.thread_id];
        if (thread && runData.user_prompt && (thread.title === "New Session" || thread.title === "Session")) {
          nextThreads[runData.thread_id] = {
            ...thread,
            title: runData.user_prompt.length > 44 ? `${runData.user_prompt.slice(0, 44)}...` : runData.user_prompt,
          };
        }
        return {
          snapshot: {
            ...s.snapshot,
            seq: msg.seq,
            active_run_id: s.snapshot.active_run_id || runId,
            threads: nextThreads,
            runs: {
              ...s.snapshot.runs,
              [runId]: runData,
            },
          },
        };
      });
      return;
    }
    if (msg.type === "error") {
      set({ lastError: String(msg.payload.message ?? "server error") });
    }
  },

  applyFixtureJsonl: (jsonlText) => {
    const next: UIStateSnapshot = structuredClone(EMPTY_SNAPSHOT);
    for (const line of jsonlText.split("\n")) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      reduceFixtureEvent(next, JSON.parse(trimmed) as Record<string, unknown>);
    }
    set({ snapshot: next, connectionState: "fixture", lastError: null });
  },

  executeDebugAction: (action) => {
    const kind = String(action.type ?? "");
    if (kind === "select_panel") {
      const panel = String(action.panel ?? "timeline") as PanelKind;
      set({ activePanel: panel });
    } else if (kind === "open_settings") {
      set({ settingsOpen: Boolean(action.open ?? true) });
    } else if (kind === "select_run") {
      const runId = String(action.run_id ?? "");
      set((s) => ({ snapshot: { ...s.snapshot, active_run_id: runId } }));
    } else if (kind === "load_fixture" && typeof action.jsonl === "string") {
      get().applyFixtureJsonl(action.jsonl);
    }
    const cur = get();
    return {
      active_panel: cur.activePanel,
      settings_open: cur.settingsOpen,
      active_run_id: cur.snapshot.active_run_id,
      client_seq: cur.snapshot.seq,
      run_count: Object.keys(cur.snapshot.runs).length,
      thread_count: Object.keys(cur.snapshot.threads).length,
    };
  },

  reset: () =>
    set({
      snapshot: structuredClone(EMPTY_SNAPSHOT),
      activePanel: "timeline",
      selectedFilePath: "",
      composerDraft: "",
      composerAttachments: [],
      settingsOpen: false,
      connectionState: "disconnected",
      token: "",
      lastError: null,
      windowErrors: [],
      consoleErrors: [],
    }),
}));
