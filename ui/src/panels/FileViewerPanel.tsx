import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  Copy,
  FileCode,
  FileDiff,
  MessageSquareQuote,
  Pencil,
  Save,
  X,
} from "lucide-react";
import { ensureLanguageLoaded, highlightCodeSync } from "../theme/highlighter";
import { MarkdownView } from "./MarkdownView";
import { t } from "../i18n";

type ViewMode = "source" | "preview";
const MARKDOWN_MODE_KEY = "nanotask.markdownFileMode";

function readMarkdownMode(): ViewMode {
  try {
    return window.localStorage.getItem(MARKDOWN_MODE_KEY) === "preview" ? "preview" : "source";
  } catch {
    return "source";
  }
}

interface FilePayload {
  path: string;
  size: number;
  truncated: boolean;
  is_binary: boolean;
  language: string;
  content: string;
}

interface Props {
  hostId: string;
  filePath: string;
  token: string;
  onAttachRange: (att: {
    kind: "file" | "range";
    label: string;
    path: string;
    start_line?: number;
    end_line?: number;
    content?: string;
    line_count?: number;
  }) => void;
  onFileSaved: () => void;
  onOpenChanges: () => void;
}

function findLineNumber(node: Node | null): number | null {
  let cur: Node | null = node;
  while (cur) {
    if (cur instanceof HTMLElement && cur.dataset.lineNo) {
      const n = Number(cur.dataset.lineNo);
      return Number.isNaN(n) ? null : n;
    }
    cur = cur.parentNode;
  }
  return null;
}

