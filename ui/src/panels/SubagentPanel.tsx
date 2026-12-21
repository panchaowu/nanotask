import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  GitBranch,
  Loader2,
  Server,
  Square,
  Wrench,
  XCircle,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";
import type { RunView } from "../generated/protocol";
import { MarkdownView } from "./MarkdownView";
import { LiveToolCard, ToolCallCard } from "./ToolCallCard";
import { describeTool } from "./toolDisplay";
import { t } from "../i18n";

interface Props {
  runs: Record<string, RunView>;
  activeRunId: string;
  onSelectRun: (runId: string) => void;
  onCancelRun: (runId: string) => void;
  onOpenFile?: (path: string, host?: string) => void;
}

type TreeFilter = "all" | "children" | "running";

function StatusIcon({ status }: { status: string }) {
  if (status === "running" || status === "waiting_approval" || status === "waiting_human") {
    return <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-ok" />;
  }
  if (status === "completed") {
    return <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-ok" />;
  }
  if (status === "failed" || status === "cancelled" || status === "interrupted") {
    return <XCircle className="h-3.5 w-3.5 shrink-0 text-bad" />;
  }
  return <Bot className="h-3.5 w-3.5 shrink-0 text-ink-muted" />;
}

export function SubagentPanel({ runs, activeRunId, onSelectRun, onCancelRun, onOpenFile }: Props) {
  const [filter, setFilter] = useState<TreeFilter>("all");
  const [inspectedId, setInspectedId] = useState<string>("");
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});

  const allRuns = useMemo(() => Object.values(runs), [runs]);
  const childRuns = useMemo(
    () => allRuns.filter((r) => r.parent_run_id !== null),
    [allRuns]
  );
  const runningChildCount = useMemo(
    () => childRuns.filter((r) => r.status === "running").length,
    [childRuns]
  );

  // Build Parent -> Children adjacency map for true hierarchical tree rendering
  const childrenByParent = useMemo(() => {
    const map: Record<string, RunView[]> = {};
    for (const r of allRuns) {
      if (r.parent_run_id) {
        if (!map[r.parent_run_id]) map[r.parent_run_id] = [];
        map[r.parent_run_id].push(r);
      }
    }
    return map;
  }, [allRuns]);

  const roots = useMemo(() => {
    if (filter === "children") {
      return [...childRuns].reverse();
    }
    if (filter === "running") {
      return [...allRuns.filter((r) => r.status === "running")].reverse();
    }
    const topLevel = allRuns.filter(
      (r) => !r.parent_run_id || !runs[r.parent_run_id]
    );
    return [...topLevel].reverse();
  }, [allRuns, childRuns, filter, runs]);

  const selectedRun: RunView | null = useMemo(() => {
    if (inspectedId && runs[inspectedId]) return runs[inspectedId];
    if (childRuns.length > 0) {
      const runningChild = childRuns.find((c) => c.status === "running");
      if (runningChild) return runningChild;
      return childRuns[childRuns.length - 1];
    }
    if (activeRunId && runs[activeRunId]) return runs[activeRunId];
    return allRuns[allRuns.length - 1] ?? null;
  }, [inspectedId, runs, childRuns, activeRunId, allRuns]);

  const renderTreeNode = (run: RunView, depth: number) => {
    const kids = filter === "all" ? childrenByParent[run.run_id] ?? [] : [];
    const hasKids = kids.length > 0;
    const isCollapsed = Boolean(collapsed[run.run_id]);
    const isSelected = selectedRun?.run_id === run.run_id;
    const isChild = run.parent_run_id !== null;
    const isRunning = run.status === "running";

    return (
      <div key={run.run_id} className="space-y-0.5">
        <div
          style={{ paddingLeft: `${depth * 14}px` }}
          className="flex items-center gap-0.5"
        >
          {hasKids ? (
            <button
              type="button"
              onClick={() =>
                setCollapsed((prev) => ({ ...prev, [run.run_id]: !prev[run.run_id] }))
              }
              className="rounded p-0.5 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              {isCollapsed ? (
                <ChevronRight className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
          ) : (
            <span className="inline-block w-4 shrink-0" />
          )}

          <div
            className={`group flex min-w-0 flex-1 items-center justify-between gap-1.5 rounded-xl border px-2.5 py-2 text-xs transition ${
              isSelected
                ? "border-accent/50 bg-accent-soft text-ink"
                : "border-transparent bg-surface/60 text-ink-secondary hover:border-line hover:bg-surface-hover hover:text-ink"
            }`}
          >
            <button
              type="button"
              onClick={() => setInspectedId(run.run_id)}
              className="min-w-0 flex-1 text-left"
            >
              <div className="flex items-center gap-1.5">
                <StatusIcon status={run.status} />
                <span className="truncate font-mono font-semibold text-ink">
                  {run.role ? run.role : isChild ? "subagent" : "root"}
                </span>
                {run.background && (
                  <span className="inline-flex items-center gap-0.5 rounded bg-accent/15 px-1 py-0.5 font-mono text-[10px] text-accent">
                    <Zap className="h-2.5 w-2.5" /> async
                  </span>
                )}
              </div>
              <div className="mt-0.5 truncate text-[11px] text-ink-secondary">
                {run.user_prompt || run.run_id}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-ink-muted">
                <span>{run.host_id}</span>
                {run.model && <span>· {run.model}</span>}
                <span>· T{run.turn}</span>
                <span>· {run.tool_calls.length} tools</span>
              </div>
            </button>

            {isRunning && (
              <button
                type="button"
                title={t("Stop this subagent")}
                onClick={(e) => {
                  e.stopPropagation();
                  onCancelRun(run.run_id);
                }}
                className="shrink-0 rounded-md bg-bad/15 p-1 text-bad hover:bg-bad/25"
              >
                <Square className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {hasKids && !isCollapsed && (
          <div className="space-y-0.5">
            {kids.map((child) => renderTreeNode(child, depth + 1))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas md:flex-row">
      {/* Left Pane: Hierarchical Root -> Child Run Tree */}
      <div className="flex w-full shrink-0 flex-col border-b border-line bg-sidebar md:w-80 md:border-b-0 md:border-r">
        <div className="shrink-0 space-y-2 border-b border-line p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-ink">
              <GitBranch className="h-3.5 w-3.5 text-accent" />
              Run &amp; Subagent Tree
            </span>
            <div className="flex items-center gap-1.5 font-mono text-[11px]">
              {runningChildCount > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full bg-ok/15 px-2 py-0.5 text-ok">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ok" />
                  {runningChildCount} live
                </span>
              )}
              <span className="text-ink-muted">{childRuns.length} sub</span>
            </div>
          </div>

          <div className="grid grid-cols-3 gap-1 rounded-lg border border-line bg-canvas p-0.5 text-[11px]">
            {(
              [
                ["all", `All (${allRuns.length})`],
                ["children", `Sub (${childRuns.length})`],
                ["running", `Live (${allRuns.filter((r) => r.status === "running").length})`],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setFilter(id)}
                className={`rounded-md py-1 font-medium transition ${
                  filter === id
                    ? "bg-surface text-ink shadow-xs"
                    : "text-ink-muted hover:text-ink"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="min-h-0 flex-1 space-y-1 overflow-y-auto p-2">
          {roots.length === 0 ? (
            <div className="rounded-xl border border-dashed border-line-strong p-6 text-center text-xs text-ink-muted">
              {t("No matching runs yet. Ask the agent to spawn sync or async subagents across any device.")}
            </div>
          ) : (
            roots.map((r) => renderTreeNode(r, 0))
          )}
        </div>
      </div>

      {/* Right Pane: Live Subagent Inspector */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col bg-canvas">
        {!selectedRun ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center text-sm text-ink-muted">
            <GitBranch className="h-7 w-7 opacity-40" />
            <div>Select any root or subagent run from the tree to inspect live output &amp; tool calls.</div>
          </div>
        ) : (
          <>
            {/* Inspector Header Bar */}
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2.5 text-xs">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <StatusIcon status={selectedRun.status} />
                <span className="font-mono font-semibold text-ink">{selectedRun.run_id}</span>
                {selectedRun.role && (
                  <span className="rounded-md bg-accent-soft px-2 py-0.5 font-mono text-[11px] font-medium text-accent">
                    {selectedRun.role}
                  </span>
                )}
                {selectedRun.background && (
                  <span className="inline-flex items-center gap-0.5 rounded-md border border-accent/30 bg-accent/10 px-1.5 py-0.5 font-mono text-[10px] text-accent">
                    <Zap className="h-2.5 w-2.5" /> async
                  </span>
                )}
                <span className="inline-flex items-center gap-1 rounded-md border border-line bg-canvas px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                  <Server className="h-3 w-3 text-ok" /> {selectedRun.host_id}
                </span>
                {selectedRun.model && (
                  <span className="inline-flex items-center gap-1 rounded-md border border-line bg-canvas px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                    <Cpu className="h-3 w-3 text-accent" /> {selectedRun.model}
                  </span>
                )}
                <span className="font-mono text-[11px] text-ink-muted">
                  T{selectedRun.turn} · {selectedRun.context.occupancy_pct.toFixed(0)}% ctx ·{" "}
                  {selectedRun.context.cache_hit_pct.toFixed(0)}% cache
                </span>
              </div>

              <div className="flex items-center gap-1.5">
                {selectedRun.status === "running" && (
                  <button
                    type="button"
                    onClick={() => onCancelRun(selectedRun.run_id)}
                    className="inline-flex items-center gap-1 rounded-lg bg-bad/15 px-2.5 py-1 font-medium text-bad hover:bg-bad/25"
                  >
                    <Square className="h-3 w-3" /> {t("Stop")}
                  </button>
                )}
                {selectedRun.parent_run_id === null && (
                  <button
                    type="button"
                    onClick={() => onSelectRun(selectedRun.run_id)}
                    className="rounded-lg border border-line px-2.5 py-1 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    {t("Focus in Chat")}
                  </button>
                )}
              </div>
            </div>

            {/* Inspector Scrollable Body */}
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-5">
              {/* Assigned Prompt */}
              {selectedRun.user_prompt && (
                <div className="rounded-xl border border-line bg-usercard p-3.5">
                  <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                    {t("Assigned Task")}
                  </div>
                  <div className="whitespace-pre-wrap text-sm text-ink">
                    {selectedRun.user_prompt}
                  </div>
                </div>
              )}

              {/* Tool Calls */}
              {selectedRun.tool_calls.length > 0 && (
                <div className="space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-ink-muted">
                    <Wrench className="h-3.5 w-3.5 text-accent" />
                    Tool Calls ({selectedRun.tool_calls.length})
                  </div>
                  <div className="space-y-2">
                    {selectedRun.tool_calls.map((tc, idx) => tc.status === "running" && selectedRun.status === "running" ? (
                      <LiveToolCard key={tc.call_id} display={describeTool(tc.name, tc.arguments)} startedAt={tc.started_at} />
                    ) : (
                      <ToolCallCard
                        key={tc.call_id}
                        toolName={tc.name}
                        argumentsObj={tc.arguments}
                        output={tc.output}
                        preview={tc.preview}
                        durationMs={tc.duration_ms}
                        isError={tc.is_error}
                        turn={selectedRun.turn}
                        seq={idx + 1}
                        onOpenFile={onOpenFile && ((path, host) => onOpenFile(path, host || selectedRun.host_id))}
                      />
                    ))}
                  </div>
                </div>
              )}

              {/* Live Streaming Output */}
              {selectedRun.streaming_text && (
                <div className="rounded-xl border border-accent/40 bg-surface p-4">
                  <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-accent">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {t("Live Streaming Output")}
                  </div>
                  <MarkdownView content={selectedRun.streaming_text} />
                </div>
              )}

              {/* Final Report */}
              {selectedRun.final_text && (
                <div className="rounded-xl border border-line bg-surface p-4">
                  <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-muted">
                    {t("Final Report")}
                  </div>
                  <MarkdownView content={selectedRun.final_text} />
                </div>
              )}

              {/* Error */}
              {selectedRun.error && (
                <div className="rounded-xl border border-bad/40 bg-bad/10 p-3.5 font-mono text-xs text-bad">
                  {selectedRun.error}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
