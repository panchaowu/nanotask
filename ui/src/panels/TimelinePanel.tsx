import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowDown,
  Bot,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Compass,
  FileCode,
  FileDiff,
  GitFork,
  ListChecks,
  Loader2,
  Paperclip,
  RotateCcw,
  Send,
  ShieldCheck,
  Square,
  Terminal,
  Upload,
  User,
} from "lucide-react";
import type { RunView } from "../generated/protocol";
import { useAppStore, type ComposerAttachment } from "../store/useAppStore";
import { ComposerChips } from "./ComposerChips";
import { NT_DRAG_MIME, type TreeEntry } from "./FileTreePanel";
import { MarkdownView } from "./MarkdownView";
import { MissionBoard } from "./MissionBoard";
import { LiveToolCard, ToolCallCard } from "./ToolCallCard";
import { describeTool } from "./toolDisplay";

interface Props {
  runs: RunView[];
  activeRun: RunView | null;
  modelName: string;
  activeHostId: string;
  selectedFilePath: string;
  token: string;
  readOnlyMode: boolean;
  onToggleReadOnly: () => void;
  onStartRun: (prompt: string, attachments: ComposerAttachment[]) => void;
  onResume?: (runId: string) => void;
  onSteer: (text: string) => void;
  onCancel: () => void;
  onFork?: () => void;
  onOpenFile?: (path: string, host?: string) => void;
  onOpenMission?: () => void;
  onRequestRestore?: (runId: string, snapshotId: string, prompt: string) => void;
}

interface MentionItem {
  id: string;
  kind: "file" | "changes";
  label: string;
  path?: string;
  subtitle: string;
}

const BOTTOM_STICKY_THRESHOLD_PX = 48;
const SMART_PASTE_MIN_LINES = 15;

async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("file read failed"));
    reader.readAsDataURL(file);
  });
}

