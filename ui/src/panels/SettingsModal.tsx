import { useEffect, useState } from "react";
import { LOCALES, getLocale, setLocale, t } from "../i18n";
import { ContextWindowPresets } from "./QuickModelBar";
import {
  BookOpen,
  CheckCircle2,
  FileJson,
  Palette,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings,
  Shield,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import type {
  ApiSurface,
  MCPServerView,
  PolicySettingsView,
  ReasoningEffort,
  SettingsView,
} from "../generated/protocol";
import {
  DEFAULT_APPEARANCE,
  DENSITY_SCALE,
  READ_WIDTH_MAP,
  THEME_PRESETS,
  type AppearanceConfig,
  type FontDensity,
  type ReadWidthPreset,
} from "../theme/presets";

type SettingsTab = "provider" | "mcp" | "skills" | "policy" | "appearance";

interface Props {
  open: boolean;
  settings: SettingsView;
  appearance: AppearanceConfig;
  onUpdateAppearance: (next: AppearanceConfig) => void;
  onClose: () => void;
  onTestProvider: (payload: { base_url: string; api_surface: ApiSurface; api_key?: string }) => void;
  onSaveProvider: (payload: {
    base_url: string;
    model: string;
    api_surface: ApiSurface;
    reasoning_effort: ReasoningEffort;
    custom_system_prompt: string;
    api_key?: string;
  }) => void;
  onUpsertMcp: (server: Partial<MCPServerView>) => void;
  onDeleteMcp: (name: string) => void;
  onTestMcp: (name: string) => void;
  onImportMcpJson: (rawJson: string) => void;
  onAddSkillPath: (path: string) => void;
  onRemoveSkillPath: (path: string) => void;
  onToggleSkill: (name: string, patch: { enabled?: boolean; preload?: boolean }) => void;
  onUpdatePolicy: (policy: PolicySettingsView) => void;
}

const ACCENT_SWATCHES = ["#d97757", "#4f8ff7", "#3fb984", "#c084fc", "#e5a93c", "#f43f5e"];

export function SettingsModal({
  open,
  settings,
  appearance,
  onUpdateAppearance,
  onClose,
  onTestProvider,
  onSaveProvider,
  onUpsertMcp,
  onDeleteMcp,
  onTestMcp,
  onImportMcpJson,
  onAddSkillPath,
  onRemoveSkillPath,
  onToggleSkill,
  onUpdatePolicy,
}: Props) {
  const locale = getLocale();
  const [tab, setTab] = useState<SettingsTab>("provider");
  const p = settings.provider;

  // Provider state
  const [baseUrl, setBaseUrl] = useState(p.base_url);
  const [model, setModel] = useState(p.model);
  const [apiSurface, setApiSurface] = useState<ApiSurface>(p.api_surface);
  const [reasoning, setReasoning] = useState<ReasoningEffort>(p.reasoning_effort);
  const [apiKey, setApiKey] = useState("");
  const [customPrompt, setCustomPrompt] = useState(settings.custom_system_prompt);

  // MCP state
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"stdio" | "sse" | "streamableHttp">("stdio");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgs, setMcpArgs] = useState("");
  const [mcpUrl, setMcpUrl] = useState("");
  const [showMcpImport, setShowMcpImport] = useState(false);
  const [mcpImportText, setMcpImportText] = useState("");

  // Skills state
  const [skillPathDraft, setSkillPathDraft] = useState("");

  // Policy state
  const [policyDraft, setPolicyDraft] = useState<PolicySettingsView>(settings.policy);
  const [askToolsStr, setAskToolsStr] = useState(settings.policy.ask_tools.join(", "));
  const [denyToolsStr, setDenyToolsStr] = useState(settings.policy.deny_tools.join(", "));

  // Appearance JSON override state
  const [tokenJsonDraft, setTokenJsonDraft] = useState("");
  const [tokenJsonErr, setTokenJsonErr] = useState("");

  useEffect(() => {
    setBaseUrl(p.base_url);
    setModel(p.model);
    setApiSurface(p.api_surface);
    setReasoning(p.reasoning_effort);
    setCustomPrompt(settings.custom_system_prompt);
    setPolicyDraft(settings.policy);
    setAskToolsStr(settings.policy.ask_tools.join(", "));
    setDenyToolsStr(settings.policy.deny_tools.join(", "));
  }, [p.base_url, p.model, p.api_surface, p.reasoning_effort, settings.custom_system_prompt, settings.policy, open]);

  useEffect(() => {
    if (open) {
      setTokenJsonDraft(JSON.stringify(appearance.tokenOverrides, null, 2));
      setTokenJsonErr("");
    }
  }, [open, appearance.tokenOverrides]);

  if (!open) return null;

  const models = Array.from(new Set([model, ...p.available_models].filter(Boolean)));

  const handleAddMcp = () => {
    const cleanName = mcpName.trim();
    if (!cleanName) return;
    onUpsertMcp({
      name: cleanName,
      transport: mcpTransport,
      command: mcpCommand.trim(),
      args: mcpArgs.trim() ? mcpArgs.trim().split(/\s+/) : [],
      url: mcpUrl.trim(),
      enabled: true,
      tool_timeout: 30,
    });
    setMcpName("");
    setMcpCommand("");
    setMcpArgs("");
    setMcpUrl("");
  };

  const applyTokenOverrides = () => {
    try {
      const parsed = JSON.parse(tokenJsonDraft || "{}") as Record<string, string>;
      onUpdateAppearance({ ...appearance, tokenOverrides: parsed });
      setTokenJsonErr("");
    } catch (err) {
      setTokenJsonErr(err instanceof Error ? err.message : String(err));
    }
  };

  const tabs: { id: SettingsTab; label: string; icon: React.ReactNode }[] = [
    { id: "provider", label: t("Provider"), icon: <Settings className="h-3.5 w-3.5" /> },
    { id: "mcp", label: `MCP (${settings.mcp_servers.length})`, icon: <Plug className="h-3.5 w-3.5" /> },
    { id: "skills", label: `${t("Skills")} (${settings.skills.length})`, icon: <BookOpen className="h-3.5 w-3.5" /> },
    { id: "policy", label: t("Policy"), icon: <Shield className="h-3.5 w-3.5" /> },
    { id: "appearance", label: t("Appearance & Theme"), icon: <Palette className="h-3.5 w-3.5" /> },
  ];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs">
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-line bg-surface p-5 shadow-2xl">
        <div className="flex items-center justify-between border-b border-line pb-3">
          <div className="flex items-center gap-2">
            <Settings className="h-4 w-4 text-accent" />
            <span className="text-base font-semibold text-ink">{t("Provider & Harness Settings")}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-3 flex flex-wrap gap-1.5 border-b border-line pb-3 text-xs sm:text-sm">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-medium transition ${
                tab === t.id
                  ? "bg-accent text-accent-ink"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              {t.icon} {t.label}
            </button>
          ))}
        </div>

        {/* TAB 1: PROVIDER & GLOBAL INSTRUCTIONS */}
        {tab === "provider" && (
          <>
            <div className="mt-4 space-y-4 text-sm">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("OpenAI-Compatible Base URL")}</label>
                <div className="flex gap-2">
                  <input
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder={t("http://127.0.0.1:8765/v1")}
                    className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      onTestProvider({
                        base_url: baseUrl.trim(),
                        api_surface: apiSurface,
                        api_key: apiKey.trim() || undefined,
                      })
                    }
                    className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong bg-surface-hover px-3 py-2 text-sm font-medium text-ink hover:opacity-90"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    {t("Test / Models")}
                  </button>
                </div>
                <div className="flex items-center gap-1.5 pt-0.5 text-xs">
                  {p.healthy ? (
                    <span className="flex items-center gap-1 text-ok">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      Online ({p.available_models.length} models advertised)
                    </span>
                  ) : (
                    <span className="flex items-center gap-1 text-warn">
                      <XCircle className="h-3.5 w-3.5" />
                      {p.last_error || "Not verified yet — click Test / Models"}
                    </span>
                  )}
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Model")}</label>
                {p.available_models.length > 0 ? (
                  <select
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                  >
                    {models.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={model}
                    onChange={(e) => setModel(e.target.value)}
                    className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                  />
                )}
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="font-medium text-ink-secondary">{t("API Surface")}</label>
                  <select
                    value={apiSurface}
                    onChange={(e) => setApiSurface(e.target.value as ApiSurface)}
                    className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                  >
                    <option value="responses">{t("Responses API (/responses)")}</option>
                    <option value="chat">{t("Chat Completions (/chat/completions)")}</option>
                  </select>
                </div>

                <div className="space-y-1.5">
                  <label className="font-medium text-ink-secondary">{t("Reasoning Effort")}</label>
                  <select
                    value={reasoning}
                    onChange={(e) => setReasoning(e.target.value as ReasoningEffort)}
                    className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                  >
                    <option value="off">{t("off (wire: none)")}</option>
                    <option value="minimal">{t("minimal")}</option>
                    <option value="low">{t("low")}</option>
                    <option value="medium">{t("medium")}</option>
                    <option value="high">{t("high")}</option>
                    <option value="xhigh">{t("xhigh")}</option>
                  </select>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("API Key")} <span className="text-ink-muted">(optional for local CodeBuddy proxy)</span>
                </label>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={t("Leave blank if using local proxy without auth")}
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Global Custom System Instructions")} <span className="text-ink-muted">(injected into Block 0)</span>
                </label>
                <textarea
                  rows={3}
                  value={customPrompt}
                  onChange={(e) => setCustomPrompt(e.target.value)}
                  placeholder={t("e.g. Always respond in concise Chinese. Verify code changes with tests before concluding.")}
                  className="w-full rounded-lg border border-line-strong bg-canvas p-2.5 text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="mt-5 flex justify-end gap-2 border-t border-line pt-3">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-line-strong px-4 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
              >
                {t("Cancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  onSaveProvider({
                    base_url: baseUrl.trim(),
                    model: model.trim(),
                    api_surface: apiSurface,
                    reasoning_effort: reasoning,
                    custom_system_prompt: customPrompt,
                    api_key: apiKey.trim() || undefined,
                  });
                  onClose();
                }}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Save & Apply")}
              </button>
            </div>
          </>
        )}

        {/* TAB 2: MCP SERVERS */}
        {tab === "mcp" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="flex items-center justify-between">
              <p className="text-xs text-ink-muted">
                MCP tools use lazy discovery (`discover_dynamic_tools` -&gt; `call_dynamic_tool`) so
                initial prompt context stays tiny.
              </p>
              <button
                type="button"
                onClick={() => setShowMcpImport((v) => !v)}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong bg-canvas px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
              >
                <FileJson className="h-3.5 w-3.5 text-accent" /> {t("Import mcp.json")}
              </button>
            </div>

            {showMcpImport && (
              <div className="space-y-2 rounded-xl border border-accent/40 bg-canvas p-3">
                <div className="text-xs font-medium text-ink">
                  {t("Paste Claude Desktop / Cursor / CodeBuddy `mcp.json`:")}
                </div>
                <textarea
                  rows={5}
                  value={mcpImportText}
                  onChange={(e) => setMcpImportText(e.target.value)}
                  placeholder='{"mcpServers": {"trace": {"command": "python", "args": ["-m", "trace_mcp"]}}}'
                  className="w-full rounded-lg border border-line-strong bg-codebg p-2.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setShowMcpImport(false)}
                    className="rounded-lg border border-line px-3 py-1 text-xs text-ink-secondary"
                  >
                    {t("Cancel")}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (!mcpImportText.trim()) return;
                      onImportMcpJson(mcpImportText);
                      setMcpImportText("");
                      setShowMcpImport(false);
                    }}
                    className="rounded-lg bg-accent px-3 py-1 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
                  >
                    {t("Import & Connect")}
                  </button>
                </div>
              </div>
            )}

            {/* Existing MCP Servers */}
            <div className="space-y-2">
              {settings.mcp_servers.length === 0 ? (
                <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
                  {t("No MCP servers configured yet. Add one below or click Import mcp.json.")}
                </div>
              ) : (
                settings.mcp_servers.map((srv) => (
                  <div
                    key={srv.name}
                    className="rounded-xl border border-line bg-canvas p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold text-ink">{srv.name}</span>
                        <span className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-ink-muted">
                          {srv.transport}
                        </span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            srv.health === "online"
                              ? "bg-ok/20 text-ok"
                              : srv.health === "error"
                              ? "bg-bad/20 text-bad"
                              : "bg-codebg text-ink-muted"
                          }`}
                        >
                          {srv.health} ({srv.tool_count} tools)
                        </span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onTestMcp(srv.name)}
                          className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        >
                          {t("Reconnect")}
                        </button>
                        <button
                          type="button"
                          onClick={() => onUpsertMcp({ ...srv, enabled: !srv.enabled })}
                          className="rounded-md border border-line px-2 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        >
                          {srv.enabled ? "Disable" : "Enable"}
                        </button>
                        <button
                          type="button"
                          onClick={() => onDeleteMcp(srv.name)}
                          className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                    <div className="mt-1 truncate font-mono text-[11px] text-ink-muted">
                      {srv.transport === "stdio"
                        ? `${srv.command} ${srv.args.join(" ")}`
                        : srv.url}
                    </div>
                    {srv.error && <div className="mt-1 text-bad">{srv.error}</div>}
                    {srv.tools.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1">
                        {srv.tools.slice(0, 12).map((t) => (
                          <span
                            key={t}
                            className="rounded bg-codebg px-1.5 py-0.5 font-mono text-[10px] text-accent"
                          >
                            {t}
                          </span>
                        ))}
                        {srv.tools.length > 12 && (
                          <span className="text-[10px] text-ink-muted">
                            +{srv.tools.length - 12} more
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                ))
              )}
            </div>

            {/* Add new MCP server form */}
            <div className="space-y-2.5 rounded-xl border border-line bg-canvas p-3.5 text-xs">
              <div className="font-semibold text-ink">{t("Add MCP Server")}</div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  value={mcpName}
                  onChange={(e) => setMcpName(e.target.value)}
                  placeholder={t("Server name (e.g. trace)")}
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                />
                <select
                  value={mcpTransport}
                  onChange={(e) =>
                    setMcpTransport(e.target.value as "stdio" | "sse" | "streamableHttp")
                  }
                  className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none"
                >
                  <option value="stdio">{t("stdio (local process)")}</option>
                  <option value="streamableHttp">{t("streamableHttp (URL)")}</option>
                  <option value="sse">{t("sse (URL)")}</option>
                </select>
              </div>
              {mcpTransport === "stdio" ? (
                <div className="grid grid-cols-2 gap-2">
                  <input
                    value={mcpCommand}
                    onChange={(e) => setMcpCommand(e.target.value)}
                    placeholder={t("Command (e.g. python / npx)")}
                    className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                  />
                  <input
                    value={mcpArgs}
                    onChange={(e) => setMcpArgs(e.target.value)}
                    placeholder={t("Args space-separated")}
                    className="rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                  />
                </div>
              ) : (
                <input
                  value={mcpUrl}
                  onChange={(e) => setMcpUrl(e.target.value)}
                  placeholder={t("http://127.0.0.1:8083/mcp")}
                  className="w-full rounded-lg border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-ink focus:border-accent focus:outline-none"
                />
              )}
              <button
                type="button"
                onClick={handleAddMcp}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover"
              >
                <Plus className="h-3.5 w-3.5" /> {t("Add & Connect Server")}
              </button>
            </div>
          </div>
        )}

        {/* TAB 3: SKILLS */}
        {tab === "skills" && (
          <div className="mt-4 space-y-4 text-sm">
            <p className="text-xs text-ink-muted">
              Point to any directory containing `SKILL.md` files (e.g. `C:\Users\...\skills`).
              Enabled skills are searchable via `search_skills`/`load_skill`; Preloaded skills are
              pinned directly into Block 0.
            </p>

            <div className="flex gap-2">
              <input
                value={skillPathDraft}
                onChange={(e) => setSkillPathDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && skillPathDraft.trim()) {
                    onAddSkillPath(skillPathDraft.trim());
                    setSkillPathDraft("");
                  }
                }}
                placeholder={t("Folder or SKILL.md path (e.g. ~/.cursor/skills)")}
                className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
              <button
                type="button"
                onClick={() => {
                  if (!skillPathDraft.trim()) return;
                  onAddSkillPath(skillPathDraft.trim());
                  setSkillPathDraft("");
                }}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-accent-ink hover:bg-accent-hover"
              >
                <Plus className="h-3.5 w-3.5" /> {t("Add Path")}
              </button>
            </div>

            {settings.skill_paths.length > 0 && (
              <div className="space-y-1">
                <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                  Registered Directories ({settings.skill_paths.length})
                </div>
                {settings.skill_paths.map((sp) => (
                  <div
                    key={sp}
                    className="flex items-center justify-between rounded-lg border border-line bg-canvas px-3 py-1.5 font-mono text-xs text-ink-secondary"
                  >
                    <span className="truncate">{sp}</span>
                    <button
                      type="button"
                      onClick={() => onRemoveSkillPath(sp)}
                      className="ml-2 rounded p-1 text-ink-muted hover:text-bad"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-2">
              <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Discovered Skills ({settings.skills.length})
              </div>
              {settings.skills.length === 0 ? (
                <div className="rounded-xl border border-dashed border-line-strong p-5 text-center text-xs text-ink-muted">
                  {t("No skills discovered yet. Add a folder containing `SKILL.md` above.")}
                </div>
              ) : (
                settings.skills.map((sk) => (
                  <div
                    key={sk.name}
                    className="flex items-start justify-between gap-3 rounded-xl border border-line bg-canvas p-3 text-xs"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="font-mono text-sm font-semibold text-ink">{sk.name}</div>
                      {sk.description && (
                        <div className="line-clamp-2 text-ink-secondary">{sk.description}</div>
                      )}
                      <div className="truncate font-mono text-[10px] text-ink-muted">{sk.path}</div>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1.5">
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                        <input
                          type="checkbox"
                          checked={sk.enabled}
                          onChange={(e) => onToggleSkill(sk.name, { enabled: e.target.checked })}
                        />
                        {t("Enabled")}
                      </label>
                      <label className="inline-flex cursor-pointer items-center gap-1.5 text-ink-secondary">
                        <input
                          type="checkbox"
                          checked={sk.preload}
                          disabled={!sk.enabled}
                          onChange={(e) => onToggleSkill(sk.name, { preload: e.target.checked })}
                        />
                        {t("Preload")}
                      </label>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {/* TAB 4: POLICY & BUDGETS */}
        {tab === "policy" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Shell Execution Policy")}</label>
                <select
                  value={policyDraft.default_exec_policy}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      default_exec_policy: e.target.value as "allow" | "ask" | "deny",
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  <option value="allow">{t("Allow automatically")}</option>
                  <option value="ask">{t("Ask human approval (HITL)")}</option>
                  <option value="deny">{t("Deny all shell commands")}</option>
                </select>
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Max Turns per Run (0 = unlimited)")}
                </label>
                <input
                  type="number"
                  min={0}
                  value={policyDraft.max_turns}
                  onChange={(e) => {
                    const n = Number(e.target.value);
                    setPolicyDraft({
                      ...policyDraft,
                      max_turns: Number.isNaN(n) ? 0 : Math.max(0, n),
                    });
                  }}
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Context Window (Tokens)")}</label>
                <input
                  type="number"
                  min={4000}
                  step={4000}
                  value={policyDraft.context_window_tokens}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      context_window_tokens: Number(e.target.value) || 128000,
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
                <ContextWindowPresets value={policyDraft.context_window_tokens} onSelect={(tokens) =>
                  setPolicyDraft({ ...policyDraft, context_window_tokens: tokens })
                } />
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">
                  {t("Image Retention Window (Turns)")}
                </label>
                <input
                  type="number"
                  min={0}
                  value={policyDraft.media_retention_turns}
                  onChange={(e) =>
                    setPolicyDraft({
                      ...policyDraft,
                      media_retention_turns: Math.max(0, Number(e.target.value) || 0),
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-sm text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-ink-secondary">
                {t("Require Approval Tools (comma-separated patterns)")}
              </label>
              <input
                value={askToolsStr}
                onChange={(e) => setAskToolsStr(e.target.value)}
                placeholder={t("e.g. delete, exec, mcp_*")}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <label className="font-medium text-ink-secondary">
                {t("Denied Tools (comma-separated patterns)")}
              </label>
              <input
                value={denyToolsStr}
                onChange={(e) => setDenyToolsStr(e.target.value)}
                placeholder={t("e.g. delete")}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-sm text-ink-secondary">
              <input
                type="checkbox"
                checked={policyDraft.redact_secrets}
                onChange={(e) =>
                  setPolicyDraft({ ...policyDraft, redact_secrets: e.target.checked })
                }
              />
              {t("Enable bidirectional secret & high-entropy token redaction")}
            </label>

            <div className="space-y-2 rounded-xl border border-line bg-canvas p-3.5">
              <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                {t("NanoTask Self-Iteration Mode (Opt-In)")}
              </div>
              <label className="flex cursor-pointer items-start gap-2.5 text-sm text-ink">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={Boolean(policyDraft.self_dev_enabled)}
                  onChange={(e) =>
                    setPolicyDraft({ ...policyDraft, self_dev_enabled: e.target.checked })
                  }
                />
                <span>
                  <span className="font-medium">{t("Enable NanoTask Self-Dev Tools")}</span>
                  <span className="block text-xs text-ink-muted">
                    Off by default. Turn on when developing NanoTask itself to load Canary boot
                    verification, cross-platform mypy/codegen gates, and{" "}
                    <code className="font-mono">selfdev_reload</code>. Universal{" "}
                    <code className="font-mono">{t("worktree")}</code> {t("remains available in any Git repo.")}
                  </span>
                </span>
              </label>

              {policyDraft.self_dev_enabled && (
                <label className="ml-6 flex cursor-pointer items-center gap-2 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={policyDraft.self_dev_require_approval !== false}
                    onChange={(e) =>
                      setPolicyDraft({
                        ...policyDraft,
                        self_dev_require_approval: e.target.checked,
                      })
                    }
                  />
                  {t("Require human approval before executing supervised hot-reload")}
                </label>
              )}
            </div>

            <div className="flex justify-end gap-2 border-t border-line pt-3">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-line-strong px-4 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
              >
                {t("Cancel")}
              </button>
              <button
                type="button"
                onClick={() => {
                  onUpdatePolicy({
                    ...policyDraft,
                    ask_tools: askToolsStr
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                    deny_tools: denyToolsStr
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  });
                  onClose();
                }}
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Save Policy")}
              </button>
            </div>
          </div>
        )}

        {/* TAB 5: APPEARANCE & EXTENSIBLE THEME */}
        {tab === "appearance" && (
          <div className="mt-4 space-y-4 text-sm">
            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">{t("Language")}</label>
              <select
                value={locale}
                onChange={(e) => setLocale(e.target.value as typeof locale)}
                className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
              >
                {LOCALES.map((loc) => (
                  <option key={loc.id} value={loc.id}>
                    {loc.label}
                  </option>
                ))}
              </select>
              <p className="text-xs text-ink-muted">{t("Select interface language. Takes effect immediately.")}</p>
            </div>
            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">
                {t("Theme Preset (Extensible Token Registry)")}
              </label>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {Object.values(THEME_PRESETS).map((preset) => {
                  const selected = appearance.presetId === preset.id;
                  return (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() =>
                        onUpdateAppearance({ ...appearance, presetId: preset.id, customAccent: "" })
                      }
                      className={`flex items-center justify-between rounded-xl border px-3 py-2.5 text-left transition ${
                        selected
                          ? "border-accent bg-accent-soft text-ink"
                          : "border-line bg-canvas text-ink-secondary hover:bg-surface-hover"
                      }`}
                    >
                      <span className="font-medium">{preset.label}</span>
                      <span className="flex items-center gap-1">
                        <span
                          className="h-3.5 w-3.5 rounded-full border border-black/20"
                          style={{ background: preset.tokens.bgCanvas }}
                        />
                        <span
                          className="h-3.5 w-3.5 rounded-full border border-black/20"
                          style={{ background: preset.tokens.accent }}
                        />
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="space-y-2">
              <label className="font-medium text-ink-secondary">{t("Accent Color Override")}</label>
              <div className="flex flex-wrap items-center gap-2">
                {ACCENT_SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    title={hex}
                    onClick={() => onUpdateAppearance({ ...appearance, customAccent: hex })}
                    className={`h-7 w-7 rounded-full border-2 transition ${
                      appearance.customAccent === hex ? "scale-110 border-ink" : "border-transparent"
                    }`}
                    style={{ backgroundColor: hex }}
                  />
                ))}
                <input
                  value={appearance.customAccent}
                  onChange={(e) => onUpdateAppearance({ ...appearance, customAccent: e.target.value })}
                  placeholder="#d97757"
                  className="w-28 rounded-lg border border-line-strong bg-canvas px-2.5 py-1 font-mono text-xs text-ink focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Font Size & Density")}</label>
                <select
                  value={appearance.density}
                  onChange={(e) =>
                    onUpdateAppearance({ ...appearance, density: e.target.value as FontDensity })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  {(Object.keys(DENSITY_SCALE) as FontDensity[]).map((k) => (
                    <option key={k} value={k}>
                      {DENSITY_SCALE[k].label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Reading Column Width")}</label>
                <select
                  value={appearance.readWidth}
                  onChange={(e) =>
                    onUpdateAppearance({
                      ...appearance,
                      readWidth: e.target.value as ReadWidthPreset,
                    })
                  }
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 text-sm text-ink focus:border-accent focus:outline-none"
                >
                  {(Object.keys(READ_WIDTH_MAP) as ReadWidthPreset[]).map((k) => (
                    <option key={k} value={k}>
                      {READ_WIDTH_MAP[k].label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Custom Sans Font Stack")}</label>
                <input
                  value={appearance.sansFont}
                  onChange={(e) => onUpdateAppearance({ ...appearance, sansFont: e.target.value })}
                  placeholder='e.g. "LXGW WenKai", Inter, sans-serif'
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
              <div className="space-y-1.5">
                <label className="font-medium text-ink-secondary">{t("Custom Mono Font Stack")}</label>
                <input
                  value={appearance.monoFont}
                  onChange={(e) => onUpdateAppearance({ ...appearance, monoFont: e.target.value })}
                  placeholder='e.g. "JetBrains Mono", Consolas'
                  className="w-full rounded-lg border border-line-strong bg-canvas px-3 py-2 font-mono text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="font-medium text-ink-secondary">
                  {t("Advanced Token Overrides (JSON)")}
                </label>
                <button
                  type="button"
                  onClick={applyTokenOverrides}
                  className="rounded-md bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent hover:opacity-90"
                >
                  {t("Apply JSON")}
                </button>
              </div>
              <textarea
                rows={3}
                value={tokenJsonDraft}
                onChange={(e) => setTokenJsonDraft(e.target.value)}
                placeholder='{"bgCanvas": "#18181b", "accent": "#10b981", "synKeyword": "#f472b6"}'
                className="w-full rounded-lg border border-line-strong bg-codebg p-2.5 font-mono text-xs text-ink focus:border-accent focus:outline-none"
              />
              {tokenJsonErr && <div className="text-xs text-bad">{tokenJsonErr}</div>}
            </div>

            <div className="flex items-center justify-between border-t border-line pt-3">
              <button
                type="button"
                onClick={() => onUpdateAppearance({ ...DEFAULT_APPEARANCE })}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line-strong px-3 py-1.5 text-xs text-ink-secondary hover:bg-surface-hover"
              >
                <RotateCcw className="h-3.5 w-3.5" /> {t("Reset Defaults")}
              </button>
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg bg-accent px-4 py-1.5 text-sm font-semibold text-accent-ink hover:bg-accent-hover"
              >
                {t("Done")}
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
