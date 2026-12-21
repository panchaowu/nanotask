import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckSquare,
  Columns2,
  ExternalLink,
  FileDiff,
  MessageSquarePlus,
  RefreshCw,
  RotateCcw,
  Rows2,
  Square,
} from "lucide-react";
import { ensureLanguageLoaded, highlightCodeSync } from "../theme/highlighter";
import { t } from "../i18n";

export interface ChangedFile {
  path: string;
  status: string;
  language: string;
  added: number;
  removed: number;
  diff: string;
}

interface DiffRow {
  kind: "hunk" | "context" | "add" | "del";
  oldLine: number | null;
  newLine: number | null;
  text: string;
}

interface SplitPair {
  left: DiffRow | null;
  right: DiffRow | null;
}

interface Props {
  hostId: string;
  token: string;
  refreshNonce: number;
  onOpenFile: (path: string) => void;
  onReviewComment: (commentPrompt: string, sendImmediately: boolean) => void;
  onReverted: () => void;
}

function parseUnifiedDiff(diff: string): DiffRow[] {
  const rows: DiffRow[] = [];
  let oldLn = 0;
  let newLn = 0;

  for (const line of diff.split("\n")) {
    if (line.startsWith("diff ") || line.startsWith("index ") || line.startsWith("--- ") || line.startsWith("+++ ")) {
      continue;
    }
    if (line.startsWith("@@")) {
      const m = /@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
      if (m) {
        oldLn = Number(m[1]);
        newLn = Number(m[2]);
      }
      rows.push({ kind: "hunk", oldLine: null, newLine: null, text: line });
      continue;
    }
    if (line.startsWith("+")) {
      rows.push({ kind: "add", oldLine: null, newLine: newLn++, text: line.slice(1) });
    } else if (line.startsWith("-")) {
      rows.push({ kind: "del", oldLine: oldLn++, newLine: null, text: line.slice(1) });
    } else if (line.startsWith(" ")) {
      rows.push({ kind: "context", oldLine: oldLn++, newLine: newLn++, text: line.slice(1) });
    }
  }
  return rows;
}

function toSplitPairs(rows: DiffRow[]): SplitPair[] {
  const pairs: SplitPair[] = [];
  let i = 0;
  while (i < rows.length) {
    const r = rows[i];
    if (r.kind === "hunk" || r.kind === "context") {
      pairs.push({ left: r, right: r });
      i += 1;
      continue;
    }
    const dels: DiffRow[] = [];
    const adds: DiffRow[] = [];
    while (i < rows.length && rows[i].kind === "del") dels.push(rows[i++]);
    while (i < rows.length && rows[i].kind === "add") adds.push(rows[i++]);
    const maxLen = Math.max(dels.length, adds.length);
    for (let k = 0; k < maxLen; k++) {
      pairs.push({ left: dels[k] ?? null, right: adds[k] ?? null });
    }
  }
  return pairs;
}

function highlightSingleLine(code: string, lang: string): string | null {
  if (!lang || !code) return null;
  const html = highlightCodeSync(code, lang);
  if (!html) return null;
  const m = /<span class="line">([\s\S]*?)<\/span>/.exec(html);
  return m ? m[1] : null;
}

