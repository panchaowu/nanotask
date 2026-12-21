import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle, ArrowRightLeft, Bot, CheckCircle2, ChevronDown, ChevronRight,
  Clock, Copy, ExternalLink, FileDiff, FileOutput, FilePlus, FileText, FolderOpen, ListChecks,
  Search, Terminal, Trash2, Wrench,
} from "lucide-react";
import { ensureLanguageLoaded, highlightCodeSync } from "../theme/highlighter";
import { basename, describeTool, fileLanguage, type DiffLine, type TerminalResult, type ToolDisplay } from "./toolDisplay";
import { t } from "../i18n";

interface Props {
  toolName: string;
  argumentsObj: Record<string, unknown>;
  output: string;
  preview: string;
  durationMs: number;
  isError: boolean;
  turn: number;
  seq: number;
  onOpenFile?: (path: string, host?: string) => void;
}

const ICONS = {
  read: FileText, edit: FileDiff, write: FilePlus, move: FileOutput, delete: Trash2,
  terminal: Terminal, search: Search, directory: FolderOpen, agent: Bot, transfer: ArrowRightLeft,
  lint: ListChecks, other: Wrench,
};
const BADGE_TONES = {
  ok: "bg-ok/10 text-ok", bad: "bg-bad/10 text-bad", warn: "bg-warn/10 text-warn",
};
const DIFF_TONES = {
  add: "bg-ok/10 text-ok", remove: "bg-bad/10 text-bad", hunk: "bg-accent-soft text-accent", context: "text-ink-secondary",
};
const highlightLimit = 50_000;
const codeFrame = "max-h-72 overflow-auto rounded-lg border border-line bg-codebg";

function Code({ text, lang = "", error = false }: { text: string; lang?: string; error?: boolean }) {
  const [loadedLanguage, setLoadedLanguage] = useState("");
  const eligible = Boolean(lang && text && text.length <= highlightLimit);
  const html = useMemo(() => {
    void loadedLanguage;
    return eligible ? highlightCodeSync(text, lang) : null;
  }, [text, lang, loadedLanguage, eligible]);
  useEffect(() => {
    if (!eligible || html || loadedLanguage === lang) return;
    let cancelled = false;
    void ensureLanguageLoaded(lang).then((loaded) => {
      if (loaded && !cancelled) setLoadedLanguage(lang);
    });
    return () => { cancelled = true; };
  }, [eligible, html, lang, loadedLanguage]);
  return html ? (
    <div className={`nt-shiki ${codeFrame}`} dangerouslySetInnerHTML={{ __html: html }} />
  ) : (
    <pre className={`nt-code ${codeFrame} p-3 ${error ? "text-bad" : "text-ink-secondary"}`}>{text || "(empty)"}</pre>
  );
}

function CopyButton({ label, text }: { label: string; text: string }) {
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(""), 2000);
    return () => window.clearTimeout(timer);
  }, [message]);
  return (
    <span className="flex flex-wrap items-center gap-2">
      <button type="button" className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-accent hover:bg-accent-soft" onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setMessage("Copied");
        } catch {
          setMessage("Copy unavailable");
        }
      }}><Copy className="h-3 w-3" />{label}</button>
      <span role="status" className="text-xs text-ink-muted">{message}</span>
    </span>
  );
}

function TerminalBody({ terminal, output, host }: { terminal: TerminalResult; output: string; host?: string }) {
  return (
    <div className="overflow-hidden rounded-lg border border-line bg-codebg font-mono">
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-surface px-3 py-2 text-xs text-ink-muted">
        {terminal.cwd && <span className="break-all">{t("cwd: {path}", { path: terminal.cwd })}</span>}
        {host && <span className="break-all">{t("host: {name}", { name: host })}</span>}
        {terminal.command && <CopyButton label="Copy command" text={terminal.command} />}
        {output && <CopyButton label="Copy output" text={terminal.sections.map(({ text }) => text).join("\n") || output} />}
      </div>
      {terminal.command && <pre className="nt-code max-h-48 overflow-auto whitespace-pre-wrap break-all px-3 py-2 text-accent">$ {terminal.command}</pre>}
      {terminal.sections.map(({ label, text }) => (
        <div key={label} className="border-t border-line px-3 py-2">
          <div className={`text-xs font-semibold ${label === "[stderr]" ? "text-bad" : "text-ok"}`}>{label}</div>
          <pre className="nt-code max-h-72 overflow-auto whitespace-pre-wrap break-words text-ink-secondary">{text || "(empty)"}</pre>
        </div>
      ))}
      {!terminal.sections.length && <div className="px-3 py-2 text-xs text-ink-muted">{t("No captured output")}</div>}
    </div>
  );
}

function DiffBody({ diff }: { diff: DiffLine[] }) {
  return diff.length ? (
    <pre className={`nt-code ${codeFrame}`}>
      <code className="inline-block min-w-full align-top">
        {diff.map(({ kind, text }, i) => <span key={i} className={`block px-3 ${DIFF_TONES[kind]}`}>{text || " "}</span>)}
      </code>
    </pre>
  ) : <p className="text-xs text-ink-muted">{t("No line changes")}</p>;
}

function RawDetails({ args, output, isError }: { args: string; output?: string; isError: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)} className="rounded-lg border border-line px-3 py-2">
      <summary className="cursor-pointer text-xs font-medium text-ink-secondary">{output === undefined ? "Raw Arguments" : "Raw Arguments / Output"}</summary>
      <div className="mt-2 space-y-2">
        <Code text={args} lang="json" />
        {open && output !== undefined && <Code text={output} error={isError} />}
      </div>
    </details>
  );
}

