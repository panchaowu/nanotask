import {
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Compass,
  HelpCircle,
  Lightbulb,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { useState } from "react";
import type { MissionView } from "../generated/protocol";

interface Props {
  mission: MissionView;
}

type FindingTab = "discoveries" | "dead_ends" | "questions" | "replans";

export function MissionBoard({ mission }: Props) {
  const [expanded, setExpanded] = useState(true);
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
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left transition hover:bg-surface-hover"
      >
        <span className="flex min-w-0 items-center gap-2">
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
          )}
          <Compass className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate font-semibold text-ink">{phaseBadge}</span>
        </span>
        <span className="flex shrink-0 items-center gap-2 font-mono text-[11px] text-ink-muted">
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
        </span>
      </button>

      {expanded && (
        <div className="space-y-3 border-t border-line px-4 py-3">
          {mission.goal && (
            <div className="text-xs text-ink-secondary">
              <span className="font-semibold text-ink">Goal: </span>
              {mission.goal}
            </div>
          )}

          {/* Dynamic Phase Timeline */}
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
                          <span className="font-mono text-[10px] text-ink-muted">
                            P{idx + 1}
                          </span>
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

          {/* Findings / Dead Ends / Open Questions / Replan Log */}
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
