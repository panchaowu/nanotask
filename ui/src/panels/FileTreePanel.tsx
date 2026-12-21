import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  FileCode,
  Folder,
  FolderOpen,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { t } from "../i18n";

export const NT_DRAG_MIME = "application/x-nanotask-entry";

export interface TreeEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  git_status: string;
}

interface Props {
  hostId: string;
  workspace: string;
  token: string;
  selectedPath: string;
  refreshNonce: number;
  onSwitchFolder: () => void;
  onSelectFile: (path: string) => void;
  onAttachEntry?: (entry: TreeEntry) => void;
}

function statusBadgeClass(status: string): string {
  if (status === "M") return "text-warn";
  if (status === "A" || status === "?") return "text-ok";
  if (status === "D") return "text-bad";
  return "text-ink-muted";
}

export function FileTreePanel({
  hostId,
  workspace,
  token,
  selectedPath,
  refreshNonce,
  onSwitchFolder,
  onSelectFile,
  onAttachEntry,
}: Props) {
  const [childrenByDir, setChildrenByDir] = useState<Record<string, TreeEntry[]>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ ".": true });
  const [loading, setLoading] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");

  const loadDir = useCallback(
    async (dirPath: string) => {
      setLoading((prev) => ({ ...prev, [dirPath]: true }));
      setError(null);
      try {
        const resp = await fetch(
          `/api/workspace/tree?host_id=${encodeURIComponent(hostId)}&path=${encodeURIComponent(dirPath)}`,
          { headers: token ? { Authorization: `Bearer ${token}` } : {} }
        );
        const data = (await resp.json()) as { entries?: TreeEntry[]; error?: string };
        if (!resp.ok) {
          setError(data.error || `HTTP ${resp.status}`);
          return;
        }
        setChildrenByDir((prev) => ({ ...prev, [dirPath]: data.entries ?? [] }));
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading((prev) => ({ ...prev, [dirPath]: false }));
      }
    },
    [hostId, token]
  );

  useEffect(() => {
    setChildrenByDir({});
    setExpanded({ ".": true });
    void loadDir(".");
  }, [hostId, workspace, refreshNonce, loadDir]);

  const toggleDir = (dirPath: string) => {
    const nextOpen = !expanded[dirPath];
    setExpanded((prev) => ({ ...prev, [dirPath]: nextOpen }));
    if (nextOpen && !childrenByDir[dirPath]) {
      void loadDir(dirPath);
    }
  };

  const query = filter.trim().toLowerCase();

  const renderEntries = (dirPath: string, depth: number): React.ReactNode => {
    const entries = childrenByDir[dirPath] ?? [];
    return entries
      .filter((e) => !query || e.is_dir || e.path.toLowerCase().includes(query))
      .map((entry) => {
        const isOpen = Boolean(expanded[entry.path]);
        const isSelected = !entry.is_dir && entry.path === selectedPath;
        return (
          <div key={entry.path}>
            <div
              draggable
              onDragStart={(e) => {
                e.dataTransfer.setData(NT_DRAG_MIME, JSON.stringify(entry));
                e.dataTransfer.setData("text/plain", entry.path);
                e.dataTransfer.effectAllowed = "copy";
              }}
              style={{ paddingLeft: `${8 + depth * 14}px` }}
              className={`group flex w-full items-center justify-between rounded-lg py-1 pr-1.5 text-left text-xs transition ${
                isSelected
                  ? "bg-accent-soft font-medium text-ink ring-1 ring-accent/40"
                  : "text-ink-secondary hover:bg-surface-hover hover:text-ink"
              }`}
            >
              <button
                type="button"
                onClick={() => (entry.is_dir ? toggleDir(entry.path) : onSelectFile(entry.path))}
                className="flex min-w-0 flex-1 items-center gap-1.5 py-0.5 text-left"
              >
                {entry.is_dir ? (
                  <>
                    {isOpen ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                    )}
                    {isOpen ? (
                      <FolderOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
                    ) : (
                      <Folder className="h-3.5 w-3.5 shrink-0 text-accent/80" />
                    )}
                  </>
                ) : (
                  <>
                    <span className="w-3.5 shrink-0" />
                    <FileCode className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
                  </>
                )}
                <span className="truncate font-mono">{entry.name}</span>
              </button>
              <div className="ml-1 flex shrink-0 items-center gap-1">
                {onAttachEntry && (
                  <button
                    type="button"
                    title={`Attach ${entry.path} to AI chat (or drag into composer)`}
                    onClick={() => onAttachEntry(entry)}
                    className="rounded p-0.5 text-ink-muted opacity-0 transition hover:bg-surface hover:text-accent group-hover:opacity-100"
                  >
                    <Plus className="h-3.5 w-3.5" />
                  </button>
                )}
                {entry.git_status && (
                  <span
                    className={`font-mono text-[11px] font-bold ${statusBadgeClass(
                      entry.git_status
                    )}`}
                  >
                    {entry.git_status}
                  </span>
                )}
              </div>
            </div>
            {entry.is_dir && isOpen && renderEntries(entry.path, depth + 1)}
          </div>
        );
      });
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      <button
        type="button"
        onClick={onSwitchFolder}
        className="flex w-full items-center gap-2 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-ink hover:bg-surface-hover"
      >
        <FolderOpen aria-hidden="true" className="h-4 w-4 text-accent" /> {t("Switch Folder")}
      </button>
      <div className="flex items-center gap-1.5">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-ink-muted" />
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={t("Filter files...")}
            className="w-full rounded-lg border border-line bg-canvas py-1.5 pl-8 pr-2 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
        </div>
        <button
          type="button"
          title={t("Refresh workspace tree")}
          onClick={() => void loadDir(".")}
          className="rounded-lg border border-line p-1.5 text-ink-secondary hover:bg-surface-hover hover:text-ink"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading["."] ? "animate-spin" : ""}`} />
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-bad/40 bg-bad/10 px-2.5 py-1.5 text-xs text-bad">
          {error}
        </div>
      )}

      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto pr-0.5">
        {renderEntries(".", 0)}
        {!loading["."] && (childrenByDir["."] ?? []).length === 0 && !error && (
          <div className="px-2 py-4 text-center text-xs text-ink-muted">
            {t("Empty directory")}
          </div>
        )}
      </div>
    </div>
  );
}
