import { useCallback, useEffect, useRef, useState } from "react";
import {
  Columns3,
  FolderTree,
  Layers,
  Menu,
  MessageSquare,
  MessageSquarePlus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  RotateCcw,
  Search,
  Settings,
  Sparkles,
  Sun,
  Terminal as TerminalIcon,
  Trash2,
  X,
} from "lucide-react";
import { installDebugBridge } from "./debug/bridge";
import { ApprovalBanner } from "./panels/ApprovalBanner";
import { ArtifactPanel } from "./panels/ArtifactPanel";
import { AuthGate } from "./panels/AuthGate";
import { ContextMeter } from "./panels/ContextMeter";
import { QuickModelBar } from "./panels/QuickModelBar";
import { DiffAuditPanel } from "./panels/DiffAuditPanel";
import { FileTreePanel } from "./panels/FileTreePanel";
import { FileViewerPanel } from "./panels/FileViewerPanel";
import { HostSwitcher } from "./panels/HostSwitcher";
import { MissionPanel } from "./panels/MissionBoard";
import { RestoreModal } from "./panels/RestoreModal";
import { SettingsModal } from "./panels/SettingsModal";
import { WorkspacePickerModal } from "./panels/WorkspacePickerModal";
import { SubagentPanel } from "./panels/SubagentPanel";
import { TerminalPanel } from "./panels/TerminalPanel";
import { TimelinePanel } from "./panels/TimelinePanel";
import { useAppStore, type PanelKind } from "./store/useAppStore";
import {
  THEME_PRESETS,
  applyAppearanceToDocument,
  loadAppearance,
  saveAppearance,
  type AppearanceConfig,
} from "./theme/presets";
import { NanoTaskWSClient } from "./transport/wsClient";
import { t } from "./i18n";

const STORAGE_TOKEN_KEY = "nanotask_v2_token";
const STORAGE_LAYOUT_KEY = "nanotask_v2_layout_mode";
const STORAGE_WIDTHS_KEY = "nanotask_v2_pane_widths";

const DEFAULT_LEFT_WIDTH = 280;
const MIN_LEFT_WIDTH = 200;
const MAX_LEFT_WIDTH = 520;
const DEFAULT_CHAT_WIDTH = 600;
const MIN_CHAT_WIDTH = 360;
const MIN_CENTER_WIDTH = 300;

interface PaneWidths {
  left: number;
  chat: number;
}

function readInitialWidths(): PaneWidths {
  try {
    const raw = window.localStorage.getItem(STORAGE_WIDTHS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<PaneWidths>;
      const left = typeof parsed.left === "number" ? parsed.left : DEFAULT_LEFT_WIDTH;
      const chat = typeof parsed.chat === "number" ? parsed.chat : DEFAULT_CHAT_WIDTH;
      return {
        left: Math.max(MIN_LEFT_WIDTH, Math.min(MAX_LEFT_WIDTH, left)),
        chat: Math.max(MIN_CHAT_WIDTH, chat),
      };
    }
  } catch {
    // ignore
  }
  const initialChat =
    typeof window !== "undefined"
      ? Math.max(DEFAULT_CHAT_WIDTH, Math.min(760, Math.round(window.innerWidth * 0.4)))
      : DEFAULT_CHAT_WIDTH;
  return { left: DEFAULT_LEFT_WIDTH, chat: initialChat };
}

function readInitialToken(): string {
  const fromUrl = new URLSearchParams(window.location.search).get("token")?.trim() ?? "";
  if (fromUrl) {
    try {
      window.localStorage.setItem(STORAGE_TOKEN_KEY, fromUrl);
    } catch {
      // ignore
    }
    return fromUrl;
  }
  try {
    return window.localStorage.getItem(STORAGE_TOKEN_KEY)?.trim() ?? "";
  } catch {
    return "";
  }
}

function readInitialLayout(): "ide" | "chat" {
  try {
    const saved = window.localStorage.getItem(STORAGE_LAYOUT_KEY);
    if (saved === "ide" || saved === "chat") return saved;
  } catch {
    // ignore
  }
  return typeof window !== "undefined" && window.innerWidth >= 1280 ? "ide" : "chat";
}

