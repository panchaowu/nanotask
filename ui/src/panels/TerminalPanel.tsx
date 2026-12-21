import { FitAddon } from "@xterm/addon-fit";
import { Terminal as XTerm } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import {
  ChevronDown,
  ChevronRight,
  Clock,
  Eraser,
  Folder,
  Infinity as InfinityIcon,
  Laptop,
  Maximize2,
  Minimize2,
  Paperclip,
  Plus,
  RefreshCw,
  Server,
  Sparkles,
  Square,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { HostView } from "../generated/protocol";
import { t as tr } from "../i18n";

export interface TerminalEntryView {
  terminal_id: string;
  kind: "pty" | "agent_bg" | "agent_exec";
  title: string;
  command: string;
  host_id: string;
  cwd: string;
  shell: string;
  pid: number;
  status: string;
  exit_code: number | null;
  elapsed_seconds?: number;
  output_bytes?: number;
  read_only: boolean;
}

interface Props {
  hostId: string;
  hosts: HostView[];
  token: string;
  isDrawer?: boolean;
  maximized?: boolean;
  onToggleMaximize?: () => void;
  onCloseDrawer?: () => void;
  onAttachOutput?: (label: string, content: string) => void;
  onRunningCountChange?: (runningCount: number) => void;
}

function readCssVar(name: string, fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return val || fallback;
}

function buildXtermTheme() {
  const isLight =
    typeof window !== "undefined" &&
    getComputedStyle(document.documentElement).colorScheme === "light";

  const bg = readCssVar("--nt-bg-code", isLight ? "#f4f1ea" : "#151413");
  const fg = readCssVar("--nt-ink-primary", isLight ? "#1f1d1a" : "#eceae4");
  const muted = readCssVar("--nt-ink-muted", isLight ? "#6b665c" : "#7d7a72");
  const accent = readCssVar("--nt-accent", isLight ? "#c65d3b" : "#d97757");
  const ok = readCssVar("--nt-success", isLight ? "#2a7b4f" : "#52b788");
  const warn = readCssVar("--nt-warning", isLight ? "#a16207" : "#e0a458");
  const bad = readCssVar("--nt-danger", isLight ? "#c53030" : "#e06c75");
  const surface = readCssVar("--nt-bg-surface", isLight ? "#ebe7de" : "#232220");

  return {
    background: bg,
    foreground: fg,
    cursor: fg,
    cursorAccent: bg,
    selectionBackground: isLight ? "rgba(198, 93, 59, 0.22)" : "rgba(217, 119, 87, 0.28)",
    black: isLight ? "#26231f" : surface,
    brightBlack: muted,
    red: bad,
    brightRed: bad,
    green: ok,
    brightGreen: ok,
    yellow: warn,
    brightYellow: warn,
    blue: isLight ? "#1d4ed8" : "#60a5fa",
    brightBlue: isLight ? "#2563eb" : "#93c5fd",
    magenta: isLight ? "#7e22ce" : "#c084fc",
    brightMagenta: isLight ? "#9333ea" : "#d8b4fe",
    cyan: isLight ? "#0e7490" : "#22d3ee",
    brightCyan: isLight ? "#0891b2" : "#67e8f9",
    white: isLight ? "#4b4740" : fg,
    brightWhite: isLight ? "#1f1d1a" : "#ffffff",
    accent,
  };
}

export interface TerminalSuggestion {
  label: string;
  insert_text: string;
  kind: "history" | "command" | "path";
  detail: string;
}

function loadHostHistory(hostId: string): string[] {
  try {
    const raw = window.localStorage.getItem(`nanotask.termHistory.${hostId}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function saveHostHistory(hostId: string, cmd: string): void {
  const clean = cmd.trim();
  if (!clean || clean.length < 2) return;
  try {
    const prev = loadHostHistory(hostId).filter((c) => c !== clean);
    const next = [clean, ...prev].slice(0, 100);
    window.localStorage.setItem(`nanotask.termHistory.${hostId}`, JSON.stringify(next));
  } catch {
    // ignore
  }
}

export function TerminalPanel({
  hostId,
  hosts,
  token,
  isDrawer = false,
  maximized = false,
  onToggleMaximize,
  onCloseDrawer,
  onAttachOutput,
  onRunningCountChange,
}: Props) {
  const [terminals, setTerminals] = useState<TerminalEntryView[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [spawnHostId, setSpawnHostId] = useState<string>(hostId || "local");
  const [showFinished, setShowFinished] = useState(false);
  const [creating, setCreating] = useState(false);
  const [errorMsg, setErrorMsg] = useState("");
  const [wsConnected, setWsConnected] = useState(false);
  const [suggestions, setSuggestions] = useState<TerminalSuggestion[]>([]);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const xtermRef = useRef<XTerm | null>(null);
  const fitRef = useRef<FitAddon | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const autoSpawnedRef = useRef(false);
  const readOnlyRef = useRef(false);
  const prevHostIdRef = useRef(hostId);
  const activeEntryRef = useRef<TerminalEntryView | null>(null);
  const replayingRef = useRef(false);
  const lineBufRef = useRef("");
  const completeTimerRef = useRef<number | null>(null);
  const suggestionsRef = useRef<TerminalSuggestion[]>([]);

  // Only sync spawnHostId when the sidebar's active hostId actually changes (never revert user's <select> choice!)
  useEffect(() => {
    if (prevHostIdRef.current !== hostId) {
      prevHostIdRef.current = hostId;
      if (hostId && hosts.some((h) => h.id === hostId)) {
        setSpawnHostId(hostId);
      }
    } else if (!hosts.some((h) => h.id === spawnHostId)) {
      setSpawnHostId("local");
    }
  }, [hostId, hosts, spawnHostId]);

  const authHeaders = useMemo(() => {
    const h: Record<string, string> = {};
    if (token) h.Authorization = `Bearer ${token}`;
    return h;
  }, [token]);

  const activeEntry = useMemo(
    () => terminals.find((t) => t.terminal_id === activeId) ?? null,
    [terminals, activeId]
  );

  useEffect(() => {
    activeEntryRef.current = activeEntry;
    readOnlyRef.current = Boolean(activeEntry?.read_only);
  }, [activeEntry]);

  useEffect(() => {
    suggestionsRef.current = suggestions;
  }, [suggestions]);

  const fetchCompletions = useCallback(
    async (line: string) => {
      const entry = activeEntryRef.current;
      if (!entry || entry.read_only) {
        setSuggestions([]);
        return;
      }
      const trimmed = line.trimStart();
      const historyMatches: TerminalSuggestion[] = [];
      if (trimmed) {
        const low = trimmed.toLowerCase();
        for (const cmd of loadHostHistory(entry.host_id)) {
          if (cmd.toLowerCase().startsWith(low) && cmd.toLowerCase() !== low) {
            historyMatches.push({
              label: cmd,
              insert_text: cmd.slice(trimmed.length),
              kind: "history",
              detail: "history",
            });
            if (historyMatches.length >= 3) break;
          }
        }
      }
      try {
        const resp = await fetch(
          `/api/terminals/${encodeURIComponent(entry.terminal_id)}/complete`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json", ...authHeaders },
            body: JSON.stringify({ line }),
          }
        );
        if (!resp.ok) {
          setSuggestions(historyMatches);
          return;
        }
        const data = (await resp.json()) as { suggestions?: TerminalSuggestion[] };
        const merged = [...historyMatches];
        const seen = new Set(merged.map((m) => m.label));
        for (const item of data.suggestions ?? []) {
          if (!seen.has(item.label)) {
            seen.add(item.label);
            merged.push(item);
          }
        }
        setSuggestions(merged.slice(0, 7));
      } catch {
        setSuggestions(historyMatches);
      }
    },
    [authHeaders]
  );

  const scheduleCompletions = useCallback(
    (line: string) => {
      if (completeTimerRef.current !== null) {
        window.clearTimeout(completeTimerRef.current);
      }
      if (!line.trim()) {
        setSuggestions([]);
        return;
      }
      completeTimerRef.current = window.setTimeout(() => {
        void fetchCompletions(line);
      }, 110);
    },
    [fetchCompletions]
  );

  const applySuggestion = useCallback(
    (item: TerminalSuggestion) => {
      const ws = wsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN || readOnlyRef.current) return;
      ws.send(JSON.stringify({ type: "input", data: item.insert_text }));
      lineBufRef.current += item.insert_text;
      xtermRef.current?.focus();
      scheduleCompletions(lineBufRef.current);
    },
    [scheduleCompletions]
  );

  const refreshTerminals = useCallback(async () => {
    try {
      const resp = await fetch("/api/terminals", { headers: authHeaders });
      if (!resp.ok) return;
      const data = (await resp.json()) as { terminals?: TerminalEntryView[] };
      const list = data.terminals ?? [];
      setTerminals(list);
      const running = list.filter((t) => t.status === "running").length;
      onRunningCountChange?.(running);
      setActiveId((prev) => {
        if (prev && list.some((t) => t.terminal_id === prev)) return prev;
        const firstActive = list.find((t) => t.kind === "pty" || t.status === "running");
        return firstActive?.terminal_id ?? list[0]?.terminal_id ?? "";
      });
    } catch {
      // ignore offline fixture / test fetch error
    }
  }, [authHeaders, onRunningCountChange]);

  const createNewTerminal = useCallback(
    async (targetHostId?: string) => {
      const chosenHost = targetHostId || spawnHostId || hostId || "local";
      setCreating(true);
      setErrorMsg("");
      try {
        const cols = xtermRef.current?.cols ?? 120;
        const rows = xtermRef.current?.rows ?? 24;
        const resp = await fetch("/api/terminals", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...authHeaders },
          body: JSON.stringify({ host_id: chosenHost, cols, rows }),
        });
        const data = (await resp.json()) as {
          ok?: boolean;
          terminal?: TerminalEntryView;
          error?: string;
        };
        if (!resp.ok || !data.terminal) {
          setErrorMsg(data.error || `Failed to start terminal on ${chosenHost} (${resp.status})`);
          return;
        }
        setTerminals((prev) => [...prev, data.terminal!]);
        setActiveId(data.terminal.terminal_id);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : String(err));
      } finally {
        setCreating(false);
      }
    },
    [authHeaders, hostId, spawnHostId]
  );

  const handleSelectDevice = useCallback(
    async (nextHostId: string) => {
      setSpawnHostId(nextHostId);
      const existing = terminals.find(
        (t) => t.kind === "pty" && t.host_id === nextHostId && t.status === "running"
      );
      if (existing) {
        setActiveId(existing.terminal_id);
        return;
      }
      await createNewTerminal(nextHostId);
    },
    [terminals, createNewTerminal]
  );

  // Sync dropdown display with whichever PTY shell the user clicks in the right-hand Shells rail
  const selectTerminal = useCallback((entry: TerminalEntryView) => {
    setActiveId(entry.terminal_id);
    if (entry.kind === "pty") {
      setSpawnHostId(entry.host_id);
    }
  }, []);

  const killOrDelete = useCallback(
    async (terminalId: string) => {
      try {
        await fetch(`/api/terminals/${encodeURIComponent(terminalId)}`, {
          method: "DELETE",
          headers: authHeaders,
        });
      } catch {
        // ignore
      }
      await refreshTerminals();
    },
    [authHeaders, refreshTerminals]
  );

  const clearFinished = useCallback(async () => {
    try {
      await fetch("/api/terminals/clear-finished", {
        method: "POST",
        headers: authHeaders,
      });
    } catch {
      // ignore
    }
    await refreshTerminals();
  }, [authHeaders, refreshTerminals]);

  useEffect(() => {
    void refreshTerminals();
    const timer = window.setInterval(() => {
      void refreshTerminals();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [refreshTerminals]);

  // Auto-open one local interactive PTY shell if no PTY shells exist yet in a real browser
  useEffect(() => {
    if (autoSpawnedRef.current || creating) return;
    if (terminals.some((t) => t.kind === "pty")) {
      autoSpawnedRef.current = true;
      return;
    }
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
      return;
    }
    const timer = window.setTimeout(() => {
      if (!autoSpawnedRef.current) {
        autoSpawnedRef.current = true;
        void createNewTerminal("local");
      }
    }, 400);
    return () => window.clearTimeout(timer);
  }, [terminals, creating, createNewTerminal]);

  // Mount xterm.js once into containerRef
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
      return;
    }

    const term = new XTerm({
      cursorBlink: true,
      fontSize: 13,
      lineHeight: 1.3,
      fontFamily: "var(--nt-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace)",
      scrollback: 5000,
      convertEol: false,
      theme: buildXtermTheme(),
    });
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(el);

    xtermRef.current = term;
    fitRef.current = fitAddon;

    const doFit = () => {
      try {
        fitAddon.fit();
        const ws = wsRef.current;
        if (ws && ws.readyState === WebSocket.OPEN && !readOnlyRef.current) {
          ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
        }
      } catch {
        // ignore layout race
      }
    };
    window.requestAnimationFrame(doFit);

    const dataDisp = term.onData((data) => {
      const ws = wsRef.current;
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      if (readOnlyRef.current || replayingRef.current) return;
      // Drop synthetic terminal DA/DSR/focus-report responses if any sneak through
      if (/^\x1b\[(\?[0-9;]*c|>[0-9;]*c|[0-9]+;[0-9]+R|[IO])$/.test(data)) return;
      ws.send(JSON.stringify({ type: "input", data }));

      // Track current input line for live history/command/path autocomplete
      if (data === "\r" || data === "\n") {
        const entry = activeEntryRef.current;
        if (entry && lineBufRef.current.trim()) {
          saveHostHistory(entry.host_id, lineBufRef.current);
        }
        lineBufRef.current = "";
        setSuggestions([]);
      } else if (data === "\x03" || data === "\x15" || data.startsWith("\x1b")) {
        lineBufRef.current = "";
        setSuggestions([]);
      } else if (data === "\x7f" || data === "\b") {
        lineBufRef.current = lineBufRef.current.slice(0, -1);
        scheduleCompletions(lineBufRef.current);
      } else if (data === "\t") {
        // Native shell tab completion handled by PTY; refresh smart hints too
        scheduleCompletions(lineBufRef.current);
      } else if (data.length > 0 && data.charCodeAt(0) >= 32) {
        lineBufRef.current += data;
        scheduleCompletions(lineBufRef.current);
      }
    });

    // Keep Tab inside terminal (never jump browser focus) & bind Ctrl+Space to smart autocomplete
    term.attachCustomKeyEventHandler((ev: KeyboardEvent) => {
      if (ev.type === "keydown" && ev.key === "Tab") {
        ev.preventDefault();
        return true;
      }
      if (ev.type === "keydown" && ev.ctrlKey && ev.code === "Space") {
        ev.preventDefault();
        const cur = suggestionsRef.current;
        if (cur.length > 0) {
          applySuggestion(cur[0]);
        } else {
          void fetchCompletions(lineBufRef.current);
        }
        return false;
      }
      return true;
    });

    const ro =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            window.requestAnimationFrame(doFit);
          })
        : null;
    ro?.observe(el);

    // Sync xterm palette immediately whenever theme / light-dark mode changes
    const mo =
      typeof MutationObserver !== "undefined"
        ? new MutationObserver(() => {
            term.options.theme = buildXtermTheme();
          })
        : null;
    mo?.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "style", "class"],
    });

    return () => {
      if (completeTimerRef.current !== null) {
        window.clearTimeout(completeTimerRef.current);
      }
      dataDisp.dispose();
      ro?.disconnect();
      mo?.disconnect();
      term.dispose();
      xtermRef.current = null;
      fitRef.current = null;
    };
  }, [applySuggestion, fetchCompletions, scheduleCompletions]);

  // Connect WebSocket whenever activeId changes
  useEffect(() => {
    lineBufRef.current = "";
    setSuggestions([]);
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    setWsConnected(false);

    const term = xtermRef.current;
    if (term) {
      term.reset();
      term.options.theme = buildXtermTheme();
    }
    if (!activeId) return;
    if (typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
      return;
    }

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const qs = token ? `?token=${encodeURIComponent(token)}` : "";
    const ws = new WebSocket(
      `${proto}//${window.location.host}/ws/terminal/${encodeURIComponent(activeId)}${qs}`
    );
    wsRef.current = ws;

    ws.onopen = () => {
      setWsConnected(true);
      try {
        fitRef.current?.fit();
        if (xtermRef.current && !readOnlyRef.current) {
          ws.send(
            JSON.stringify({
              type: "resize",
              cols: xtermRef.current.cols,
              rows: xtermRef.current.rows,
            })
          );
        }
        xtermRef.current?.focus();
      } catch {
        // ignore
      }
    };

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as {
          type?: string;
          data?: string;
          exit_code?: number | null;
          message?: string;
        };
        if (msg.type === "replay" && typeof msg.data === "string") {
          replayingRef.current = true;
          xtermRef.current?.write(msg.data, () => {
            replayingRef.current = false;
          });
        } else if (msg.type === "output" && typeof msg.data === "string") {
          xtermRef.current?.write(msg.data);
        } else if (msg.type === "exit") {
          void refreshTerminals();
        } else if (msg.type === "error" && msg.message) {
          xtermRef.current?.writeln(`\x1b[31m${msg.message}\x1b[0m`);
        }
      } catch {
        // ignore
      }
    };

    ws.onclose = () => {
      setWsConnected(false);
    };

    return () => {
      ws.close();
      if (wsRef.current === ws) {
        wsRef.current = null;
      }
    };
  }, [activeId, token, refreshTerminals]);

  const attachCurrentTerminalToChat = () => {
    const term = xtermRef.current;
    if (!onAttachOutput || !term || !activeEntry) return;
    const buf = term.buffer.active;
    const start = Math.max(0, buf.length - 120);
    const lines: string[] = [];
    for (let i = start; i < buf.length; i++) {
      const line = buf.getLine(i);
      if (line) lines.push(line.translateToString(true));
    }
    const text = lines.join("\n").trim();
    if (!text) return;
    onAttachOutput(`Terminal: ${activeEntry.title}`, text);
  };

  const ptyEntries = terminals.filter((t) => t.kind === "pty");
  const runningTasks = terminals.filter((t) => t.kind !== "pty" && t.status === "running");
  const finishedTasks = terminals.filter((t) => t.kind !== "pty" && t.status !== "running");

  return (
    <div className="flex h-full min-h-0 flex-col bg-codebg text-ink">
      {/* Compact VS Code / Cursor Style Toolbar with Host Selector */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-line bg-sidebar px-3 py-1.5 text-xs">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex items-center gap-1.5 border-b-2 border-accent pb-0.5 font-semibold text-ink">
            <Terminal className="h-3.5 w-3.5 text-accent" />
            {tr("Terminal")}
          </span>
          {activeEntry && (
            <span className="hidden truncate font-mono text-[11px] text-ink-secondary sm:inline">
              {activeEntry.kind === "pty"
                ? `${activeEntry.shell} · ${activeEntry.host_id}`
                : activeEntry.command}
            </span>
          )}
          {activeEntry && (
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${
                activeEntry.status === "running"
                  ? wsConnected
                    ? "bg-ok"
                    : "bg-warn"
                  : activeEntry.exit_code === 0
                    ? "bg-ink-muted"
                    : "bg-bad"
              }`}
              title={`Status: ${activeEntry.status}`}
            />
          )}
        </div>

        {/* Target Device Picker + New Terminal + Actions */}
        <div className="flex items-center gap-1.5">
          <div className="flex items-center rounded-lg border border-line bg-surface">
            <select
              aria-label={tr("Target device for new terminal")}
              value={spawnHostId}
              onChange={(e) => void handleSelectDevice(e.target.value)}
              className="max-w-44 bg-transparent py-1 pl-2 pr-1 font-mono text-[11px] text-ink focus:outline-none"
            >
              {hosts.map((h) => (
                <option key={h.id} value={h.id} className="bg-surface text-ink">
                  {h.mode === "local" ? `local (shell)` : h.id}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={creating}
              onClick={() => void createNewTerminal(spawnHostId)}
              title={`Open interactive terminal on ${spawnHostId}`}
              className="inline-flex items-center gap-1 border-l border-line px-2 py-1 font-medium text-ink hover:bg-surface-hover disabled:opacity-50"
            >
              <Plus className="h-3.5 w-3.5 text-accent" />
              <span>{tr("New")}</span>
            </button>
          </div>

          {activeEntry && onAttachOutput && (
            <button
              type="button"
              onClick={attachCurrentTerminalToChat}
              title={tr("Attach visible terminal output to AI Chat")}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              <Paperclip className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={() => xtermRef.current?.clear()}
            title={tr("Clear viewport")}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <Eraser className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void refreshTerminals()}
            title={tr("Refresh sessions")}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
          {activeEntry && (
            <button
              type="button"
              onClick={() => void killOrDelete(activeEntry.terminal_id)}
              title={
                activeEntry.kind === "pty"
                  ? "Kill & close terminal"
                  : activeEntry.status === "running"
                    ? "Stop running task"
                    : "Dismiss finished task"
              }
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-bad"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          )}
          {isDrawer && onToggleMaximize && (
            <button
              type="button"
              onClick={onToggleMaximize}
              title={maximized ? "Restore panel height" : "Maximize terminal"}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              {maximized ? (
                <Minimize2 className="h-3.5 w-3.5" />
              ) : (
                <Maximize2 className="h-3.5 w-3.5" />
              )}
            </button>
          )}
          {isDrawer && onCloseDrawer && (
            <button
              type="button"
              onClick={onCloseDrawer}
              title={tr("Hide terminal (Ctrl+`)")}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {errorMsg && (
        <div className="shrink-0 border-b border-bad/40 bg-bad/10 px-3 py-1 text-xs text-bad">
          {errorMsg}
        </div>
      )}

      {/* Main Split: Left xterm.js Canvas + Right Session Rail */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Left: Live xterm.js Viewport */}
        <div className="relative flex min-w-0 flex-1 flex-col bg-codebg">
          <div
            ref={containerRef}
            onClick={() => xtermRef.current?.focus()}
            className="min-h-0 flex-1 overflow-hidden px-2.5 py-1.5"
          />

          {!activeEntry && (
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-1.5 text-xs text-ink-muted">
              <Terminal className="h-5 w-5 opacity-50" />
              <span>Pick Local or any SSH device above and click &quot;+ New&quot;</span>
            </div>
          )}

          {activeEntry && !activeEntry.read_only && (
            <div className="flex shrink-0 items-center justify-between gap-2 border-t border-line bg-sidebar px-2.5 py-1 text-[11px]">
              <div className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
                {suggestions.length > 0 ? (
                  suggestions.map((item) => (
                    <button
                      key={`${item.kind}-${item.label}`}
                      type="button"
                      onMouseDown={(e) => {
                        e.preventDefault();
                        applySuggestion(item);
                      }}
                      title={`${item.detail} — click or press Ctrl+Space to insert`}
                      className="inline-flex shrink-0 items-center gap-1 rounded-md border border-line bg-surface px-2 py-0.5 font-mono text-[11px] text-ink hover:border-accent hover:bg-surface-hover"
                    >
                      {item.kind === "history" ? (
                        <Clock className="h-3 w-3 text-warn" />
                      ) : item.kind === "path" ? (
                        <Folder className="h-3 w-3 text-accent" />
                      ) : (
                        <Sparkles className="h-3 w-3 text-ok" />
                      )}
                      <span>{item.label}</span>
                    </button>
                  ))
                ) : (
                  <button
                    type="button"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      void fetchCompletions(lineBufRef.current);
                    }}
                    className="inline-flex items-center gap-1 text-ink-muted hover:text-ink"
                  >
                    <Sparkles className="h-3 w-3 text-accent" />
                    <span>{tr("Tab: shell complete · Ctrl+Space: smart suggestions")}</span>
                  </button>
                )}
              </div>
              <span className="hidden shrink-0 font-mono text-[10px] text-ink-muted md:inline">
                {activeEntry.host_id}
              </span>
            </div>
          )}

          {activeEntry?.read_only && (
            <div className="flex shrink-0 items-center justify-between border-t border-line bg-sidebar px-3 py-1 text-[11px] text-ink-muted">
              <span>
                Agent task output (read-only)
                {activeEntry.exit_code !== null && ` · exit ${activeEntry.exit_code}`}
              </span>
              <div className="flex items-center gap-1.5">
                {activeEntry.status === "running" && activeEntry.kind === "agent_bg" ? (
                  <button
                    type="button"
                    onClick={() => void killOrDelete(activeEntry.terminal_id)}
                    className="inline-flex items-center gap-1 rounded bg-bad/15 px-2 py-0.5 font-medium text-bad hover:bg-bad/25"
                  >
                    <Square className="h-2.5 w-2.5" /> {tr("Stop")}
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => void killOrDelete(activeEntry.terminal_id)}
                    className="inline-flex items-center gap-1 rounded border border-line px-2 py-0.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
                  >
                    <X className="h-2.5 w-2.5" /> {tr("Dismiss")}
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Right: Clean Multi-Session Rail (Shells | Running Tasks | Collapsible Finished History) */}
        <div className="flex w-52 shrink-0 flex-col border-l border-line bg-sidebar sm:w-60">
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-1.5 text-xs">
            {/* 1. Interactive Local & SSH Shells */}
            <div>
              <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
                Shells ({ptyEntries.length})
              </div>
              {ptyEntries.length === 0 ? (
                <div className="px-2 py-1 text-[11px] text-ink-muted">{tr("No open shells")}</div>
              ) : (
                <div className="space-y-0.5">
                  {ptyEntries.map((t) => {
                    const selected = t.terminal_id === activeId;
                    const isRemote = t.host_id !== "local";
                    return (
                      <div
                        key={t.terminal_id}
                        className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                          selected
                            ? "bg-surface text-ink ring-1 ring-line-strong"
                            : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => selectTerminal(t)}
                          className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                        >
                          {isRemote ? (
                            <Server className="h-3.5 w-3.5 shrink-0 text-ok" />
                          ) : (
                            <Laptop className="h-3.5 w-3.5 shrink-0 text-accent" />
                          )}
                          <span className="truncate font-mono text-[11px]">{t.title}</span>
                        </button>
                        <div className="ml-1 flex shrink-0 items-center gap-1">
                          <span
                            className={`h-1.5 w-1.5 rounded-full ${
                              t.status === "running" ? "bg-ok" : "bg-ink-muted"
                            }`}
                          />
                          <button
                            type="button"
                            title={tr("Close terminal")}
                            onClick={() => void killOrDelete(t.terminal_id)}
                            className="rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* 2. Currently Running Background / Agent Tasks ONLY */}
            <div>
              <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-ink-muted">
                Running Tasks ({runningTasks.length})
              </div>
              {runningTasks.length === 0 ? (
                <div className="px-2 py-1 text-[11px] text-ink-muted">{tr("No active background jobs")}</div>
              ) : (
                <div className="space-y-0.5">
                  {runningTasks.map((t) => {
                    const selected = t.terminal_id === activeId;
                    return (
                      <div
                        key={t.terminal_id}
                        className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                          selected
                            ? "bg-surface text-ink ring-1 ring-line-strong"
                            : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => setActiveId(t.terminal_id)}
                          title={t.command}
                          className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                        >
                          <InfinityIcon className="h-3.5 w-3.5 shrink-0 text-ok" />
                          <span className="truncate font-mono text-[11px]">{t.title}</span>
                        </button>
                        <div className="ml-1 flex shrink-0 items-center gap-1">
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-ok" />
                          {t.kind === "agent_bg" && (
                            <button
                              type="button"
                              title={tr("Stop background task")}
                              onClick={() => void killOrDelete(t.terminal_id)}
                              className="rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                            >
                              <Square className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* 3. Finished One-Shot History (Collapsed by default + Clear All button) */}
            {finishedTasks.length > 0 && (
              <div className="border-t border-line pt-1.5">
                <div className="flex items-center justify-between px-1.5 py-0.5">
                  <button
                    type="button"
                    onClick={() => setShowFinished((v) => !v)}
                    className="flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-ink-muted hover:text-ink"
                  >
                    {showFinished ? (
                      <ChevronDown className="h-3 w-3" />
                    ) : (
                      <ChevronRight className="h-3 w-3" />
                    )}
                    History ({finishedTasks.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => void clearFinished()}
                    title={tr("Clear all finished commands")}
                    className="rounded px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-surface-hover hover:text-bad"
                  >
                    {tr("Clear")}
                  </button>
                </div>

                {showFinished && (
                  <div className="mt-1 space-y-0.5">
                    {finishedTasks.map((t) => {
                      const selected = t.terminal_id === activeId;
                      return (
                        <div
                          key={t.terminal_id}
                          className={`group flex items-center justify-between rounded-md px-2 py-1 transition ${
                            selected
                              ? "bg-surface text-ink ring-1 ring-line-strong"
                              : "text-ink-muted hover:bg-surface-hover hover:text-ink"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => setActiveId(t.terminal_id)}
                            title={t.command}
                            className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                          >
                            <span
                              className={`font-mono text-[10px] ${
                                t.exit_code === 0 ? "text-ok" : "text-bad"
                              }`}
                            >
                              {t.exit_code ?? "?"}
                            </span>
                            <span className="truncate font-mono text-[11px]">{t.title}</span>
                          </button>
                          <button
                            type="button"
                            title={tr("Dismiss")}
                            onClick={() => void killOrDelete(t.terminal_id)}
                            className="ml-1 rounded p-0.5 text-ink-muted opacity-0 hover:bg-surface hover:text-bad group-hover:opacity-100"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
