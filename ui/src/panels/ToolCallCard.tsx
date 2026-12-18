import { useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronDown, ChevronRight, Clock, ExternalLink, Wrench } from "lucide-react";
import { highlightCodeSync } from "../theme/highlighter";

interface Props {
  toolName: string;
  argumentsObj: Record<string, unknown>;
  output: string;
  preview: string;
  durationMs: number;
  isError: boolean;
  turn: number;
  seq: number;
  onOpenFile?: (path: string) => void;
}

export function ToolCallCard({
  toolName,
  argumentsObj,
  output,
  preview,
  durationMs,
  isError,
  turn,
  seq,
  onOpenFile,
}: Props) {
  const [expanded, setExpanded] = useState(isError);
  const argsJson = useMemo(() => JSON.stringify(argumentsObj, null, 2), [argumentsObj]);
  const hasArgs = Object.keys(argumentsObj).length > 0;
  const targetPath =
    typeof argumentsObj.path === "string" && argumentsObj.path.trim() ? argumentsObj.path.trim() : "";
  const highlightedArgs = useMemo(
    () => (expanded && hasArgs ? highlightCodeSync(argsJson, "json") : null),
    [expanded, hasArgs, argsJson]
  );
  const fullOutput = output || preview;

  return (
    <div
      className={`overflow-hidden rounded-xl border text-sm transition ${
        isError ? "border-bad/45 bg-bad/5" : "border-line bg-surface"
      }`}
    >
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between px-4 py-2.5 text-left transition hover:bg-surface-hover"
      >
        <span className="flex min-w-0 items-center gap-2.5">
          {expanded ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-ink-muted" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-ink-muted" />
          )}
          <Wrench className="h-4 w-4 shrink-0 text-accent" />
          <span className="font-mono font-semibold text-ink">{toolName}</span>
          {isError ? (
            <AlertCircle className="h-4 w-4 shrink-0 text-bad" />
          ) : (
            <CheckCircle2 className="h-4 w-4 shrink-0 text-ok" />
          )}
          {!expanded && preview && (
            <span className="truncate font-mono text-xs text-ink-muted">
              {preview.replace(/\s+/g, " ").slice(0, 90)}
            </span>
          )}
        </span>
        <span className="ml-3 flex shrink-0 items-center gap-2 font-mono text-xs text-ink-muted">
          {targetPath && onOpenFile && (
            <span
              role="button"
              tabIndex={0}
              title={`Open ${targetPath}`}
              onClick={(e) => {
                e.stopPropagation();
                onOpenFile(targetPath);
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.stopPropagation();
                  onOpenFile(targetPath);
                }
              }}
              className="inline-flex items-center gap-1 rounded-md border border-line bg-codebg px-1.5 py-0.5 text-[11px] text-accent hover:bg-accent-soft"
            >
              <ExternalLink className="h-3 w-3" />
              {targetPath.split("/").pop()}
            </span>
          )}
          {durationMs > 0 && (
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3 w-3" />
              {durationMs}ms
            </span>
          )}
          <span>t{turn} · #{seq}</span>
        </span>
      </button>

      {expanded && (
        <div className="space-y-3 border-t border-line px-4 py-3">
          {hasArgs && (
            <div>
              <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Arguments
              </div>
              {highlightedArgs ? (
                <div
                  className="nt-shiki max-h-48 overflow-auto rounded-lg border border-line bg-codebg"
                  dangerouslySetInnerHTML={{ __html: highlightedArgs }}
                />
              ) : (
                <pre className="nt-code max-h-48 overflow-auto rounded-lg border border-line bg-codebg p-3 text-ink">
                  {argsJson}
                </pre>
              )}
            </div>
          )}
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-ink-muted">
              {isError ? "Error Output" : "Output"}
            </div>
            <pre
              className={`nt-code max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-codebg p-3 ${
                isError ? "text-bad" : "text-ink-secondary"
              }`}
            >
              {fullOutput || "(empty)"}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}