export function LiveToolCard({ display, startedAt }: { display: ToolDisplay; startedAt?: string }) {
  const [observedAt] = useState(() => Date.now());
  const [now, setNow] = useState(observedAt);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const started = Date.parse(startedAt ?? "");
  const seconds = Math.max(0, Math.floor((now - (Number.isFinite(started) ? started : observedAt)) / 1000));
  const Icon = ICONS[display.kind];
  return (
    <div className="flex min-w-0 items-center gap-2.5 rounded-xl border border-accent/35 bg-surface px-4 py-2.5 text-xs">
      <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-accent motion-safe:animate-pulse" />
      <Icon aria-hidden="true" className="h-4 w-4 shrink-0 text-accent" />
      <span title={display.activity} className="min-w-0 flex-1 truncate font-medium text-ink">{display.activity}…</span>
      <span aria-label={`${seconds} seconds elapsed`} className="shrink-0 font-mono tabular-nums text-accent">{seconds}s</span>
    </div>
  );
}

export function ToolCallCard({ toolName, argumentsObj, output, preview, durationMs, isError, turn, seq, onOpenFile }: Props) {
  const [expanded, setExpanded] = useState(isError);
  const fullOutput = output || preview;
  const display = useMemo(() => describeTool(toolName, argumentsObj, fullOutput, isError), [toolName, argumentsObj, fullOutput, isError]);
  const Icon = ICONS[display.kind];
  const path = display.path;
  const snippet = preview.replace(/\s+/g, " ").slice(0, 90);
  const showPreview = !expanded && snippet && (display.kind === "read" || display.kind === "other");
  const specialized = Boolean(display.code || display.diff || display.terminal || display.rows);
  const args = expanded ? JSON.stringify(argumentsObj, null, 2) : "";
  return (
    <div className={`min-w-0 overflow-hidden rounded-xl border text-sm ${isError ? "border-bad/45 bg-bad/5" : "border-line bg-surface"}`}>
      <div className="flex min-w-0 items-start">
        <button type="button" aria-expanded={expanded} onClick={() => setExpanded((v) => !v)}
          className="flex min-w-0 flex-1 items-start gap-2.5 px-3 py-2.5 text-left hover:bg-surface-hover">
          {expanded ? <ChevronDown aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" /> : <ChevronRight aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />}
          <Icon aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
          <span className="flex min-w-0 flex-1 flex-col gap-1">
            <span className="flex min-w-0 items-center gap-2">
              <span title={path || display.title} className={`truncate font-semibold text-ink ${display.kind === "terminal" ? "font-mono" : ""}`}>{display.title}</span>
              {isError ? <AlertCircle aria-label={t("Failed")} className="h-3.5 w-3.5 shrink-0 text-bad" /> : <CheckCircle2 aria-hidden="true" className="h-3.5 w-3.5 shrink-0 text-ok" />}
            </span>
            <span className="flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-ink-muted">
              {display.badges.map(({ text, tone }, i) => <span key={i} title={text} className={`max-w-full truncate rounded border border-line px-1.5 ${tone ? BADGE_TONES[tone] : "bg-codebg"}`}>{text}</span>)}
              {durationMs > 0 && <span className="inline-flex items-center gap-1"><Clock aria-hidden="true" className="h-3 w-3" />{durationMs}ms</span>}
              <span>t{turn} · #{seq}</span>
            </span>
            {showPreview && <span className="truncate font-mono text-xs text-ink-muted">{snippet}</span>}
          </span>
        </button>
        {path && onOpenFile && (
          <button type="button" title={`Open ${path}${display.host ? ` on ${display.host}` : ""}`} onClick={() => onOpenFile(path, display.host)}
            className="m-2 inline-flex max-w-[35%] shrink-0 items-center gap-1 rounded-md border border-line bg-codebg px-1.5 py-1 font-mono text-[11px] text-accent hover:bg-accent-soft">
            <ExternalLink aria-hidden="true" className="h-3 w-3 shrink-0" /><span className="truncate">{basename(path)}</span>
          </button>
        )}
      </div>
      {expanded && (
        <div className="space-y-3 border-t border-line px-4 py-3">
          {display.code && <>
            <Code text={display.code.text} lang={fileLanguage(path ?? "")} />
            {display.code.note && <p className="text-xs text-ink-muted">{display.code.note}</p>}
          </>}
          {display.diff && <DiffBody diff={display.diff} />}
          {display.terminal && <TerminalBody terminal={display.terminal} output={fullOutput} host={display.host} />}
          {display.rows && <>
            <ul className="max-h-72 divide-y divide-line overflow-auto rounded-lg border border-line bg-codebg font-mono text-xs">
              {display.rows.length ? display.rows.map(({ label, detail }, i) => <li key={i} className="break-words px-3 py-1.5 text-ink"><span className="font-medium text-accent">{label}</span>{detail !== undefined && <span className="ml-3 whitespace-pre-wrap text-ink-secondary">{detail}</span>}</li>) : <li className="px-3 py-1.5 text-ink-muted">{t("No results")}</li>}
            </ul>
            {display.note && <p className="text-xs text-ink-muted">{display.note}</p>}
          </>}
          {(!specialized || (isError && !display.terminal)) && <>
            <p className="text-xs font-semibold text-ink-muted">{isError ? "Error Output" : "Output"}</p>
            <Code text={fullOutput} lang={/^\s*[[{]/.test(fullOutput) ? "json" : ""} error={isError} />
          </>}
          <RawDetails args={args} output={specialized && (!isError || display.terminal) ? fullOutput : undefined} isError={isError} />
        </div>
      )}
    </div>
  );
}
