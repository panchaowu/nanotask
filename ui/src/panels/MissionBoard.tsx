import {
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Compass,
  ExternalLink,
  HelpCircle,
  Lightbulb,
  ListChecks,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { useState } from "react";
import type { MissionView, TodoItemView } from "../generated/protocol";

interface BoardProps {
  mission: MissionView;
  defaultExpanded?: boolean;
  onOpenMissionPanel?: () => void;
}

type FindingTab = "discoveries" | "dead_ends" | "questions" | "replans";

export function MissionBoard({
  mission,
  defaultExpanded = true,
  onOpenMissionPanel,
}: BoardProps) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [tab, setTab] = useState<FindingTab>("discoveries");

  const totalPhases = mission.phases.length;
  const donePhases = mission.phases.filter((p) => p.status === "completed").length;
  const activeIdx = mission.phases.findIndex((p) => p.status === "in_progress");
  const activePhase = activeIdx >= 0 ? mission.phases[activeIdx] : null;
  const phaseBadge = activePhase
    ? `Phase ${activeIdx + 1}/${totalPhases} · ${activePhase.title}`
    : totalPhases > 0
      ? `${donePhases}/${totalPhases} phases complete`
      : mission.goal || "Mission Active";

  const hasFindings =
    mission.discoveries.length > 0 ||
    mission.dead_ends.length > 0 ||
    mission.open_questions.length > 0 ||
    mission.replan_log.length > 0;

  return (
    <div
      data-testid="mission-board"
      className="overflow-hidden rounded-xl border border-accent/35 bg-surface text-xs"
    >
      {/* Compact 1-line summary header */}
      <div className="flex w-full items-center justify-between gap-2 px-3 py-2 transition hover:bg-surface-hover">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          <Compass className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate font-semibold text-ink">{phaseBadge}</span>
        </button>
        <div className="flex shrink-0 items-center gap-1.5 font-mono text-[11px] text-ink-muted">
          {mission.discoveries.length > 0 && (
            <span className="rounded bg-ok/15 px-1.5 py-0.5 text-ok">
              {mission.discoveries.length} findings
            </span>
          )}
          {mission.dead_ends.length > 0 && (
            <span className="rounded bg-bad/15 px-1.5 py-0.5 text-bad">
              {mission.dead_ends.length} ruled out
            </span>
          )}
          {mission.replan_log.length > 0 && (
            <span className="hidden rounded bg-accent-soft px-1.5 py-0.5 text-accent sm:inline">
              replanned ×{mission.replan_log.length}
            </span>
          )}
          {onOpenMissionPanel && (
            <button
              type="button"
              onClick={onOpenMissionPanel}
              title="Open full Mission Board in main workbench"
              className="inline-flex items-center gap-1 rounded border border-line bg-canvas px-1.5 py-0.5 font-sans text-[11px] text-ink-secondary hover:border-accent hover:text-accent"
            >
              <ExternalLink className="h-3 w-3" /> Board
            </button>
          )}
        </div>
      </div>

      {expanded && (
        <div className="max-h-72 space-y-3 overflow-y-auto border-t border-line px-3.5 py-3">
          {mission.goal && (
            <div className="text-xs text-ink-secondary">
              <span className="font-semibold text-ink">Goal: </span>
              {mission.goal}
            </div>
          )}

          {mission.phases.length > 0 && (
            <div className="space-y-1.5">
              {mission.phases.map((p, idx) => {
                const isDone = p.status === "completed";
                const isActive = p.status === "in_progress";
                const isSkipped = p.status === "skipped";
                return (
                  <div
                    key={p.id}
                    className={`rounded-lg border px-3 py-2 ${
                      isActive
                        ? "border-accent/45 bg-accent-soft/50"
                        : "border-line bg-canvas/60"
                    }`}
                  >
                    <div className="flex items-start gap-2">
                      {isDone ? (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ok" />
                      ) : isActive ? (
                        <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
                      ) : (
                        <Circle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" />
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <span className="font-mono text-[10px] text-ink-muted">P{idx + 1}</span>
                          <span
                            className={`font-medium ${
                              isDone || isSkipped
                                ? "text-ink-muted"
                                : isActive
                                  ? "text-ink"
                                  : "text-ink-secondary"
                            } ${isSkipped ? "line-through" : ""}`}
                          >
                            {p.title}
                          </span>
                        </div>
                        {isDone && p.outcome && (
                          <div className="mt-0.5 text-[11px] text-ok">{p.outcome}</div>
                        )}
                        {!isDone && p.objective && (
                          <div className="mt-0.5 text-[11px] text-ink-muted">{p.objective}</div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {hasFindings && (
            <div className="space-y-2 border-t border-line pt-2.5">
              <div className="flex flex-wrap gap-1">
                {mission.discoveries.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setTab("discoveries")}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
                      tab === "discoveries"
                        ? "bg-accent text-accent-ink"
                        : "bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <Lightbulb className="h-3 w-3" /> Discoveries ({mission.discoveries.length})
                  </button>
                )}
                {mission.dead_ends.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setTab("dead_ends")}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
                      tab === "dead_ends"
                        ? "bg-accent text-accent-ink"
                        : "bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <Ban className="h-3 w-3" /> Dead Ends ({mission.dead_ends.length})
                  </button>
                )}
                {mission.open_questions.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setTab("questions")}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
                      tab === "questions"
                        ? "bg-accent text-accent-ink"
                        : "bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <HelpCircle className="h-3 w-3" /> Questions ({mission.open_questions.length})
                  </button>
                )}
                {mission.replan_log.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setTab("replans")}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
                      tab === "replans"
                        ? "bg-accent text-accent-ink"
                        : "bg-canvas text-ink-secondary hover:bg-surface-hover"
                    }`}
                  >
                    <RefreshCw className="h-3 w-3" /> Replans ({mission.replan_log.length})
                  </button>
                )}
              </div>

              <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-line bg-codebg p-2.5 text-[11px]">
                {tab === "discoveries" &&
                  mission.discoveries.map((d) => (
                    <div key={d.id} className="flex items-start justify-between gap-2 text-ink">
                      <span>
                        <span
                          className={`mr-1.5 rounded px-1 py-0.5 font-mono text-[10px] ${
                            d.status === "verified"
                              ? "bg-ok/15 text-ok"
                              : "bg-warn/15 text-warn"
                          }`}
                        >
                          {d.status}
                        </span>
                        {d.fact}
                      </span>
                      {d.evidence && (
                        <span className="shrink-0 font-mono text-[10px] text-ink-muted">
                          {d.evidence}
                        </span>
                      )}
                    </div>
                  ))}
                {tab === "dead_ends" &&
                  mission.dead_ends.map((de, i) => (
                    <div key={i} className="text-bad">
                      × {de}
                    </div>
                  ))}
                {tab === "questions" &&
                  mission.open_questions.map((q, i) => (
                    <div key={i} className="text-warn">
                      ? {q}
                    </div>
                  ))}
                {tab === "replans" &&
                  mission.replan_log.map((r, i) => (
                    <div key={i} className="text-ink-secondary">
                      ↻ {r}
                    </div>
                  ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

interface PanelProps {
  mission: MissionView | null;
  todos: TodoItemView[];
  runId: string;
  turn: number;
  status: string;
}

export function MissionPanel({ mission, todos, runId, turn, status }: PanelProps) {
  if (!mission && todos.length === 0) {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto p-6">
        <div
          className="mx-auto rounded-2xl border border-dashed border-line-strong bg-surface/50 p-10 text-center"
          style={{ maxWidth: "var(--nt-read-width)" }}
        >
          <Compass className="mx-auto h-9 w-9 text-accent opacity-80" />
          <h2 className="mt-3 text-base font-semibold text-ink">No Active Mission Board Yet</h2>
          <p className="mx-auto mt-1.5 max-w-lg text-xs leading-relaxed text-ink-muted">
            On multi-step or long-horizon exploration tasks, NanoTask dynamically maintains phases,
            verified discoveries (with evidence), ruled-out dead ends, and replans here via{" "}
            <code className="font-mono text-accent">mission_update</code>.
          </p>
        </div>
      </div>
    );
  }

  const totalPhases = mission?.phases.length ?? 0;
  const donePhases = mission?.phases.filter((p) => p.status === "completed").length ?? 0;
  const pct = totalPhases > 0 ? Math.round((donePhases / totalPhases) * 100) : 0;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-5">
      <div className="mx-auto w-full space-y-5" style={{ maxWidth: "var(--nt-read-width)" }}>
        {/* Header Card */}
        <div className="rounded-2xl border border-line bg-surface p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Compass className="h-5 w-5 text-accent" />
              <h2 className="text-base font-semibold text-ink">Mission Control &amp; Dynamic Plan</h2>
            </div>
            <div className="flex items-center gap-2 font-mono text-xs text-ink-muted">
              {runId && <span>{runId}</span>}
              {turn > 0 && <span>· Turn {turn}</span>}
              {status && (
                <span className="rounded-md border border-line bg-codebg px-2 py-0.5 text-ink-secondary">
                  {status}
                </span>
              )}
            </div>
          </div>

          {mission?.goal && (
            <p className="mt-2.5 text-sm leading-relaxed text-ink">{mission.goal}</p>
          )}

          {totalPhases > 0 && (
            <div className="mt-4 space-y-1.5">
              <div className="flex justify-between text-xs text-ink-muted">
                <span>
                  Phase Progress ({donePhases}/{totalPhases} completed)
                </span>
                <span className="font-mono">{pct}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-codebg">
                <div
                  className="h-full bg-ok transition-all"
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          )}
        </div>

        {/* Phase Roadmap */}
        {mission && mission.phases.length > 0 && (
          <div className="rounded-2xl border border-line bg-surface p-5">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Dynamic Phases ({mission.phases.length})
            </h3>
            <div className="space-y-2.5">
              {mission.phases.map((p, idx) => {
                const isDone = p.status === "completed";
                const isActive = p.status === "in_progress";
                const isSkipped = p.status === "skipped";
                return (
                  <div
                    key={p.id}
                    className={`rounded-xl border p-3.5 ${
                      isActive
                        ? "border-accent/50 bg-accent-soft/40"
                        : "border-line bg-canvas/70"
                    }`}
                  >
                    <div className="flex items-start gap-2.5">
                      {isDone ? (
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-ok" />
                      ) : isActive ? (
                        <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-accent" />
                      ) : (
                        <Circle className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />
                      )}
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span
                            className={`text-sm font-semibold ${
                              isSkipped ? "text-ink-muted line-through" : "text-ink"
                            }`}
                          >
                            Phase {idx + 1}: {p.title}
                          </span>
                          <span
                            className={`rounded px-2 py-0.5 font-mono text-[10px] uppercase ${
                              isDone
                                ? "bg-ok/15 text-ok"
                                : isActive
                                  ? "bg-accent/20 text-accent"
                                  : "bg-codebg text-ink-muted"
                            }`}
                          >
                            {p.status}
                          </span>
                        </div>
                        {p.objective && (
                          <div className="text-xs text-ink-secondary">
                            <span className="font-medium text-ink-muted">Objective: </span>
                            {p.objective}
                          </div>
                        )}
                        {p.outcome && (
                          <div className="text-xs text-ok">
                            <span className="font-medium">Outcome: </span>
                            {p.outcome}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Knowledge Grid: Discoveries + Dead Ends + Questions + Replans */}
        {mission && (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-2xl border border-line bg-surface p-4">
              <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-ok">
                <Lightbulb className="h-4 w-4" />
                Verified Discoveries &amp; Hypotheses ({mission.discoveries.length})
              </div>
              {mission.discoveries.length === 0 ? (
                <div className="text-xs text-ink-muted">No discoveries recorded yet.</div>
              ) : (
                <div className="space-y-2 text-xs">
                  {mission.discoveries.map((d) => (
                    <div
                      key={d.id}
                      className="rounded-xl border border-line bg-codebg p-2.5 text-ink"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span>{d.fact}</span>
                        <span
                          className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] ${
                            d.status === "verified"
                              ? "bg-ok/15 text-ok"
                              : "bg-warn/15 text-warn"
                          }`}
                        >
                          {d.status}
                        </span>
                      </div>
                      {d.evidence && (
                        <div className="mt-1 font-mono text-[11px] text-ink-muted">
                          Evidence: {d.evidence}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="space-y-4">
              <div className="rounded-2xl border border-line bg-surface p-4">
                <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-bad">
                  <Ban className="h-4 w-4" />
                  Ruled-Out Dead Ends ({mission.dead_ends.length})
                </div>
                {mission.dead_ends.length === 0 ? (
                  <div className="text-xs text-ink-muted">No dead ends recorded.</div>
                ) : (
                  <ul className="space-y-1.5 text-xs text-ink-secondary">
                    {mission.dead_ends.map((de, i) => (
                      <li
                        key={i}
                        className="rounded-lg border border-bad/25 bg-bad/5 px-3 py-2 text-bad"
                      >
                        × {de}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {(mission.open_questions.length > 0 || mission.replan_log.length > 0) && (
                <div className="rounded-2xl border border-line bg-surface p-4">
                  {mission.open_questions.length > 0 && (
                    <div className="mb-3">
                      <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-warn">
                        <HelpCircle className="h-3.5 w-3.5" />
                        Open Questions ({mission.open_questions.length})
                      </div>
                      <ul className="space-y-1 text-xs text-ink-secondary">
                        {mission.open_questions.map((q, i) => (
                          <li key={i}>? {q}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {mission.replan_log.length > 0 && (
                    <div>
                      <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-accent">
                        <RefreshCw className="h-3.5 w-3.5" />
                        Dynamic Replan Log ({mission.replan_log.length})
                      </div>
                      <ul className="space-y-1 text-xs text-ink-secondary">
                        {mission.replan_log.map((r, i) => (
                          <li key={i}>↻ {r}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Step Checklist (todos) */}
        {todos.length > 0 && (
          <div className="rounded-2xl border border-line bg-surface p-5">
            <div className="mb-3 flex items-center justify-between">
              <span className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink-muted">
                <ListChecks className="h-4 w-4 text-accent" />
                Step Checklist
              </span>
              <span className="font-mono text-xs text-ink-muted">
                {todos.filter((t) => t.status === "completed").length}/{todos.length} done
              </span>
            </div>
            <div className="space-y-2 text-xs">
              {todos.map((item) => (
                <div key={item.id} className="flex items-center gap-2">
                  {item.status === "completed" ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" />
                  ) : item.status === "in_progress" ? (
                    <Loader2 className="h-4 w-4 shrink-0 animate-spin text-accent" />
                  ) : (
                    <Circle className="h-4 w-4 shrink-0 text-ink-muted" />
                  )}
                  <span
                    className={
                      item.status === "completed"
                        ? "text-ink-muted line-through"
                        : "text-ink"
                    }
                  >
                    {item.content}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