export function DiffAuditPanel({
  hostId,
  token,
  refreshNonce,
  onOpenFile,
  onReviewComment,
  onReverted,
}: Props) {
  const [branch, setBranch] = useState("");
  const [isGitRepo, setIsGitRepo] = useState(true);
  const [files, setFiles] = useState<ChangedFile[]>([]);
  const [selectedPath, setSelectedPath] = useState("");
  const [viewMode, setViewMode] = useState<"unified" | "split">("split");
  const [reviewed, setReviewed] = useState<Record<string, boolean>>({});
  const [confirmRevert, setConfirmRevert] = useState<string | null>(null);
  const [commentTarget, setCommentTarget] = useState<{ line: number; code: string } | null>(null);
  const [commentDraft, setCommentDraft] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [langTick, setLangTick] = useState(0);

  const loadChanges = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const resp = await fetch(`/api/workspace/changes?host_id=${encodeURIComponent(hostId)}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      const data = (await resp.json()) as {
        is_git_repo?: boolean;
        branch?: string;
        files?: ChangedFile[];
        error?: string;
      };
      if (!resp.ok) {
        setError(data.error || `HTTP ${resp.status}`);
        return;
      }
      setIsGitRepo(Boolean(data.is_git_repo));
      setBranch(data.branch ?? "");
      const list = data.files ?? [];
      setFiles(list);
      setSelectedPath((prev) =>
        list.some((f) => f.path === prev) ? prev : list[0]?.path ?? ""
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [hostId, token]);

  useEffect(() => {
    void loadChanges();
  }, [loadChanges, refreshNonce]);

  const activeFile = useMemo(
    () => files.find((f) => f.path === selectedPath) ?? files[0] ?? null,
    [files, selectedPath]
  );

  useEffect(() => {
    if (!activeFile?.language) return;
    let cancelled = false;
    void ensureLanguageLoaded(activeFile.language).then((loaded) => {
      if (loaded && !cancelled) setLangTick((n) => n + 1);
    });
    return () => {
      cancelled = true;
    };
  }, [activeFile?.language]);

  const rows = useMemo(() => (activeFile ? parseUnifiedDiff(activeFile.diff) : []), [activeFile]);
  const splitPairs = useMemo(() => toSplitPairs(rows), [rows]);

  const totalAdded = files.reduce((s, f) => s + f.added, 0);
  const totalRemoved = files.reduce((s, f) => s + f.removed, 0);
  const reviewedCount = files.filter((f) => reviewed[f.path]).length;

  const doRevert = async (f: ChangedFile) => {
    setError(null);
    try {
      const resp = await fetch("/api/workspace/revert", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ host_id: hostId, path: f.path, status: f.status }),
      });
      const data = (await resp.json()) as { ok?: boolean; error?: string };
      if (!resp.ok || !data.ok) {
        setError(data.error || `Revert failed (HTTP ${resp.status})`);
        return;
      }
      setConfirmRevert(null);
      await loadChanges();
      onReverted();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const submitComment = (sendNow: boolean) => {
    if (!activeFile || !commentTarget || !commentDraft.trim()) return;
    const formatted =
      `Review comment on \`${activeFile.path}:L${commentTarget.line}\`:\n` +
      `> \`${commentTarget.code.trim()}\`\n\n${commentDraft.trim()}`;
    onReviewComment(formatted, sendNow);
    setCommentTarget(null);
    setCommentDraft("");
  };

  const renderCodeCell = (text: string, lang: string) => {
    void langTick;
    const hl = highlightSingleLine(text, lang);
    if (hl) {
      return <span dangerouslySetInnerHTML={{ __html: hl }} />;
    }
    return <span>{text || " "}</span>;
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Audit Header Bar */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2.5 text-xs">
        <div className="flex items-center gap-3">
          <span className="flex items-center gap-1.5 text-sm font-semibold text-ink">
            <FileDiff className="h-4 w-4 text-accent" />
            {t("Changes Audit")}
          </span>
          {branch && (
            <span className="rounded-md border border-line bg-codebg px-2 py-0.5 font-mono text-ink-secondary">
              {branch}
            </span>
          )}
          <span className="font-mono text-ok">+{totalAdded}</span>
          <span className="font-mono text-bad">-{totalRemoved}</span>
          {files.length > 0 && (
            <span className="text-ink-muted">
              Reviewed {reviewedCount}/{files.length}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <div className="flex rounded-lg border border-line bg-canvas p-0.5">
            <button
              type="button"
              onClick={() => setViewMode("unified")}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition ${
                viewMode === "unified"
                  ? "bg-accent text-accent-ink"
                  : "text-ink-secondary hover:text-ink"
              }`}
            >
              <Rows2 className="h-3.5 w-3.5" /> {t("Unified")}
            </button>
            <button
              type="button"
              onClick={() => setViewMode("split")}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition ${
                viewMode === "split"
                  ? "bg-accent text-accent-ink"
                  : "text-ink-secondary hover:text-ink"
              }`}
            >
              <Columns2 className="h-3.5 w-3.5" /> {t("Split")}
            </button>
          </div>
          <button
            type="button"
            title={t("Refresh Git changes")}
            onClick={() => void loadChanges()}
            className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">{error}</div>
      )}

      {!isGitRepo ? (
        <div className="flex flex-1 items-center justify-center p-8 text-sm text-ink-muted">
          {t("Target workspace is not a Git repository. Switch to the Files tab to inspect files directly.")}
        </div>
      ) : files.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-8 text-center">
          <div className="space-y-1.5 rounded-2xl border border-dashed border-line-strong bg-surface/40 px-8 py-6">
            <div className="text-sm font-semibold text-ink">{t("Working Tree Clean")}</div>
            <div className="text-xs text-ink-muted">
              {t("No uncommitted code modifications on")} <code className="font-mono">{hostId}</code>.
            </div>
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          {/* Changed Files Rail */}
          <div className="max-h-48 shrink-0 space-y-1 overflow-y-auto border-b border-line bg-sidebar p-2.5 lg:max-h-none lg:w-64 lg:border-b-0 lg:border-r">
            {files.map((f) => {
              const selected = activeFile?.path === f.path;
              const isReviewed = Boolean(reviewed[f.path]);
              const awaitingConfirm = confirmRevert === f.path;
              return (
                <div
                  key={f.path}
                  className={`rounded-xl border p-2 text-xs transition ${
                    selected
                      ? "border-accent/50 bg-accent-soft text-ink"
                      : "border-transparent bg-surface/40 text-ink-secondary hover:bg-surface-hover"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedPath(f.path);
                        setCommentTarget(null);
                      }}
                      className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                    >
                      <span
                        className={`font-mono font-bold ${
                          f.status === "M"
                            ? "text-warn"
                            : f.status === "D"
                            ? "text-bad"
                            : "text-ok"
                        }`}
                      >
                        {f.status}
                      </span>
                      <span className="truncate font-mono">{f.path}</span>
                    </button>
                    <button
                      type="button"
                      title={isReviewed ? "Mark unreviewed" : "Mark reviewed"}
                      onClick={() =>
                        setReviewed((prev) => ({ ...prev, [f.path]: !prev[f.path] }))
                      }
                      className="text-ink-muted hover:text-ok"
                    >
                      {isReviewed ? (
                        <CheckSquare className="h-3.5 w-3.5 text-ok" />
                      ) : (
                        <Square className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>

                  <div className="mt-1.5 flex items-center justify-between text-[11px]">
                    <span className="font-mono">
                      <span className="text-ok">+{f.added}</span>{" "}
                      <span className="text-bad">-{f.removed}</span>
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        title={t("Open in File Editor")}
                        onClick={() => onOpenFile(f.path)}
                        className="rounded p-0.5 text-ink-muted hover:bg-surface hover:text-ink"
                      >
                        <ExternalLink className="h-3 w-3" />
                      </button>
                      {awaitingConfirm ? (
                        <button
                          type="button"
                          onClick={() => void doRevert(f)}
                          className="rounded bg-bad px-1.5 py-0.5 text-[10px] font-semibold text-white"
                        >
                          {t("Confirm Revert")}
                        </button>
                      ) : (
                        <button
                          type="button"
                          title={t("Revert file")}
                          onClick={() => setConfirmRevert(f.path)}
                          className="rounded p-0.5 text-ink-muted hover:bg-surface hover:text-bad"
                        >
                          <RotateCcw className="h-3 w-3" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Diff Code Viewport */}
          <div className="min-h-0 flex-1 overflow-auto bg-codebg">
            {activeFile && (
              <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-surface/95 px-4 py-2 text-xs backdrop-blur-xs">
                <span className="font-mono font-medium text-ink">{activeFile.path}</span>
                <span className="text-ink-muted">
                  {t("Hover any line and click")} <strong>+</strong> {t("to send an inline review comment to AI")}
                </span>
              </div>
            )}

            {commentTarget && activeFile && (
              <div className="border-b border-accent/40 bg-surface p-3.5 text-xs">
                <div className="mb-1.5 font-medium text-ink">
                  Review comment on{" "}
                  <code className="font-mono text-accent">
                    {activeFile.path}:L{commentTarget.line}
                  </code>
                </div>
                <textarea
                  rows={2}
                  value={commentDraft}
                  onChange={(e) => setCommentDraft(e.target.value)}
                  placeholder={t("Describe what should be fixed or improved on this line...")}
                  className="w-full rounded-lg border border-line-strong bg-canvas p-2.5 text-xs text-ink focus:border-accent focus:outline-none"
                />
                <div className="mt-2 flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setCommentTarget(null)}
                    className="rounded-lg border border-line px-3 py-1 text-ink-secondary hover:bg-surface-hover"
                  >
                    {t("Cancel")}
                  </button>
                  <button
                    type="button"
                    onClick={() => submitComment(false)}
                    className="rounded-lg border border-accent/40 bg-accent-soft px-3 py-1 font-medium text-accent hover:opacity-90"
                  >
                    {t("Insert to Composer")}
                  </button>
                  <button
                    type="button"
                    onClick={() => submitComment(true)}
                    className="rounded-lg bg-accent px-3 py-1 font-semibold text-accent-ink hover:bg-accent-hover"
                  >
                    {t("Send to AI Now")}
                  </button>
                </div>
              </div>
            )}

            {viewMode === "unified" ? (
              <div className="nt-code py-2">
                {rows.map((row, idx) => {
                  const bg =
                    row.kind === "add"
                      ? "bg-ok/12"
                      : row.kind === "del"
                      ? "bg-bad/12"
                      : row.kind === "hunk"
                      ? "bg-accent-soft text-accent"
                      : "";
                  const prefix = row.kind === "add" ? "+" : row.kind === "del" ? "-" : " ";
                  const lineRef = row.newLine ?? row.oldLine;
                  return (
                    <div key={idx} className={`group flex items-start px-2 ${bg}`}>
                      <span className="w-10 shrink-0 select-none pr-2 text-right text-xs text-ink-muted">
                        {row.oldLine ?? ""}
                      </span>
                      <span className="w-10 shrink-0 select-none pr-2 text-right text-xs text-ink-muted">
                        {row.newLine ?? ""}
                      </span>
                      <span className="w-5 shrink-0 select-none">
                        {row.kind !== "hunk" && lineRef !== null && (
                          <button
                            type="button"
                            title={t("Add inline review comment")}
                            onClick={() => setCommentTarget({ line: lineRef, code: row.text })}
                            className="rounded text-accent opacity-0 hover:bg-accent-soft group-hover:opacity-100"
                          >
                            <MessageSquarePlus className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </span>
                      <span className="w-4 shrink-0 select-none font-bold text-ink-muted">
                        {row.kind === "hunk" ? "" : prefix}
                      </span>
                      <span className="flex-1 whitespace-pre">
                        {row.kind === "hunk"
                          ? row.text
                          : renderCodeCell(row.text, activeFile?.language ?? "")}
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="nt-code py-2">
                {splitPairs.map((pair, idx) => {
                  if (pair.left?.kind === "hunk") {
                    return (
                      <div key={idx} className="bg-accent-soft px-4 py-0.5 text-xs text-accent">
                        {pair.left.text}
                      </div>
                    );
                  }
                  const leftBg = pair.left?.kind === "del" ? "bg-bad/12" : "";
                  const rightBg = pair.right?.kind === "add" ? "bg-ok/12" : "";
                  const rightRef = pair.right?.newLine ?? pair.left?.oldLine ?? null;
                  return (
                    <div key={idx} className="group grid grid-cols-2 border-b border-line/20">
                      <div className={`flex overflow-x-auto border-r border-line px-2 ${leftBg}`}>
                        <span className="w-10 shrink-0 select-none pr-2 text-right text-xs text-ink-muted">
                          {pair.left?.oldLine ?? ""}
                        </span>
                        <span className="flex-1 whitespace-pre">
                          {pair.left
                            ? renderCodeCell(pair.left.text, activeFile?.language ?? "")
                            : " "}
                        </span>
                      </div>
                      <div className={`flex overflow-x-auto px-2 ${rightBg}`}>
                        <span className="w-10 shrink-0 select-none pr-2 text-right text-xs text-ink-muted">
                          {pair.right?.newLine ?? ""}
                        </span>
                        <span className="w-5 shrink-0 select-none">
                          {rightRef !== null && (
                            <button
                              type="button"
                              title={t("Add inline review comment")}
                              onClick={() =>
                                setCommentTarget({
                                  line: rightRef,
                                  code: pair.right?.text ?? pair.left?.text ?? "",
                                })
                              }
                              className="rounded text-accent opacity-0 hover:bg-accent-soft group-hover:opacity-100"
                            >
                              <MessageSquarePlus className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </span>
                        <span className="flex-1 whitespace-pre">
                          {pair.right
                            ? renderCodeCell(pair.right.text, activeFile?.language ?? "")
                            : " "}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