export function TimelinePanel({
  runs,
  activeRun,
  modelName,
  activeHostId,
  selectedFilePath,
  token,
  readOnlyMode,
  onToggleReadOnly,
  onStartRun,
  onResume,
  onSteer,
  onCancel,
  onFork,
  onOpenFile,
  onOpenMission,
  onRequestRestore,
}: Props) {
  const input = useAppStore((s) => s.composerDraft);
  const setInput = useAppStore((s) => s.setComposerDraft);
  const attachments = useAppStore((s) => s.composerAttachments);
  const addAttachment = useAppStore((s) => s.addComposerAttachment);
  const removeAttachment = useAppStore((s) => s.removeComposerAttachment);
  const clearAttachments = useAppStore((s) => s.clearComposerAttachments);

  const [showSystemPrompt, setShowSystemPrompt] = useState(false);
  const [compactTools, setCompactTools] = useState(false);
  const [expandedToolGroups, setExpandedToolGroups] = useState<Record<string, boolean>>({});
  const [showJumpButton, setShowJumpButton] = useState(false);
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);

  // @Mention autocomplete state
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionItems, setMentionItems] = useState<MentionItem[]>([]);
  const [mentionIdx, setMentionIdx] = useState(0);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const contentRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const autoFollowRef = useRef(true);
  const rafIdRef = useRef<number | null>(null);
  const lastScrollTopRef = useRef(0);
  const lastScrollHeightRef = useRef(0);

  const isRunning = activeRun?.status === "running";
  const latestSystemPrompt = activeRun?.system_prompt || runs[runs.length - 1]?.system_prompt || "";
  const latestTools = activeRun?.tools.length ? activeRun.tools : runs[runs.length - 1]?.tools ?? [];

  const totalEntries = runs.reduce((acc, r) => acc + r.timeline.length, 0);
  const streamLen = activeRun?.streaming_text.length ?? 0;

  const scrollToBottomImmediate = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    lastScrollTopRef.current = el.scrollTop;
    lastScrollHeightRef.current = el.scrollHeight;
  }, []);

  const scheduleFollowScroll = useCallback(() => {
    if (!autoFollowRef.current) return;
    if (rafIdRef.current !== null) return;
    rafIdRef.current = window.requestAnimationFrame(() => {
      rafIdRef.current = null;
      if (autoFollowRef.current) {
        scrollToBottomImmediate();
      }
    });
  }, [scrollToBottomImmediate]);

  useEffect(() => {
    const contentEl = contentRef.current;
    if (!contentEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (autoFollowRef.current) scheduleFollowScroll();
    });
    ro.observe(contentEl);
    return () => {
      ro.disconnect();
      if (rafIdRef.current !== null) window.cancelAnimationFrame(rafIdRef.current);
    };
  }, [scheduleFollowScroll]);

  useLayoutEffect(() => {
    autoFollowRef.current = true;
    setShowJumpButton(false);
    scrollToBottomImmediate();
  }, [activeRun?.thread_id, scrollToBottomImmediate]);

  useLayoutEffect(() => {
    if (autoFollowRef.current) scheduleFollowScroll();
  }, [totalEntries, streamLen, scheduleFollowScroll]);

  // Fetch @mention fuzzy file suggestions
  useEffect(() => {
    if (mentionQuery === null) {
      setMentionItems([]);
      return;
    }
    let cancelled = false;
    const q = mentionQuery.toLowerCase();
    const builtins: MentionItem[] = [];
    if (selectedFilePath && ("currentfile".includes(q) || selectedFilePath.toLowerCase().includes(q))) {
      builtins.push({
        id: "builtin_cur",
        kind: "file",
        label: `@CurrentFile (${selectedFilePath.split("/").pop()})`,
        path: selectedFilePath,
        subtitle: selectedFilePath,
      });
    }
    if ("gitchanges".includes(q) || "changes".includes(q) || "diff".includes(q) || !q) {
      builtins.push({
        id: "builtin_changes",
        kind: "changes",
        label: "@GitChanges",
        subtitle: "Attach current workspace Git diff",
      });
    }
    setMentionItems(builtins);
    setMentionIdx(0);

    fetch(
      `/api/workspace/search?host_id=${encodeURIComponent(activeHostId)}&q=${encodeURIComponent(mentionQuery)}&limit=15`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    )
      .then((r) => (r.ok ? r.json() : { paths: [] }))
      .then((data: { paths?: string[] }) => {
        if (cancelled) return;
        const fileItems: MentionItem[] = (data.paths ?? []).map((p) => ({
          id: `file_${p}`,
          kind: "file",
          label: p.split("/").pop() || p,
          path: p,
          subtitle: p,
        }));
        setMentionItems([...builtins, ...fileItems]);
      })
      .catch(() => {
        // ignore offline/test fetch errors
      });

    return () => {
      cancelled = true;
    };
  }, [mentionQuery, activeHostId, selectedFilePath, token]);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const prevTop = lastScrollTopRef.current;
    const prevHeight = lastScrollHeightRef.current;
    const curTop = el.scrollTop;
    const curHeight = el.scrollHeight;
    const distanceFromBottom = curHeight - curTop - el.clientHeight;

    lastScrollTopRef.current = curTop;
    lastScrollHeightRef.current = curHeight;

    if (autoFollowRef.current) {
      if (curHeight !== prevHeight) {
        scheduleFollowScroll();
        return;
      }
      if (curTop < prevTop - 2 && distanceFromBottom > BOTTOM_STICKY_THRESHOLD_PX) {
        autoFollowRef.current = false;
        setShowJumpButton(true);
      }
      return;
    }

    if (distanceFromBottom <= BOTTOM_STICKY_THRESHOLD_PX) {
      autoFollowRef.current = true;
      setShowJumpButton(false);
    }
  }, [scheduleFollowScroll]);

  const handleWheel = useCallback((ev: React.WheelEvent<HTMLDivElement>) => {
    if (ev.deltaY < 0 && autoFollowRef.current) {
      autoFollowRef.current = false;
      setShowJumpButton(true);
    }
  }, []);

  const jumpToLatest = () => {
    autoFollowRef.current = true;
    setShowJumpButton(false);
    scrollToBottomImmediate();
  };

  const uploadExternalFiles = useCallback(
    async (fileList: FileList | File[]) => {
      const files = Array.from(fileList);
      if (files.length === 0) return;
      setUploading(true);
      try {
        for (const f of files) {
          const dataUrl = await fileToBase64(f);
          const resp = await fetch("/api/workspace/upload", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              ...(token ? { Authorization: `Bearer ${token}` } : {}),
            },
            body: JSON.stringify({
              filename: f.name || "pasted.png",
              mime_type: f.type || "application/octet-stream",
              data_b64: dataUrl,
            }),
          });
          if (!resp.ok) continue;
          const up = (await resp.json()) as {
            upload_id: string;
            filename: string;
            mime_type: string;
            path: string;
            is_image: boolean;
            url: string;
            text_preview: string;
          };
          if (up.is_image) {
            addAttachment({
              kind: "image",
              label: up.filename,
              path: up.path,
              upload_id: up.upload_id,
              url: up.url,
              mime_type: up.mime_type,
            });
          } else {
            addAttachment({
              kind: "file",
              label: up.filename,
              path: up.path,
              content: up.text_preview,
              line_count: up.text_preview ? up.text_preview.split("\n").length : 0,
            });
          }
        }
      } finally {
        setUploading(false);
      }
    },
    [token, addAttachment]
  );

  const handleDrop = async (ev: React.DragEvent<HTMLDivElement>) => {
    ev.preventDefault();
    setDragActive(false);

    // 1. Internal FileTreePanel drag & drop
    const internalRaw = ev.dataTransfer.getData(NT_DRAG_MIME);
    if (internalRaw) {
      try {
        const entry = JSON.parse(internalRaw) as TreeEntry;
        addAttachment({
          kind: entry.is_dir ? "folder" : "file",
          label: entry.is_dir ? `${entry.name}/` : entry.name,
          path: entry.path,
        });
        return;
      } catch {
        // fall through
      }
    }

    // 2. External OS file / screenshot drop
    if (ev.dataTransfer.files && ev.dataTransfer.files.length > 0) {
      await uploadExternalFiles(ev.dataTransfer.files);
    }
  };

  const handlePaste = async (ev: React.ClipboardEvent<HTMLTextAreaElement>) => {
    // 1. Clipboard screenshot / image paste (Ctrl+V)
    const imgFiles: File[] = [];
    for (const item of Array.from(ev.clipboardData.items ?? [])) {
      if (item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f) imgFiles.push(f);
      }
    }
    if (imgFiles.length > 0) {
      ev.preventDefault();
      await uploadExternalFiles(imgFiles);
      return;
    }

    // 2. Smart Paste Collapse for long snippets (> 15 lines)
    const pastedText = ev.clipboardData.getData("text/plain");
    if (pastedText) {
      const lineCount = pastedText.split("\n").length;
      if (lineCount > SMART_PASTE_MIN_LINES) {
        ev.preventDefault();
        addAttachment({
          kind: "pasted",
          label: `Pasted (${lineCount} lines)`,
          content: pastedText,
          line_count: lineCount,
        });
      }
    }
  };

  const handleInputChange = (nextVal: string) => {
    setInput(nextVal);
    const match = /(?:^|\s)@([^\s@]*)$/.exec(nextVal);
    setMentionQuery(match ? match[1] : null);
  };

  const selectMention = (item: MentionItem) => {
    const cleaned = input.replace(/(?:^|\s)@([^\s@]*)$/, (m) => (m.startsWith(" ") ? " " : ""));
    setInput(cleaned);
    setMentionQuery(null);
    if (item.kind === "changes") {
      addAttachment({ kind: "changes", label: "@GitChanges" });
    } else if (item.path) {
      addAttachment({
        kind: "file",
        label: item.path.split("/").pop() || item.path,
        path: item.path,
      });
    }
  };

  const handleSubmit = () => {
    const text = input.trim();
    if (!text && attachments.length === 0) return;
    autoFollowRef.current = true;
    setShowJumpButton(false);
    setMentionQuery(null);
    if (isRunning) {
      onSteer(text);
    } else {
      setSubmitting(true);
      onStartRun(text, attachments);
      clearAttachments();
    }
    setInput("");
    scheduleFollowScroll();
  };

  useEffect(() => {
    if (isRunning) {
      setSubmitting(false);
    }
    if (!isRunning && !submitting) {
      setElapsedSec(0);
      return;
    }
    const startedAt = Date.now();
    setElapsedSec(0);
    const id = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, [isRunning, submitting, activeRun?.run_id]);

  useEffect(() => {
    if (activeRun && activeRun.status !== "created") {
      setSubmitting(false);
    }
  }, [activeRun?.run_id, activeRun?.status]);

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!dragActive) setDragActive(true);
      }}
      onDragLeave={(e) => {
        if (e.currentTarget === e.target) setDragActive(false);
      }}
      onDrop={(e) => void handleDrop(e)}
      className="relative flex min-h-0 flex-1 flex-col overflow-hidden bg-canvas"
    >
      {dragActive && (
        <div className="pointer-events-none absolute inset-3 z-30 flex items-center justify-center rounded-2xl border-2 border-dashed border-accent bg-surface/90 backdrop-blur-xs">
          <div className="flex flex-col items-center gap-2 text-center">
            <Upload className="h-8 w-8 text-accent" />
            <div className="text-sm font-semibold text-ink">
              Drop files, folders, or screenshots to attach
            </div>
            <div className="text-xs text-ink-muted">
              Contents & images are automatically injected into the next turn
            </div>
          </div>
        </div>
      )}

      {/* Sticky Pinned Mission Bar — ALWAYS visible above scrolling chat even on 100+ turn runs! */}
      {(() => {
        const latestMission = [...runs].reverse().find((r) => r.mission)?.mission ?? null;
        if (!latestMission) return null;
        return (
          <div className="shrink-0 border-b border-line bg-canvas/95 px-4 py-2 sm:px-6">
            <div className="mx-auto w-full" style={{ maxWidth: "var(--nt-read-width)" }}>
              <MissionBoard
                mission={latestMission}
                defaultExpanded
                onOpenMissionPanel={onOpenMission}
              />
            </div>
          </div>
        );
      })()}

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        onWheel={handleWheel}
        data-testid="timeline-scroll-container"
        className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6 [overflow-anchor:none]"
      >
        <div
          ref={contentRef}
          className="mx-auto w-full space-y-4"
          style={{ maxWidth: "var(--nt-read-width)" }}
        >
          {latestSystemPrompt && (
            <div className="overflow-hidden rounded-xl border border-line bg-surface/60 text-sm">
              <div className="flex w-full items-center justify-between px-4 py-2 text-left text-xs text-ink-secondary">
                <button
                  type="button"
                  onClick={() => setShowSystemPrompt((v) => !v)}
                  className="flex items-center gap-2 transition hover:text-ink"
                >
                  {showSystemPrompt ? (
                    <ChevronDown className="h-4 w-4" />
                  ) : (
                    <ChevronRight className="h-4 w-4" />
                  )}
                  <ShieldCheck className="h-4 w-4 text-accent" />
                  System Prompt & Active Tools ({latestTools.length})
                </button>
                <button
                  type="button"
                  onClick={() => setCompactTools((v) => !v)}
                  title="Switch between full tool cards and compact phase-focused view"
                  className={`rounded-md border px-2 py-0.5 font-mono text-[11px] transition ${
                    compactTools
                      ? "border-accent bg-accent-soft text-accent"
                      : "border-line bg-canvas text-ink-muted hover:text-ink"
                  }`}
                >
                  {compactTools ? "View: Phase Focus" : "View: Detailed"}
                </button>
              </div>
              {showSystemPrompt && (
                <div className="space-y-3 border-t border-line px-4 py-3">
                  <pre className="nt-code whitespace-pre-wrap break-words rounded-lg border border-line bg-codebg p-3 text-ink-secondary">
                    {latestSystemPrompt}
                  </pre>
                  {latestTools.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {latestTools.map((t) => (
                        <span
                          key={t}
                          className="rounded-md border border-line bg-codebg px-2 py-0.5 font-mono text-xs text-accent"
                        >
                          {t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {activeRun && activeRun.todos && activeRun.todos.length > 0 && (
            <div className="rounded-xl border border-line bg-surface/80 px-4 py-3 text-xs">
              <div className="mb-2 flex items-center justify-between">
                <span className="flex items-center gap-1.5 font-semibold text-ink">
                  <ListChecks className="h-3.5 w-3.5 text-accent" />
                  Plan &amp; Progress
                </span>
                <span className="font-mono text-[11px] text-ink-muted">
                  {activeRun.todos.filter((t) => t.status === "completed").length}/
                  {activeRun.todos.length} done
                </span>
              </div>
              <div className="space-y-1.5">
                {activeRun.todos.map((item) => (
                  <div key={item.id} className="flex items-center gap-2">
                    {item.status === "completed" ? (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" />
                    ) : item.status === "in_progress" ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                    ) : (
                      <Circle className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    )}
                    <span
                      className={
                        item.status === "completed"
                          ? "text-ink-muted line-through"
                          : item.status === "in_progress"
                            ? "font-medium text-ink"
                            : "text-ink-secondary"
                      }
                    >
                      {item.content}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {runs.length === 0 && (
            <div className="mx-auto mt-14 max-w-xl rounded-2xl border border-line bg-surface p-7 text-center">
              <Terminal className="mx-auto h-8 w-8 text-accent" />
              <h2 className="mt-3 text-lg font-semibold text-ink">NanoTask V2 Ready</h2>
              <p className="mt-2 text-sm leading-relaxed text-ink-secondary">
                Target:{" "}
                <code className="rounded bg-codebg px-1.5 py-0.5 font-mono text-accent">
                  {activeHostId}
                </code>{" "}
                · Model:{" "}
                <code className="rounded bg-codebg px-1.5 py-0.5 font-mono text-ok">
                  {modelName}
                </code>
              </p>
              <p className="mt-2 text-xs text-ink-muted">
                Drag files/folders here, type <code className="font-mono text-accent">@</code> to
                reference files, select code + <code className="font-mono">Ctrl+L</code>, or{" "}
                <code className="font-mono">Ctrl+V</code> paste screenshots directly.
              </p>
            </div>
          )}

          {runs.map((run) => {
            const canResume = ["interrupted", "failed", "cancelled"].includes(run.status);
            const liveCalls = run.status === "running" ? run.tool_calls.filter((tc) => tc.status === "running") : [];
            const liveDisplays = liveCalls.map((tc) => ({ tc, display: describeTool(tc.name, tc.arguments) }));
            const currentActivity = liveDisplays[0]?.display.activity;
            const executionLabel = currentActivity && `Executing · ${currentActivity}…${liveDisplays.length > 1 ? ` (+${liveDisplays.length - 1} more)` : ""}`;
            return <div key={run.run_id} className="space-y-4">
              {(() => {
                const blocks: Array<
                  | { kind: "single"; entry: (typeof run.timeline)[number] }
                  | { kind: "tool_group"; key: string; entries: typeof run.timeline }
                > = [];
                for (const entry of run.timeline) {
                  if (compactTools && entry.role === "tool" && !entry.is_error) {
                    const last = blocks[blocks.length - 1];
                    if (last && last.kind === "tool_group") {
                      last.entries.push(entry);
                    } else {
                      blocks.push({
                        kind: "tool_group",
                        key: `${run.run_id}-grp-${entry.seq}`,
                        entries: [entry],
                      });
                    }
                  } else {
                    blocks.push({ kind: "single", entry });
                  }
                }
                return blocks.map((blk) => {
                  if (blk.kind === "tool_group") {
                    const isOpen = Boolean(expandedToolGroups[blk.key]);
                    const names = Array.from(new Set(blk.entries.map((e) => e.tool_name))).slice(0, 4).join(", ");
                    return (
                      <div key={blk.key} className="space-y-2">
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedToolGroups((prev) => ({ ...prev, [blk.key]: !prev[blk.key] }))
                          }
                          className="flex w-full items-center justify-between rounded-xl border border-line bg-surface/60 px-3.5 py-2 text-xs text-ink-secondary transition hover:bg-surface-hover hover:text-ink"
                        >
                          <span className="flex items-center gap-2 truncate">
                            {isOpen ? (
                              <ChevronDown className="h-3.5 w-3.5 shrink-0" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 shrink-0" />
                            )}
                            <span className="font-medium text-ink">
                              {blk.entries.length} tool {blk.entries.length === 1 ? "step" : "steps"}
                            </span>
                            <span className="truncate font-mono text-[11px] text-ink-muted">
                              ({names})
                            </span>
                          </span>
                          <span className="font-mono text-[11px] text-ink-muted">
                            {isOpen ? "Hide" : "Expand"}
                          </span>
                        </button>
                        {isOpen &&
                          blk.entries.map((entry) => (
                            <ToolCallCard
                              key={`${run.run_id}-${entry.seq}`}
                              toolName={entry.tool_name}
                              argumentsObj={entry.arguments}
                              output={entry.output}
                              preview={entry.text}
                              durationMs={entry.duration_ms}
                              isError={entry.is_error}
                              turn={entry.turn}
                              seq={entry.seq}
                              onOpenFile={onOpenFile && ((path, host) => onOpenFile(path, host || run.host_id))}
                            />
                          ))}
                      </div>
                    );
                  }

                  const entry = blk.entry;
                  if (entry.role === "tool") {
                    return (
                      <ToolCallCard
                        key={`${run.run_id}-${entry.seq}`}
                        toolName={entry.tool_name}
                        argumentsObj={entry.arguments}
                        output={entry.output}
                        preview={entry.text}
                        durationMs={entry.duration_ms}
                        isError={entry.is_error}
                        turn={entry.turn}
                        seq={entry.seq}
                        onOpenFile={onOpenFile && ((path, host) => onOpenFile(path, host || run.host_id))}
                      />
                    );
                  }

                  const isUser = entry.role === "user";
                  return (
                  <div
                    key={`${run.run_id}-${entry.seq}`}
                    className={`rounded-2xl border px-5 py-4 ${
                      isUser
                        ? "border-accent/30 bg-usercard text-ink"
                        : "border-line bg-surface text-ink"
                    }`}
                  >
                    <div className="mb-2 flex items-center justify-between text-xs text-ink-muted">
                      <span className="flex items-center gap-2 font-medium text-ink-secondary">
                        {isUser ? (
                          <User className="h-4 w-4 text-accent" />
                        ) : (
                          <Bot className="h-4 w-4 text-ok" />
                        )}
                        {entry.kind === "steer.received" ? "Live Steer" : isUser ? "You" : "Assistant"}
                      </span>
                      <span className="flex items-center gap-2 font-mono text-[11px]">
                        {isUser &&
                          entry.kind !== "steer.received" &&
                          run.checkpoint_snapshot_id &&
                          !isRunning &&
                          onRequestRestore && (
                            <button
                              type="button"
                              title="Restore workspace & chat to checkpoint before this prompt"
                              onClick={() =>
                                onRequestRestore(
                                  run.run_id,
                                  run.checkpoint_snapshot_id,
                                  entry.text
                                )
                              }
                              className="inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 font-sans text-xs font-medium text-ink-secondary transition hover:border-accent hover:text-accent"
                            >
                              <RotateCcw className="h-3 w-3" /> Restore
                            </button>
                          )}
                        <span>
                          turn {entry.turn} · #{entry.seq}
                        </span>
                      </span>
                    </div>

                    {isUser && entry.attachments && entry.attachments.length > 0 && (
                      <div className="mb-2.5">
                        <ComposerChips
                          chips={entry.attachments}
                          onOpenFile={onOpenFile}
                        />
                      </div>
                    )}

                    {entry.reasoning_summary && (
                      <details className="mb-3 rounded-xl border border-line bg-codebg px-3.5 py-2.5 text-xs text-ink-secondary">
                        <summary className="flex cursor-pointer items-center gap-1.5 font-medium text-ink">
                          <Brain className="h-4 w-4 text-accent" />
                          Reasoning Summary
                        </summary>
                        <pre className="nt-code mt-2 whitespace-pre-wrap break-words text-ink-secondary">
                          {entry.reasoning_summary}
                        </pre>
                      </details>
                    )}

                    {isUser ? (
                      entry.text ? (
                        <pre className="nt-prose whitespace-pre-wrap break-words font-sans">
                          {entry.text}
                        </pre>
                      ) : null
                    ) : (
                      <MarkdownView content={entry.text} />
                    )}
                  </div>
                );
              });
              })()}

              {liveDisplays.map(({ tc, display }) => (
                <LiveToolCard key={tc.call_id} display={display} startedAt={tc.started_at} />
              ))}

              {run.streaming_text && (
                <div className="rounded-2xl border border-accent/35 bg-surface px-5 py-4 text-ink">
                  <div className="mb-2 flex items-center justify-between text-xs text-accent">
                    <span className="flex items-center gap-2">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Streaming response… {elapsedSec > 0 ? `(${elapsedSec}s)` : ""}
                    </span>
                  </div>
                  <MarkdownView content={run.streaming_text} />
                </div>
              )}

              {/* Live Thinking / Waiting Indicator whenever run is active and no streaming text yet */}
              {run.status === "running" && (!run.streaming_text || currentActivity) && (
                <div
                  data-testid="live-thinking-indicator"
                  className="flex items-center justify-between gap-3 rounded-2xl border border-accent/35 bg-surface/80 px-4 py-3 text-xs text-ink-secondary"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
                    <div className="min-w-0">
                      <div title={executionLabel} className="truncate font-medium text-ink">
                        {executionLabel || `Thinking (${run.model || modelName} · turn ${Math.max(1, run.turn)})…`}
                      </div>
                      <div className="font-mono text-[11px] text-ink-muted">
                        {currentActivity ? `${liveDisplays.length} ${liveDisplays.length === 1 ? "tool" : "tools"} running` : `Waiting for model response · ${elapsedSec}s elapsed`}
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={onCancel}
                    className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-bad/15 px-2.5 py-1 text-xs font-medium text-bad hover:bg-bad/25"
                  >
                    <Square className="h-3 w-3" /> Stop
                  </button>
                </div>
              )}

              {(run.error || canResume) && (
                <div className="flex items-start justify-between gap-3 rounded-xl border border-bad/45 bg-bad/10 px-4 py-3 text-sm text-bad">
                  <div className="min-w-0 flex-1 break-words">
                    <div className="font-semibold">Run {canResume ? run.status : "failed"}</div>
                    <div className="mt-0.5 font-mono text-xs">{run.error}</div>
                  </div>
                  {canResume && onResume && !isRunning && (
                    <button
                      type="button"
                      onClick={() => onResume(run.run_id)}
                      className="rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover"
                    >
                      Resume Checkpoint
                    </button>
                  )}
                  {run.user_prompt && !isRunning && (
                    <button
                      type="button"
                      onClick={() => {
                        setSubmitting(true);
                        onStartRun(run.user_prompt, []);
                      }}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-bad/40 bg-surface px-2.5 py-1 text-xs font-medium text-ink hover:bg-surface-hover"
                    >
                      <RotateCcw className="h-3 w-3" /> Retry
                    </button>
                  )}
                </div>
              )}
            </div>;
          })}

          {/* Optimistic immediate feedback before server's first patch arrives */}
          {submitting && !isRunning && (
            <div className="flex items-center gap-2.5 rounded-2xl border border-accent/30 bg-surface/80 px-4 py-3 text-xs text-ink-secondary">
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
              <span>Sending request to {modelName}… ({elapsedSec}s)</span>
            </div>
          )}
        </div>
      </div>

      {showJumpButton && (
        <div className="pointer-events-none absolute bottom-36 left-0 right-0 flex justify-center">
          <button
            type="button"
            onClick={jumpToLatest}
            className="pointer-events-auto inline-flex items-center gap-1.5 rounded-full border border-accent/40 bg-surface px-4 py-2 text-xs font-medium text-ink shadow-lg transition hover:bg-accent hover:text-accent-ink"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            {isRunning ? "Follow live output" : "Jump to latest"}
          </button>
        </div>
      )}

      {/* Composer Footer with @Mention Popup + Context Chips Bar + Dropzone */}
      <div className="relative shrink-0 border-t border-line bg-canvas/95 px-4 py-3 sm:px-6">
        <div className="relative mx-auto w-full space-y-2" style={{ maxWidth: "var(--nt-read-width)" }}>
          {mentionQuery !== null && mentionItems.length > 0 && (
            <div className="absolute bottom-full left-0 right-0 z-20 mb-2 max-h-60 overflow-y-auto rounded-xl border border-line-strong bg-surface p-1.5 shadow-2xl">
              <div className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                Attach Context (@{mentionQuery})
              </div>
              {mentionItems.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    selectMention(item);
                  }}
                  className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                    idx === mentionIdx
                      ? "bg-accent-soft text-ink"
                      : "text-ink-secondary hover:bg-surface-hover"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    {item.kind === "changes" ? (
                      <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />
                    ) : (
                      <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />
                    )}
                    <span className="truncate font-mono font-medium text-ink">{item.label}</span>
                  </span>
                  <span className="ml-3 truncate font-mono text-[11px] text-ink-muted">
                    {item.subtitle}
                  </span>
                </button>
              ))}
            </div>
          )}

          {attachments.length > 0 && (
            <ComposerChips
              chips={attachments}
              removable
              onRemove={removeAttachment}
              onOpenFile={onOpenFile}
            />
          )}

          <div className="flex items-center justify-between px-1 text-xs text-ink-muted">
            <span className="truncate">
              Target <strong className="font-mono text-ink-secondary">{activeHostId}</strong> · Model{" "}
              <strong className="font-mono text-ink-secondary">{modelName}</strong>
              {uploading && <span className="ml-2 text-accent">Uploading...</span>}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                title={
                  readOnlyMode
                    ? "Read-Only / Plan mode (no file edits or shell writes)"
                    : "Full Agent mode (read, edit, shell enabled)"
                }
                onClick={onToggleReadOnly}
                className={`rounded-md border px-2 py-0.5 font-medium transition ${
                  readOnlyMode
                    ? "border-warn/50 bg-warn/15 text-warn"
                    : "border-line bg-surface text-ink-secondary hover:text-ink"
                }`}
              >
                {readOnlyMode ? "Read-Only" : "Agent"}
              </button>
              <button
                type="button"
                title="Attach files or screenshots"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                <Paperclip className="h-3.5 w-3.5" /> Attach
              </button>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  if (e.target.files) void uploadExternalFiles(e.target.files);
                  e.target.value = "";
                }}
              />
              {activeRun && !isRunning && onFork && (
                <button
                  type="button"
                  onClick={onFork}
                  className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                >
                  <GitFork className="h-3.5 w-3.5" /> Fork Run
                </button>
              )}
            </div>
          </div>

          <div className="flex items-end gap-2.5">
            <textarea
              rows={2}
              value={input}
              onChange={(e) => handleInputChange(e.target.value)}
              onPaste={(e) => void handlePaste(e)}
              onKeyDown={(e) => {
                if (mentionQuery !== null && mentionItems.length > 0) {
                  if (e.key === "ArrowDown") {
                    e.preventDefault();
                    setMentionIdx((i) => (i + 1) % mentionItems.length);
                    return;
                  }
                  if (e.key === "ArrowUp") {
                    e.preventDefault();
                    setMentionIdx((i) => (i - 1 + mentionItems.length) % mentionItems.length);
                    return;
                  }
                  if (e.key === "Enter" || e.key === "Tab") {
                    e.preventDefault();
                    selectMention(mentionItems[mentionIdx] ?? mentionItems[0]);
                    return;
                  }
                  if (e.key === "Escape") {
                    e.preventDefault();
                    setMentionQuery(null);
                    return;
                  }
                }
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSubmit();
                }
              }}
              placeholder={
                isRunning
                  ? "Steer active run mid-flight (Enter to inject before next turn)..."
                  : "Type @ to attach files, drag files/images here, or Ctrl+V screenshot... (Enter to send)"
              }
              className="flex-1 resize-none rounded-xl border border-line-strong bg-surface px-4 py-2.5 text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
            {isRunning && (
              <button
                type="button"
                onClick={onCancel}
                className="inline-flex h-11 items-center gap-1.5 rounded-xl bg-bad px-4 text-sm font-medium text-white hover:opacity-90"
              >
                <Square className="h-4 w-4" /> Stop
              </button>
            )}
            <button
              type="button"
              onClick={handleSubmit}
              className="inline-flex h-11 items-center gap-1.5 rounded-xl bg-accent px-5 text-sm font-semibold text-accent-ink transition hover:bg-accent-hover"
            >
              {isRunning ? <Compass className="h-4 w-4" /> : <Send className="h-4 w-4" />}
              {isRunning ? "Steer" : "Run"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