export function App() {
  const snapshot = useAppStore((s) => s.snapshot);
  const activePanel = useAppStore((s) => s.activePanel);
  const selectedFilePath = useAppStore((s) => s.selectedFilePath);
  const settingsOpen = useAppStore((s) => s.settingsOpen);
  const connectionState = useAppStore((s) => s.connectionState);
  const token = useAppStore((s) => s.token);
  const lastError = useAppStore((s) => s.lastError);

  const setActivePanel = useAppStore((s) => s.setActivePanel);
  const setSelectedFilePath = useAppStore((s) => s.setSelectedFilePath);
  const [selectedFileHost, setSelectedFileHost] = useState("");
  const setComposerDraft = useAppStore((s) => s.setComposerDraft);
  const appendComposerDraft = useAppStore((s) => s.appendComposerDraft);
  const addComposerAttachment = useAppStore((s) => s.addComposerAttachment);
  const setSettingsOpen = useAppStore((s) => s.setSettingsOpen);
  const setActiveRunId = useAppStore((s) => s.setActiveRunId);

  const [appearance, setAppearance] = useState<AppearanceConfig>(() => loadAppearance());
  const [layoutMode, setLayoutMode] = useState<"ide" | "chat">(readInitialLayout);
  const [isWideScreen, setIsWideScreen] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth >= 1280 : false
  );
  const [sidebarTab, setSidebarTab] = useState<"sessions" | "files">("files");
  const [leftOpen, setLeftOpen] = useState(true);
  const [paneWidths, setPaneWidths] = useState<PaneWidths>(readInitialWidths);
  const [draggingPane, setDraggingPane] = useState<"left" | "chat" | null>(null);
  const [mobileLeftDrawer, setMobileLeftDrawer] = useState(false);
  const [workspacePicker, setWorkspacePicker] = useState<{ hostId: string; path: string } | null>(null);
  const [workspaceRefreshNonce, setWorkspaceRefreshNonce] = useState(0);
  const [restoreTarget, setRestoreTarget] = useState<{
    runId: string;
    snapshotId: string;
    prompt: string;
  } | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [readOnlyMode, setReadOnlyMode] = useState(false);
  const [sessionFilter, setSessionFilter] = useState("");
  const [renamingThreadId, setRenamingThreadId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [bottomTerminalOpen, setBottomTerminalOpen] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem("nanotask.termOpen");
      if (saved === "0") return false;
      if (saved === "1") return true;
    } catch {
      // ignore
    }
    return true;
  });
  const toggleBottomTerminal = useCallback(() => {
    setBottomTerminalOpen((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("nanotask.termOpen", next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  }, []);
  const [bottomTerminalMax, setBottomTerminalMax] = useState(false);
  const [bottomTerminalHeight, setBottomTerminalHeight] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem("nanotask.termHeight"));
      if (saved >= 150 && saved <= 700) return saved;
    } catch {
      // ignore
    }
    return 260;
  });
  const [draggingTerminal, setDraggingTerminal] = useState(false);
  const [runningTerminalsCount, setRunningTerminalsCount] = useState(0);
  const [isSupervised, setIsSupervised] = useState(false);
  const [reloadingSelf, setReloadingSelf] = useState(false);

  const clientRef = useRef<NanoTaskWSClient | null>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_WIDTHS_KEY, JSON.stringify(paneWidths));
    } catch {
      // ignore
    }
  }, [paneWidths]);

  const startResize = useCallback(
    (pane: "left" | "chat", startEvent: React.PointerEvent<HTMLDivElement>) => {
      startEvent.preventDefault();
      const startX = startEvent.clientX;
      const initialLeft = paneWidths.left;
      const initialChat = paneWidths.chat;
      setDraggingPane(pane);
      document.body.style.userSelect = "none";
      document.body.style.cursor = "col-resize";

      const onMove = (ev: PointerEvent) => {
        const dx = ev.clientX - startX;
        const vw = window.innerWidth;
        if (pane === "left") {
          const maxAllowed = Math.min(
            MAX_LEFT_WIDTH,
            vw - (effectiveIdeSplitRef.current ? initialChat : 0) - MIN_CENTER_WIDTH
          );
          const next = Math.max(MIN_LEFT_WIDTH, Math.min(maxAllowed, initialLeft + dx));
          setPaneWidths((prev) => ({ ...prev, left: Math.round(next) }));
        } else {
          const leftUsed = leftOpenRef.current ? initialLeft : 0;
          const maxAllowed = Math.max(MIN_CHAT_WIDTH, vw - leftUsed - MIN_CENTER_WIDTH);
          const next = Math.max(MIN_CHAT_WIDTH, Math.min(maxAllowed, initialChat - dx));
          setPaneWidths((prev) => ({ ...prev, chat: Math.round(next) }));
        }
      };

      const onUp = () => {
        setDraggingPane(null);
        document.body.style.userSelect = "";
        document.body.style.cursor = "";
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    },
    [paneWidths.left, paneWidths.chat]
  );

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "`") {
        e.preventDefault();
        toggleBottomTerminal();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [toggleBottomTerminal]);

  useEffect(() => {
    if (!draggingTerminal) return;
    const onMove = (e: PointerEvent) => {
      const next = Math.round(
        Math.max(150, Math.min(window.innerHeight * 0.7, window.innerHeight - e.clientY))
      );
      setBottomTerminalHeight(next);
      try {
        window.localStorage.setItem("nanotask.termHeight", String(next));
      } catch {
        // ignore
      }
    };
    const onUp = () => setDraggingTerminal(false);
    document.body.style.cursor = "row-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
    };
  }, [draggingTerminal]);

  const leftOpenRef = useRef(leftOpen);
  leftOpenRef.current = leftOpen;
  const effectiveIdeSplitRef = useRef(false);

  useEffect(() => {
    const onResize = () => setIsWideScreen(window.innerWidth >= 1280);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useEffect(() => {
    applyAppearanceToDocument(appearance);
    saveAppearance(appearance);
  }, [appearance]);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_LAYOUT_KEY, layoutMode);
    } catch {
      // ignore
    }
  }, [layoutMode]);

  // Refresh workspace tree & diff automatically when runs progress or finish
  const latestRunStatus = snapshot.active_run_id
    ? snapshot.runs[snapshot.active_run_id]?.status
    : "";
  const latestArtifactCount = snapshot.active_run_id
    ? snapshot.runs[snapshot.active_run_id]?.artifacts.length ?? 0
    : 0;

  useEffect(() => {
    if (latestRunStatus === "completed" || latestArtifactCount > 0) {
      setWorkspaceRefreshNonce((n) => n + 1);
    }
  }, [latestRunStatus, latestArtifactCount]);

  const toggleQuickLightDark = () => {
    const cur = THEME_PRESETS[appearance.presetId] ?? THEME_PRESETS["warm-dark"];
    const nextId =
      cur.id === "warm-dark"
        ? "warm-light"
        : cur.id === "warm-light"
        ? "warm-dark"
        : cur.id === "slate-dark"
        ? "slate-light"
        : "slate-dark";
    setAppearance((prev) => ({ ...prev, presetId: nextId }));
  };

  const connectWithToken = useCallback(async (candidate: string) => {
    const headers: Record<string, string> = candidate
      ? { Authorization: `Bearer ${candidate}` }
      : {};
    const resp = await fetch("/api/debug/ui-state", { headers });
    if (resp.status === 401) {
      throw new Error("Server requires a session token (401 Unauthorized).");
    }
    if (!resp.ok) {
      throw new Error(`Server returned HTTP ${resp.status}`);
    }
    if (candidate) {
      try {
        window.localStorage.setItem(STORAGE_TOKEN_KEY, candidate);
      } catch {
        // ignore
      }
    }
    useAppStore.getState().setToken(candidate);
    clientRef.current?.close();
    const client = new NanoTaskWSClient(candidate);
    clientRef.current = client;
    client.connect();
    installDebugBridge(client);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const fixtureRun = params.get("fixture");
    const initialToken = readInitialToken();

    if (fixtureRun) {
      useAppStore.getState().setToken(initialToken);
      fetch(`/api/fixtures/${encodeURIComponent(fixtureRun)}`, {
        headers: initialToken ? { Authorization: `Bearer ${initialToken}` } : {},
      })
        .then((r) => r.text())
        .then((jsonl) => useAppStore.getState().applyFixtureJsonl(jsonl))
        .catch((err) => useAppStore.getState().recordConsoleError(String(err)));
      return installDebugBridge(null);
    }

    if (useAppStore.getState().connectionState === "fixture") {
      return installDebugBridge(null);
    }

    void connectWithToken(initialToken)
      .then(() =>
        fetch("/api/health")
          .then((r) => (r.ok ? r.json() : null))
          .then((h: { supervised?: boolean } | null) => {
            if (h && typeof h.supervised === "boolean") setIsSupervised(h.supervised);
          })
          .catch(() => {})
      )
      .catch((err) => {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes("401")) {
        useAppStore.getState().setLastError(msg);
        useAppStore.getState().setConnectionState("auth_required");
      } else {
        useAppStore.getState().setLastError(msg);
      }
    });

    return () => {
      clientRef.current?.close();
      clientRef.current = null;
    };
  }, [connectWithToken]);

  if (connectionState === "auth_required") {
    return <AuthGate initialToken={token} error={lastError} onConnect={connectWithToken} />;
  }

  const activeThread = snapshot.active_thread_id
    ? snapshot.threads[snapshot.active_thread_id] ?? null
    : null;
  const threadRuns = activeThread
    ? activeThread.run_ids
        .map((id) => snapshot.runs[id])
        .filter((r): r is NonNullable<typeof r> => Boolean(r))
    : snapshot.active_run_id && snapshot.runs[snapshot.active_run_id]
    ? [snapshot.runs[snapshot.active_run_id]]
    : [];
  const activeRun =
    (snapshot.active_run_id ? snapshot.runs[snapshot.active_run_id] ?? null : null) ||
    (threadRuns.length > 0 ? threadRuns[threadRuns.length - 1] : null);
  const threadList = Object.values(snapshot.threads);
  const activeHostObj =
    snapshot.hosts.find((h) => h.id === snapshot.active_host_id) ?? snapshot.hosts[0];
  const providerSettings = snapshot.settings.provider;
  const isDarkTheme = (THEME_PRESETS[appearance.presetId]?.colorScheme ?? "dark") === "dark";

  const send = (
    type: Parameters<NanoTaskWSClient["send"]>[0]["type"],
    payload: Record<string, unknown>
  ) => {
    clientRef.current?.send({ type, payload });
  };

  const setContextWindow = (tokens: number) => send("cmd.policy.update", { context_window_tokens: tokens });
  const quickControls = (placement: "above" | "below") => (
    <QuickModelBar
      provider={providerSettings}
      windowTokens={snapshot.settings.policy.context_window_tokens}
      occupancy={activeRun?.status === "running" ? activeRun.context.occupancy_pct : undefined}
      placement={placement}
      onProvider={(payload) => send("cmd.settings.update", payload)}
      onWindow={setContextWindow}
    />
  );

  const configureWorkspace = (hostId: string, workspace: string) => {
    send("cmd.host.configure", { host_id: hostId, workspace });
    // FileTreePanel reloads on the new workspace from the server snapshot.
  };

  const openFileInViewer = (path: string, host?: string) => {
    setSelectedFilePath(path);
    setSelectedFileHost(host ?? "");
    setActivePanel("files");
    setMobileLeftDrawer(false);
  };

  const effectiveIdeSplit = layoutMode === "ide" && isWideScreen;
  effectiveIdeSplitRef.current = effectiveIdeSplit;

  const handleReviewComment = (commentPrompt: string, sendNow: boolean) => {
    if (sendNow) {
      if (activeRun?.status === "running") {
        send("cmd.run.steer", { run_id: activeRun.run_id, text: commentPrompt });
      } else {
        send("cmd.run.start", {
          prompt: commentPrompt,
          host_id: snapshot.active_host_id,
          thread_id: snapshot.active_thread_id || undefined,
        });
      }
      if (!effectiveIdeSplit) setActivePanel("timeline");
      return;
    }
    appendComposerDraft(commentPrompt);
    if (!effectiveIdeSplit) setActivePanel("timeline");
  };

  const workbenchPanel: PanelKind =
    effectiveIdeSplit && activePanel === "timeline" ? "changes" : activePanel;

  const renderChatColumn = () => (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {activeRun && (activeRun.pending_approval || activeRun.human_request_reason) && (
        <div className="px-4 pt-3">
          <ApprovalBanner
            approval={activeRun.pending_approval}
            humanReason={activeRun.human_request_reason}
            onApprove={(callId) =>
              send("cmd.approval.decide", {
                run_id: activeRun.run_id,
                call_id: callId,
                approve: true,
              })
            }
            onReject={(reason) =>
              send("cmd.approval.decide", {
                run_id: activeRun.run_id,
                approve: false,
                reason,
              })
            }
            onHumanRespond={(text) =>
              send("cmd.human.respond", { run_id: activeRun.run_id, text })
            }
          />
        </div>
      )}
      <TimelinePanel
        runs={threadRuns}
        activeRun={activeRun}
        modelName={providerSettings.model}
        quickControls={quickControls("above")}
        activeHostId={snapshot.active_host_id}
        selectedFilePath={selectedFilePath}
        token={token}
        readOnlyMode={readOnlyMode}
        onToggleReadOnly={() => setReadOnlyMode((v) => !v)}
        onStartRun={(prompt, atts) =>
          send("cmd.run.start", {
            prompt,
            host_id: snapshot.active_host_id,
            thread_id: snapshot.active_thread_id || undefined,
            read_only: readOnlyMode,
            attachments: atts,
          })
        }
        onResume={(runId) => send("cmd.run.resume", { run_id: runId })}
        onSteer={(text) =>
          activeRun && send("cmd.run.steer", { run_id: activeRun.run_id, text })
        }
        onCancel={() =>
          activeRun && send("cmd.run.cancel", { run_id: activeRun.run_id })
        }
        onFork={() =>
          activeRun && send("cmd.run.fork", { run_id: activeRun.run_id })
        }
        onOpenFile={openFileInViewer}
        onOpenMission={() => setActivePanel("mission")}
        onRequestRestore={(runId, snapshotId, prompt) =>
          setRestoreTarget({ runId, snapshotId, prompt })
        }
      />
    </div>
  );

  const renderWorkbenchBody = (panel: PanelKind) => {
    if (panel === "timeline") {
      return renderChatColumn();
    }
    if (panel === "files") {
      return (
        <FileViewerPanel
          hostId={selectedFileHost || snapshot.active_host_id}
          filePath={selectedFilePath}
          token={token}
          onAttachRange={(att) => {
            addComposerAttachment(att);
            if (!effectiveIdeSplit) setActivePanel("timeline");
          }}
          onFileSaved={() => setWorkspaceRefreshNonce((n) => n + 1)}
          onOpenChanges={() => setActivePanel("changes")}
        />
      );
    }
    if (panel === "changes") {
      return (
        <DiffAuditPanel
          key={`${snapshot.active_host_id}:${activeHostObj?.workspace ?? ""}`}
          hostId={snapshot.active_host_id}
          token={token}
          refreshNonce={workspaceRefreshNonce}
          onOpenFile={openFileInViewer}
          onReviewComment={handleReviewComment}
          onReverted={() => setWorkspaceRefreshNonce((n) => n + 1)}
        />
      );
    }
    if (panel === "terminal") {
      return (
        <TerminalPanel
          hostId={snapshot.active_host_id}
          hosts={snapshot.hosts}
          token={token}
          onAttachOutput={(label, content) => {
            addComposerAttachment({
              kind: "pasted",
              label,
              content,
            });
          }}
          onRunningCountChange={setRunningTerminalsCount}
        />
      );
    }
    if (panel === "mission") {
      const latestMissionRun =
        [...threadRuns].reverse().find((r) => r.mission) ?? activeRun;
      return (
        <MissionPanel
          mission={latestMissionRun?.mission ?? null}
          runId={latestMissionRun?.run_id ?? ""}
          turn={latestMissionRun?.turn ?? 0}
          status={latestMissionRun?.status ?? ""}
        />
      );
    }
    if (panel === "artifacts") {
      return (
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          <div className="mx-auto w-full" style={{ maxWidth: "var(--nt-read-width)" }}>
            <h2 className="mb-3 text-base font-semibold text-ink">
              Artifacts ({activeRun?.artifacts.length ?? 0})
            </h2>
            <ArtifactPanel
              runId={activeRun?.run_id ?? ""}
              token={token}
              artifacts={activeRun?.artifacts ?? []}
            />
          </div>
        </div>
      );
    }
    if (panel === "context") {
      return (
        <div className="min-h-0 flex-1 overflow-y-auto p-5">
          <div className="mx-auto max-w-2xl">
            {activeRun ? (
              <ContextMeter
                context={activeRun.context}
                onWindowChange={setContextWindow}
                systemPrompt={activeRun.system_prompt}
                tools={activeRun.tools}
                onPinFact={(fact) =>
                  send("cmd.context.pin", { run_id: activeRun.run_id, fact })
                }
              />
            ) : (
              <div className="text-sm text-ink-muted">
                {t("Start or select a run to inspect its Context & Prompt Cache meter.")}
              </div>
            )}
          </div>
        </div>
      );
    }
    return (
      <div className="min-h-0 flex-1 overflow-hidden">
        <SubagentPanel
          runs={snapshot.runs}
          activeRunId={snapshot.active_run_id}
          onSelectRun={(rid) => {
            setActiveRunId(rid);
            if (layoutMode === "chat") setActivePanel("timeline");
          }}
          onCancelRun={(rid) => send("cmd.run.cancel", { run_id: rid })}
          onOpenFile={openFileInViewer}
        />
      </div>
    );
  };

  const renderLeftSidebarBody = () => (
    <div className="flex h-full flex-col bg-sidebar p-3 text-ink">
      <div className="mb-3 flex items-center justify-between px-1">
        <span className="flex items-center gap-2 text-base font-semibold tracking-tight">
          <Sparkles className="h-4 w-4 text-accent" />
          {t("NanoTask V2")}
        </span>
        <div className="flex items-center gap-1.5">
          <span
            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
              connectionState === "connected" || connectionState === "fixture"
                ? "bg-ok/15 text-ok"
                : "bg-warn/15 text-warn"
            }`}
          >
            {connectionState}
          </span>
          <button
            type="button"
            onClick={() => setMobileLeftDrawer(false)}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover md:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Left Sidebar Mode Switcher: Files Tree vs Sessions & Hosts */}
      <div className="mb-3 grid grid-cols-2 gap-1 rounded-xl border border-line bg-canvas p-1 text-xs">
        <button
          type="button"
          onClick={() => setSidebarTab("files")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 font-medium transition ${
            sidebarTab === "files"
              ? "bg-surface text-ink shadow-xs"
              : "text-ink-muted hover:text-ink"
          }`}
        >
          <FolderTree className="h-3.5 w-3.5" /> {t("Files")}
        </button>
        <button
          type="button"
          onClick={() => setSidebarTab("sessions")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-1.5 font-medium transition ${
            sidebarTab === "sessions"
              ? "bg-surface text-ink shadow-xs"
              : "text-ink-muted hover:text-ink"
          }`}
        >
          <Layers className="h-3.5 w-3.5" /> {t("Sessions")} ({threadList.length})
        </button>
      </div>

      {sidebarTab === "files" ? (
        <div className="min-h-0 flex-1">
          <FileTreePanel
            hostId={snapshot.active_host_id}
            workspace={activeHostObj?.workspace ?? "."}
            token={token}
            selectedPath={selectedFilePath}
            refreshNonce={workspaceRefreshNonce}
            onSwitchFolder={() => setWorkspacePicker({ hostId: snapshot.active_host_id, path: activeHostObj?.workspace ?? "" })}
            onSelectFile={openFileInViewer}
            onAttachEntry={(entry) =>
              addComposerAttachment({
                kind: entry.is_dir ? "folder" : "file",
                label: entry.is_dir ? `${entry.name}/` : entry.name,
                path: entry.path,
              })
            }
          />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col">
          <HostSwitcher
            hosts={snapshot.hosts}
            activeHostId={snapshot.active_host_id}
            onSelectHost={(hostId) => {
              send("cmd.host.switch", { host_id: hostId });
              setWorkspaceRefreshNonce((n) => n + 1);
            }}
            onTestHost={(hostId) => send("cmd.host.test", { host_id: hostId })}
            onConfigureWorkspace={configureWorkspace}
            onBrowseWorkspace={(hostId, path) => setWorkspacePicker({ hostId, path })}
            onUpsertSSHHost={(payload) => {
              send("cmd.host.upsert", payload as unknown as Record<string, unknown>);
              setWorkspaceRefreshNonce((n) => n + 1);
            }}
            onDeleteHost={(hostId) => {
              send("cmd.host.delete", { host_id: hostId });
              setWorkspaceRefreshNonce((n) => n + 1);
            }}
          />

          <div className="mt-4 flex items-center justify-between px-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              {t("Sessions")} ({threadList.length})
            </span>
            <button
              type="button"
              title={t("New Session")}
              onClick={() => {
                send("cmd.thread.create", { host_id: snapshot.active_host_id });
                setMobileLeftDrawer(false);
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" /> {t("New")}
            </button>
          </div>

          {threadList.length > 3 && (
            <div className="relative mt-2 px-1">
              <Search className="pointer-events-none absolute left-3 top-2 h-3.5 w-3.5 text-ink-muted" />
              <input
                value={sessionFilter}
                onChange={(e) => setSessionFilter(e.target.value)}
                placeholder={t("Filter sessions...")}
                className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-7 pr-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
              />
            </div>
          )}

          <div className="mt-1.5 flex-1 space-y-1 overflow-y-auto">
            {threadList
              .filter(
                (th) =>
                  !sessionFilter.trim() ||
                  (th.title || th.thread_id)
                    .toLowerCase()
                    .includes(sessionFilter.trim().toLowerCase())
              )
              .map((th) => {
                const selected = th.thread_id === snapshot.active_thread_id;
                const latestRun =
                  th.run_ids.length > 0 ? snapshot.runs[th.run_ids[th.run_ids.length - 1]] : null;
                const isRenaming = renamingThreadId === th.thread_id;
                return (
                  <div
                    key={th.thread_id}
                    className={`group flex items-center justify-between rounded-xl px-3 py-2 text-sm transition ${
                      selected
                        ? "bg-surface text-ink ring-1 ring-line-strong"
                        : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                    }`}
                  >
                    {isRenaming ? (
                      <input
                        autoFocus
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        onBlur={() => {
                          if (renameDraft.trim()) {
                            send("cmd.thread.rename", {
                              thread_id: th.thread_id,
                              title: renameDraft.trim(),
                            });
                          }
                          setRenamingThreadId(null);
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            if (renameDraft.trim()) {
                              send("cmd.thread.rename", {
                                thread_id: th.thread_id,
                                title: renameDraft.trim(),
                              });
                            }
                            setRenamingThreadId(null);
                          } else if (e.key === "Escape") {
                            setRenamingThreadId(null);
                          }
                        }}
                        className="w-full rounded border border-accent bg-canvas px-1.5 py-0.5 text-xs text-ink focus:outline-none"
                      />
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            send("cmd.thread.select", { thread_id: th.thread_id });
                            setMobileLeftDrawer(false);
                          }}
                          className="min-w-0 flex-1 text-left"
                        >
                          <div className="truncate font-medium">{th.title || th.thread_id}</div>
                          <div className="truncate font-mono text-[11px] text-ink-muted">
                            {th.run_ids.length} {th.run_ids.length === 1 ? "turn" : "turns"} ·{" "}
                            {latestRun ? latestRun.status : "idle"}
                          </div>
                        </button>
                        <div className="ml-1 flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                          <button
                            type="button"
                            title={t("Rename session")}
                            onClick={() => {
                              setRenamingThreadId(th.thread_id);
                              setRenameDraft(th.title || "");
                            }}
                            className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-ink"
                          >
                            <Pencil className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            title={t("Delete session")}
                            onClick={() => send("cmd.thread.delete", { thread_id: th.thread_id })}
                            className="rounded-md p-1 text-ink-muted hover:bg-surface hover:text-bad"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
          </div>
        </div>
      )}

      <button
        type="button"
        onClick={() => {
          setSettingsOpen(true);
          setMobileLeftDrawer(false);
        }}
        className="mt-3 flex w-full items-center justify-between rounded-xl border border-line bg-surface px-3 py-2 text-sm text-ink transition hover:bg-surface-hover"
      >
        <div className="min-w-0 flex-1 text-left">
          <div className="flex items-center gap-2 truncate">
            <Settings className="h-3.5 w-3.5 shrink-0 text-accent" />
            <span className="truncate font-mono text-xs">{providerSettings.model}</span>
          </div>
          <div className="mt-0.5 truncate font-mono text-[10px] text-ink-muted">
            MCP {snapshot.settings.mcp_servers.filter((s) => s.health === "online").length}/
            {snapshot.settings.mcp_servers.length} · Skills{" "}
            {snapshot.settings.skills.filter((s) => s.enabled).length}
          </div>
        </div>
        <span
          className={`ml-2 h-2.5 w-2.5 shrink-0 rounded-full ${
            providerSettings.healthy ? "bg-ok" : "bg-warn"
          }`}
        />
      </button>
    </div>
  );

  const visibleTabs: PanelKind[] = effectiveIdeSplit
    ? ["changes", "files", "mission", "context", "artifacts", "subagents"]
    : ["timeline", "changes", "files", "mission", "context", "artifacts", "subagents"];
  const runningSubagentsCount = Object.values(snapshot.runs).filter(
    (r) => r.parent_run_id !== null && r.status === "running"
  ).length;
  const activeMission = [...threadRuns].reverse().find((r) => r.mission)?.mission ?? null;
  const missionBadge =
    activeMission && activeMission.phases.length > 0
      ? `${activeMission.phases.filter((p) => p.status === "completed").length}/${activeMission.phases.length}`
      : "";

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-canvas text-ink">
      {/* Desktop Collapsible & Resizable Left Sidebar */}
      {leftOpen && (
        <>
          <aside
            className="hidden shrink-0 border-r border-line md:block"
            style={{ width: `${paneWidths.left}px`, maxWidth: "40vw" }}
          >
            {renderLeftSidebarBody()}
          </aside>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={t("Resize left sidebar")}
            title={t("Drag to resize sidebar (double-click to reset)")}
            onPointerDown={(e) => startResize("left", e)}
            onDoubleClick={() => setPaneWidths((p) => ({ ...p, left: DEFAULT_LEFT_WIDTH }))}
            className={`hidden w-1.5 shrink-0 cursor-col-resize transition-colors md:block ${
              draggingPane === "left" ? "bg-accent" : "bg-transparent hover:bg-accent/50"
            }`}
          />
        </>
      )}

      {/* Mobile Left Drawer */}
      {mobileLeftDrawer && (
        <div className="fixed inset-0 z-40 flex md:hidden">
          <div className="w-76 max-w-[85vw] border-r border-line shadow-2xl">
            {renderLeftSidebarBody()}
          </div>
          <div
            onClick={() => setMobileLeftDrawer(false)}
            className="flex-1 bg-black/60 backdrop-blur-xs"
          />
        </div>
      )}

      {/* Main Content Area (Header + IDE Split or Single Column) */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-canvas px-3 py-2 sm:px-4">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              title={t("Open sidebar")}
              onClick={() => setMobileLeftDrawer(true)}
              className="rounded-lg p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink md:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>
            <button
              type="button"
              title={leftOpen ? "Collapse sidebar" : "Expand sidebar"}
              onClick={() => setLeftOpen((v) => !v)}
              className="hidden rounded-lg p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink md:inline-flex"
            >
              {leftOpen ? (
                <PanelLeftClose className="h-4 w-4" />
              ) : (
                <PanelLeftOpen className="h-4 w-4" />
              )}
            </button>
            <button
              type="button"
              title={t("Browse workspace & manage devices (AI can reach all devices in any session)")}
              onClick={() => {
                setLeftOpen(true);
                setSidebarTab("sessions");
              }}
              className="truncate rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-xs text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              {snapshot.active_host_id}
              {snapshot.hosts.length > 1 ? ` · ${snapshot.hosts.length} devices` : ""}
            </button>
            <span className="hidden text-ink-muted sm:inline">·</span>
            {quickControls("below")}
          </div>

          <div className="flex flex-wrap items-center gap-1">
            {visibleTabs.map((tab) => {
              const isSelected = (effectiveIdeSplit ? workbenchPanel : activePanel) === tab;
              return (
                <button
                  key={tab}
                  type="button"
                  onClick={() => setActivePanel(tab)}
                  className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium capitalize transition sm:text-sm ${
                    isSelected
                      ? "bg-accent text-accent-ink"
                      : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  }`}
                >
                  {t(tab)}
                  {tab === "mission" && missionBadge && (
                    <span
                      className={`inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1.5 font-mono text-[10px] ${
                        isSelected ? "bg-accent-ink/20 text-accent-ink" : "bg-accent-soft text-accent"
                      }`}
                    >
                      {missionBadge}
                    </span>
                  )}
                  {tab === "subagents" && runningSubagentsCount > 0 && (
                    <span
                      className={`inline-flex h-4 min-w-4 items-center justify-center rounded-full px-1 font-mono text-[10px] ${
                        isSelected ? "bg-accent-ink/20 text-accent-ink" : "bg-ok/20 text-ok"
                      }`}
                    >
                      {runningSubagentsCount}
                    </span>
                  )}
                </button>
              );
            })}

            <button
              type="button"
              title={t("Toggle bottom docked Terminal (Ctrl+`)")}
              onClick={toggleBottomTerminal}
              className={`ml-1 inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
                bottomTerminalOpen
                  ? "border-accent bg-accent-soft text-accent"
                  : "border-line text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              <TerminalIcon className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{t("Terminal")}</span>
              {runningTerminalsCount > 0 && (
                <span className="ml-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-ok/20 px-1 font-mono text-[10px] text-ok">
                  {runningTerminalsCount}
                </span>
              )}
            </button>

            <button
              type="button"
              title={layoutMode === "ide" ? "Switch to Chat Focus mode" : "Switch to IDE Split mode"}
              onClick={() => setLayoutMode((m) => (m === "ide" ? "chat" : "ide"))}
              className="ml-1 hidden items-center gap-1 rounded-lg border border-line px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink xl:inline-flex"
            >
              {layoutMode === "ide" ? (
                <>
                  <MessageSquare className="h-3.5 w-3.5" /> {t("Chat Focus")}
                </>
              ) : (
                <>
                  <Columns3 className="h-3.5 w-3.5" /> {t("IDE Split")}
                </>
              )}
            </button>

            {isSupervised && snapshot.settings.policy.self_dev_enabled && (
              <button
                type="button"
                disabled={reloadingSelf}
                title={t("Hot-reload NanoTask via watchdog supervisor (auto-rolls back on boot failure)")}
                onClick={async () => {
                  setReloadingSelf(true);
                  try {
                    await fetch("/api/selfdev/reload", {
                      method: "POST",
                      headers: {
                        "Content-Type": "application/json",
                        ...(token ? { Authorization: `Bearer ${token}` } : {}),
                      },
                      body: JSON.stringify({ reason: "UI header hot-reload" }),
                    });
                  } finally {
                    window.setTimeout(() => setReloadingSelf(false), 3000);
                  }
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-ok/40 bg-ok/10 px-2.5 py-1 text-xs font-medium text-ok hover:bg-ok/20 disabled:opacity-50"
              >
                <RotateCcw className={`h-3.5 w-3.5 ${reloadingSelf ? "animate-spin" : ""}`} />
                <span className="hidden sm:inline">{reloadingSelf ? "Reloading…" : "Reload"}</span>
              </button>
            )}

            <button
              type="button"
              title={isDarkTheme ? "Switch to Light Theme" : "Switch to Dark Theme"}
              onClick={toggleQuickLightDark}
              className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
            >
              {isDarkTheme ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={() => setSettingsOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-line px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-hover hover:text-ink sm:text-sm"
            >
              <Settings className="h-4 w-4" />
              <span className="hidden sm:inline">{t("Settings")}</span>
            </button>
          </div>
        </header>

        {connectionState !== "connected" && connectionState !== "fixture" && (
          <div className="border-b border-warn/40 bg-warn/15 px-4 py-1.5 text-xs font-medium text-warn">
            Server connection is {connectionState} — reconnecting automatically…
          </div>
        )}

        {lastError && (
          <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">
            {lastError}
          </div>
        )}

        {snapshot.last_undo_snapshot_id && (
          <div className="flex items-center justify-between gap-2 border-b border-accent/35 bg-accent-soft px-4 py-2 text-xs text-ink">
            <span className="flex items-center gap-2 truncate">
              <RotateCcw className="h-3.5 w-3.5 shrink-0 text-accent" />
              <span className="truncate">{snapshot.last_undo_label || "Workspace restored"}</span>
            </span>
            <button
              type="button"
              disabled={undoing}
              onClick={async () => {
                setUndoing(true);
                try {
                  await fetch("/api/workspace/snapshots/undo", {
                    method: "POST",
                    headers: {
                      "Content-Type": "application/json",
                      ...(token ? { Authorization: `Bearer ${token}` } : {}),
                    },
                    body: JSON.stringify({
                      snapshot_id: snapshot.last_undo_snapshot_id,
                      host_id: snapshot.active_host_id,
                    }),
                  });
                  setWorkspaceRefreshNonce((n) => n + 1);
                } finally {
                  setUndoing(false);
                }
              }}
              className="shrink-0 rounded-md bg-accent px-2.5 py-1 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
            >
              {undoing ? "Undoing..." : "Undo Restore"}
            </button>
          </div>
        )}

        {/* IDE Split Mode (Center Workbench + Bottom Terminal Drawer + Right Persistent Chat Dock on xl+) */}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <main className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
              {renderWorkbenchBody(effectiveIdeSplit ? workbenchPanel : activePanel)}
            </main>

            {bottomTerminalOpen &&
              (effectiveIdeSplit ? workbenchPanel : activePanel) !== "terminal" && (
                <>
                  <div
                    role="separator"
                    aria-orientation="horizontal"
                    aria-label={t("Resize bottom terminal")}
                    title={t("Drag up/down to resize terminal (double-click to reset)")}
                    onPointerDown={(e) => {
                      e.preventDefault();
                      setBottomTerminalMax(false);
                      setDraggingTerminal(true);
                    }}
                    onDoubleClick={() => {
                      setBottomTerminalMax(false);
                      setBottomTerminalHeight(260);
                    }}
                    className={`group flex h-2 shrink-0 cursor-row-resize items-center justify-center border-t border-line transition-colors ${
                      draggingTerminal ? "bg-accent/25" : "bg-sidebar hover:bg-accent/15"
                    }`}
                  >
                    <span
                      className={`h-0.5 w-10 rounded-full transition-colors ${
                        draggingTerminal
                          ? "bg-accent"
                          : "bg-line-strong group-hover:bg-accent"
                      }`}
                    />
                  </div>
                  <div
                    style={{
                      height: bottomTerminalMax ? "65%" : `${bottomTerminalHeight}px`,
                    }}
                    className="shrink-0 overflow-hidden"
                  >
                    <TerminalPanel
                      hostId={snapshot.active_host_id}
                      hosts={snapshot.hosts}
                      token={token}
                      isDrawer
                      maximized={bottomTerminalMax}
                      onToggleMaximize={() => setBottomTerminalMax((v) => !v)}
                      onCloseDrawer={toggleBottomTerminal}
                      onAttachOutput={(label, content) => {
                        addComposerAttachment({
                          kind: "pasted",
                          label,
                          content,
                        });
                      }}
                      onRunningCountChange={setRunningTerminalsCount}
                    />
                  </div>
                </>
              )}
          </div>

          {effectiveIdeSplit && (
            <>
              <div
                role="separator"
                aria-orientation="vertical"
                aria-label={t("Resize AI chat panel")}
                title={t("Drag to resize AI chat width (double-click to reset)")}
                onPointerDown={(e) => startResize("chat", e)}
                onDoubleClick={() => setPaneWidths((p) => ({ ...p, chat: DEFAULT_CHAT_WIDTH }))}
                className={`w-1.5 shrink-0 cursor-col-resize border-l border-line transition-colors ${
                  draggingPane === "chat" ? "bg-accent" : "bg-transparent hover:bg-accent/50"
                }`}
              />
              <section
                className="flex shrink-0 flex-col"
                style={{ width: `${paneWidths.chat}px`, maxWidth: "68vw" }}
              >
                <div className="flex shrink-0 items-center justify-between border-b border-line bg-surface/60 px-4 py-2 text-xs">
                  <span className="flex items-center gap-1.5 font-semibold text-ink">
                    <MessageSquare className="h-3.5 w-3.5 text-accent" />
                    {t("AI Agent Chat")}
                  </span>
                  {activeRun && (
                    <span className="font-mono text-[11px] text-ink-muted">
                      {activeRun.context.occupancy_pct.toFixed(0)}% ctx ·{" "}
                      {activeRun.context.cache_hit_pct.toFixed(0)}% cache
                    </span>
                  )}
                </div>
                <div className="min-h-0 flex-1">{renderChatColumn()}</div>
              </section>
            </>
          )}
        </div>
      </div>

      {workspacePicker && (
        <WorkspacePickerModal
          hostId={workspacePicker.hostId}
          initialPath={workspacePicker.path}
          token={token}
          onClose={() => setWorkspacePicker(null)}
          onConfirm={(path) => {
            configureWorkspace(workspacePicker.hostId, path);
            setWorkspacePicker(null);
          }}
        />
      )}

      <SettingsModal
        open={settingsOpen}
        settings={snapshot.settings}
        appearance={appearance}
        onUpdateAppearance={setAppearance}
        onClose={() => setSettingsOpen(false)}
        onTestProvider={(payload) => send("cmd.settings.test_provider", payload)}
        onSaveProvider={(payload) => send("cmd.settings.update", payload)}
        onUpsertMcp={(srv) => send("cmd.mcp.upsert", srv as Record<string, unknown>)}
        onDeleteMcp={(name) => send("cmd.mcp.delete", { name })}
        onTestMcp={(name) => send("cmd.mcp.test", { name })}
        onImportMcpJson={(rawJson) => send("cmd.mcp.import_json", { json: rawJson })}
        onAddSkillPath={(path) => send("cmd.skills.add_path", { path })}
        onRemoveSkillPath={(path) => send("cmd.skills.remove_path", { path })}
        onToggleSkill={(name, patch) => send("cmd.skills.toggle", { name, ...patch })}
        onUpdatePolicy={(policy) => send("cmd.policy.update", policy as unknown as Record<string, unknown>)}
      />

      <RestoreModal
        open={restoreTarget !== null}
        hostId={snapshot.active_host_id}
        token={token}
        runId={restoreTarget?.runId ?? ""}
        snapshotId={restoreTarget?.snapshotId ?? ""}
        promptPreview={restoreTarget?.prompt ?? ""}
        onClose={() => setRestoreTarget(null)}
        onRestored={(refill) => {
          if (refill) setComposerDraft(refill);
          setWorkspaceRefreshNonce((n) => n + 1);
        }}
      />
    </div>
  );
}