export function FileViewerPanel({
  hostId,
  filePath,
  token,
  onAttachRange,
  onFileSaved,
  onOpenChanges,
}: Props) {
  const [file, setFile] = useState<FilePayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveToast, setSaveToast] = useState("");
  const [copied, setCopied] = useState(false);
  const [selStart, setSelStart] = useState<number | null>(null);
  const [selEnd, setSelEnd] = useState<number | null>(null);
  const [langTick, setLangTick] = useState(0);
  const [mode, setMode] = useState<ViewMode>(readMarkdownMode);
  const isMarkdown = Boolean(!loading && file && !file.is_binary && /\.(md|markdown)$/i.test(filePath));
  const preview = isMarkdown && mode === "preview";

  const switchMode = (next: ViewMode) => {
    if (next === mode) return;
    setMode(next);
    setSelStart(null);
    setSelEnd(null);
    try {
      window.localStorage.setItem(MARKDOWN_MODE_KEY, next);
    } catch {
      // The current panel still switches when browser storage is unavailable.
    }
  };

  const loadFile = useCallback(async () => {
    if (!filePath) {
      setFile(null);
      return;
    }
    setLoading(true);
    setError(null);
    setEditing(false);
    setSelStart(null);
    setSelEnd(null);
    try {
      const resp = await fetch(
        `/api/workspace/file?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(filePath)}`,
        { headers: token ? { Authorization: `Bearer ${token}` } : {} }
      );
      const data = (await resp.json()) as FilePayload & { error?: string };
      if (!resp.ok) {
        setError(data.error || `HTTP ${resp.status}`);
        setFile(null);
        return;
      }
      setFile(data);
      setDraft(data.content);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [hostId, filePath, token]);

  useEffect(() => {
    void loadFile();
  }, [loadFile]);

  useEffect(() => {
    if (!file?.language || preview) return;
    let cancelled = false;
    void ensureLanguageLoaded(file.language).then((loaded) => {
      if (loaded && !cancelled) setLangTick((n) => n + 1);
    });
    return () => {
      cancelled = true;
    };
  }, [file?.language, preview]);

  const highlightedLines = useMemo(() => {
    void langTick;
    if (!file || file.is_binary || preview) return null;
    const html = file.language ? highlightCodeSync(file.content, file.language) : null;
    if (!html) return null;
    const matches = html.match(/<span class="line">[\s\S]*?<\/span>(?=\n|<\/code>)/g);
    return matches;
  }, [file, langTick, preview]);

  const rawLines = useMemo(() => (file ? file.content.split("\n") : []), [file]);

  const saveEdit = useCallback(async () => {
    if (!file) return;
    setSaving(true);
    setError(null);
    try {
      const resp = await fetch("/api/workspace/file", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ host_id: hostId, path: file.path, content: draft }),
      });
      const data = (await resp.json()) as { ok?: boolean; error?: string };
      if (!resp.ok || !data.ok) {
        setError(data.error || `Save failed (HTTP ${resp.status})`);
        return;
      }
      setFile({ ...file, content: draft });
      setEditing(false);
      setSaveToast("Saved");
      window.setTimeout(() => setSaveToast(""), 1800);
      onFileSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }, [file, draft, hostId, token, onFileSaved]);

  const handleLineClick = (lineNo: number, shiftKey: boolean) => {
    if (shiftKey && selStart !== null) {
      setSelEnd(lineNo);
    } else {
      setSelStart(lineNo);
      setSelEnd(lineNo);
    }
  };

  const rangeMin = !preview && selStart !== null && selEnd !== null ? Math.min(selStart, selEnd) : null;
  const rangeMax = !preview && selStart !== null && selEnd !== null ? Math.max(selStart, selEnd) : null;

  const quoteSelection = useCallback(() => {
    if (!file) return;
    const shortName = file.path.split("/").pop() || file.path;
    if (rangeMin !== null && rangeMax !== null) {
      const snippet = rawLines.slice(rangeMin - 1, rangeMax).join("\n");
      const label =
        rangeMin === rangeMax ? `${shortName}:L${rangeMin}` : `${shortName}:L${rangeMin}-L${rangeMax}`;
      onAttachRange({
        kind: "range",
        label,
        path: file.path,
        start_line: rangeMin,
        end_line: rangeMax,
        content: snippet,
        line_count: rangeMax - rangeMin + 1,
      });
      return;
    }
    onAttachRange({
      kind: "file",
      label: shortName,
      path: file.path,
      line_count: rawLines.length,
    });
  }, [file, rangeMin, rangeMax, rawLines, onAttachRange]);

  // Ctrl+L / Cmd+L shortcut attaches current selection or file directly to chat
  useEffect(() => {
    if (!file || file.is_binary || loading || (editing && !preview)) return;
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "l") {
        ev.preventDefault();
        quoteSelection();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [file, editing, loading, preview, quoteSelection]);

  const handleCodeMouseUp = () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.toString().trim()) return;
    const a = findLineNumber(sel.anchorNode);
    const b = findLineNumber(sel.focusNode);
    if (a !== null && b !== null) {
      setSelStart(Math.min(a, b));
      setSelEnd(Math.max(a, b));
    }
  };

  if (!filePath) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-center">
        <div className="max-w-md space-y-2 rounded-2xl border border-dashed border-line-strong bg-surface/40 p-8">
          <FileCode className="mx-auto h-8 w-8 text-accent" />
          <div className="text-base font-semibold text-ink">{t("Workspace File Viewer & Editor")}</div>
          <p className="text-sm text-ink-muted">
            Select any file from the left tree (Local or SSH) to view with Shiki highlighting, quote
            line ranges to AI, or quick-edit and save.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-4 py-2.5 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <FileCode className="h-4 w-4 shrink-0 text-accent" />
          <span className="truncate font-mono text-sm font-medium text-ink">{filePath}</span>
          {file?.language && (
            <span className="rounded-md border border-line bg-codebg px-1.5 py-0.5 font-mono text-[11px] text-ink-muted">
              {file.language}
            </span>
          )}
          {editing && draft !== file?.content && (
            <span className="rounded-full bg-warn/20 px-2 py-0.5 text-[11px] font-medium text-warn">
              {t("Unsaved")}
            </span>
          )}
          {saveToast && <span className="font-medium text-ok">{saveToast}</span>}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {isMarkdown && (
            <div role="group" aria-label={t("Markdown view")} className="inline-flex rounded-lg border border-line p-0.5">
              {(["source", "preview"] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={mode === option}
                  onClick={() => switchMode(option)}
                  className={`rounded-md px-2 py-1 font-medium ${mode === option ? "bg-accent-soft text-accent" : "text-ink-secondary hover:bg-surface-hover"}`}
                >
                  {option === "source" ? "Source" : "Preview"}
                </button>
              ))}
            </div>
          )}
          {!loading && (!editing || preview) && file && !file.is_binary && (
            <button
              type="button"
              onClick={quoteSelection}
              className="inline-flex items-center gap-1 rounded-lg bg-accent-soft px-2.5 py-1.5 font-medium text-accent hover:opacity-90"
            >
              <MessageSquareQuote className="h-3.5 w-3.5" />
              {rangeMin !== null
                ? `Ask AI (@L${rangeMin}${rangeMax && rangeMax !== rangeMin ? `-L${rangeMax}` : ""})`
                : "Quote to AI"}
            </button>
          )}
          {!loading && !editing && file && !file.is_binary && (
            <>
              <button
                type="button"
                onClick={onOpenChanges}
                className="inline-flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                <FileDiff className="h-3.5 w-3.5" /> {t("Diff")}
              </button>
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(file.path);
                  setCopied(true);
                  window.setTimeout(() => setCopied(false), 1200);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
              </button>
              {!file.truncated && (
                <button
                  type="button"
                  onClick={() => {
                    setDraft(file.content);
                    setEditing(true);
                    setMode("source");
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 font-medium text-ink hover:bg-surface-hover"
                >
                  <Pencil className="h-3.5 w-3.5" /> {t("Edit")}
                </button>
              )}
            </>
          )}

          {editing && (
            <>
              <button
                type="button"
                disabled={saving}
                onClick={() => void saveEdit()}
                className="inline-flex items-center gap-1 rounded-lg bg-accent px-3 py-1.5 font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" /> {saving ? "Saving..." : preview ? "Save" : "Save (Ctrl+S)"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setDraft(file?.content ?? "");
                  setEditing(false);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-line px-2.5 py-1.5 text-ink-secondary hover:bg-surface-hover"
              >
                <X className="h-3.5 w-3.5" /> {t("Cancel")}
              </button>
            </>
          )}
        </div>
      </div>

      {error && (
        <div className="border-b border-bad/40 bg-bad/10 px-4 py-2 text-xs text-bad">{error}</div>
      )}

      {loading && (
        <div className="p-6 text-sm text-ink-muted">{t("Loading {path}...", { path: filePath })}</div>
      )}

      {!loading && file?.is_binary && (
        <div className="p-6 text-sm text-ink-muted">
          Binary file ({file.size.toLocaleString()} bytes) cannot be rendered as UTF-8 text.
        </div>
      )}

      {!loading && file && !file.is_binary && file.truncated && (
        <div className="shrink-0 border-b border-warn/35 bg-warn/10 px-4 py-1.5 text-xs text-warn">
          {t("Only part of this file was loaded (read-only).")}
        </div>
      )}

      {preview && file && (
        <div className="min-h-0 flex-1 overflow-auto px-5 py-4">
          <MarkdownView content={editing ? draft : file.content} filePreview />
        </div>
      )}

      {!loading && file && !file.is_binary && editing && !preview && (
        <div className="min-h-0 flex-1 p-3">
          <textarea
            aria-label={t("File contents")}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
                e.preventDefault();
                void saveEdit();
              }
            }}
            spellCheck={false}
            className="nt-code h-full w-full resize-none rounded-xl border border-line-strong bg-codebg p-4 text-ink focus:border-accent focus:outline-none"
          />
        </div>
      )}

      {!loading && file && !file.is_binary && !editing && !preview && (
        <div
          onMouseUp={handleCodeMouseUp}
          className="relative min-h-0 flex-1 overflow-auto bg-codebg"
        >
          {rangeMin !== null && rangeMax !== null && (
            <div className="sticky top-2 z-10 flex justify-end px-4 pointer-events-none">
              <button
                type="button"
                onClick={quoteSelection}
                className="pointer-events-auto inline-flex items-center gap-1.5 rounded-full border border-accent/50 bg-surface/95 px-3.5 py-1.5 text-xs font-semibold text-accent shadow-lg backdrop-blur-xs transition hover:bg-accent hover:text-accent-ink"
              >
                <MessageSquareQuote className="h-3.5 w-3.5" />
                Add to Chat (@L{rangeMin}
                {rangeMax !== rangeMin ? `-L${rangeMax}` : ""} · Ctrl+L)
              </button>
            </div>
          )}
          <div className="nt-code py-2">
            {rawLines.map((line, idx) => {
              const lineNo = idx + 1;
              const selected =
                rangeMin !== null && rangeMax !== null && lineNo >= rangeMin && lineNo <= rangeMax;
              const lineHtml = highlightedLines && highlightedLines[idx] ? highlightedLines[idx] : null;
              return (
                <div
                  key={lineNo}
                  data-line-no={lineNo}
                  className={`flex px-2 ${selected ? "bg-accent-soft" : "hover:bg-surface-hover/50"}`}
                >
                  <button
                    type="button"
                    title={t("Click to quote line (Shift+Click for range)")}
                    onClick={(e) => handleLineClick(lineNo, e.shiftKey)}
                    className="w-12 shrink-0 select-none pr-3 text-right font-mono text-xs text-ink-muted hover:text-accent"
                  >
                    {lineNo}
                  </button>
                  {lineHtml ? (
                    <span
                      className="flex-1 whitespace-pre"
                      dangerouslySetInnerHTML={{ __html: lineHtml }}
                    />
                  ) : (
                    <span className="flex-1 whitespace-pre text-ink">{line || " "}</span>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
