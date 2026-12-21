import { useEffect, useRef, useState } from "react";
import { ChevronRight, Folder, X } from "lucide-react";
import { t } from "../i18n";

interface Shortcut {
  label: string;
  path: string;
}

interface DirectoryListing {
  current: string;
  roots: string[];
  quick_paths: Shortcut[];
  entries: { name: string; path: string; is_git: boolean }[];
  error?: string;
}

interface Props {
  hostId: string;
  initialPath: string;
  token: string;
  onClose: () => void;
  onConfirm: (path: string) => void;
}

const recentLimit = 8;

function readRecents(key: string): string[] {
  try {
    const paths: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(paths)
      ? [...new Set(paths.filter((path): path is string => typeof path === "string" && !!path))].slice(0, recentLimit)
      : [];
  } catch {
    return [];
  }
}

function breadcrumbs(path: string): Shortcut[] {
  // Local Windows paths can be drive-based, UNC, or extended-length paths.
  // A backslash inside a POSIX filename is not a separator.
  const windowsRoot = path.match(/^(?:\\\\\?\\UNC\\[^\\]+\\[^\\]+\\?|\\\\[?.]\\[A-Za-z]:\\|\\\\[^\\]+\\[^\\]+\\?|[A-Za-z]:[\\/])/i)?.[0];
  const root = windowsRoot ?? (path.startsWith("/") ? "/" : "");
  const separator = windowsRoot && !windowsRoot.endsWith("/") ? "\\" : "/";
  const parts = path.slice(root.length).split(windowsRoot ? /[\\/]+/ : /\/+/).filter(Boolean);
  const crumbs: Shortcut[] = root ? [{ label: root, path: root }] : [];
  let prefix = root;
  for (const label of parts) {
    prefix += (prefix && !prefix.endsWith(separator) ? separator : "") + label;
    crumbs.push({ label, path: prefix });
  }
  return crumbs;
}

const navButton = "rounded-md px-2 py-1 text-left text-ink-secondary hover:bg-surface-hover hover:text-ink";
const inputClass = "min-w-0 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-ink focus:border-accent focus:outline-none";

export function WorkspacePickerModal({ hostId, initialPath, token, onClose, onConfirm }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const recentKey = `nanotask.workspace-recents.${hostId}`;
  const [recentPaths] = useState(() => readRecents(recentKey));
  const [request, setRequest] = useState({ path: initialPath, showHidden: false });
  const [pathDraft, setPathDraft] = useState(initialPath);
  const [filter, setFilter] = useState("");
  const [listing, setListing] = useState<DirectoryListing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const modal = dialog.current;
    if (!modal) return;
    if (typeof modal.showModal !== "function") {
      modal.open = true;
      return;
    }
    modal.showModal();
    return () => modal.close();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({
      host_id: hostId,
      path: request.path,
      show_hidden: request.showHidden ? "1" : "0",
    });
    const load = async () => {
      try {
        const response = await fetch(`/api/fs/dirs?${params}`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        const data = (await response.json()) as DirectoryListing;
        if (!response.ok) throw new Error(data.error ?? `HTTP ${response.status}`);
        if (controller.signal.aborted) return;
        setListing(data);
        setPathDraft((draft) => (draft === request.path ? data.current : draft));
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    void load();
    return () => controller.abort();
  }, [hostId, request, token]);

  const navigate = (path: string, showHidden = request.showHidden, clearFilter = true) => {
    setLoading(true);
    setError("");
    setPathDraft(path);
    if (clearFilter) setFilter("");
    setRequest({ path, showHidden });
  };

  const visibleEntries = (listing?.entries ?? []).filter((entry) =>
    entry.name.toLowerCase().includes(filter.trim().toLowerCase()),
  );

  return (
    <dialog
      ref={dialog}
      aria-labelledby="workspace-picker-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      className="m-auto w-[calc(100%-2rem)] max-w-2xl overflow-hidden rounded-xl border border-line bg-surface text-ink shadow-xl backdrop:bg-canvas/75"
    >
      <div className="flex max-h-[85dvh] flex-col text-sm">
        <header className="flex items-center justify-between border-b border-line px-4 py-3">
          <div>
            <h2 id="workspace-picker-title" className="text-base font-semibold">{t("Choose Workspace Folder")}</h2>
            <p className="text-xs text-ink-muted">{hostId}</p>
          </div>
          <button type="button" aria-label={t("Close workspace picker")} className={navButton} onClick={onClose}>
            <X className="h-4 w-4" />
          </button>
        </header>
        <div className="min-h-0 space-y-3 overflow-y-auto p-4">
          <section aria-label={t("Recent Workspaces")}>
            <h3 className="mb-1 text-xs font-semibold text-ink-muted">{t("Recent Workspaces")}</h3>
            {recentPaths.length ? (
              <div className="flex flex-wrap gap-1">
                {recentPaths.map((path) => (
                  <button key={path} type="button" title={path} className={`${navButton} max-w-full truncate font-mono`} onClick={() => navigate(path)}>{path}</button>
                ))}
              </div>
            ) : <p className="text-xs text-ink-muted">{t("No recent workspaces on this host.")}</p>}
          </section>
          <section aria-label={t("Drives / Quick Access")}>
            <h3 className="mb-1 text-xs font-semibold text-ink-muted">{t("Drives / Quick Access")}</h3>
            <div className="flex flex-wrap gap-1">
              {listing?.roots.map((root) => (
                <button key={root} type="button" className={navButton} onClick={() => navigate(root)}>{root}</button>
              ))}
              {listing?.quick_paths.map(({ label, path }) => (
                <button key={label} type="button" title={path} className={navButton} onClick={() => navigate(path)}>{label}</button>
              ))}
            </div>
          </section>
          <nav aria-label={t("Workspace breadcrumbs")} className="flex items-center overflow-x-auto whitespace-nowrap font-mono text-xs">
            {breadcrumbs(listing?.current ?? "").map(({ label, path }, index, all) => (
              <div key={path} className="flex items-center">
                {index > 0 && <ChevronRight aria-hidden="true" className="h-3 w-3 text-ink-muted" />}
                <button type="button" title={path} className={navButton} aria-current={index === all.length - 1 ? "location" : undefined} onClick={() => navigate(path)}>{label}</button>
              </div>
            ))}
          </nav>
          <form className="flex gap-2" onSubmit={(event) => {
            event.preventDefault();
            navigate(pathDraft);
          }}>
            <input autoFocus aria-label={t("Folder path")} className={`${inputClass} flex-1 font-mono`} value={pathDraft} onChange={(event) => setPathDraft(event.target.value)} />
            <button type="submit" className={navButton}>Go</button>
          </form>
          <div className="flex flex-wrap items-center gap-2">
            <input type="search" aria-label={t("Filter folders")} placeholder={t("Filter folders…")} className={`${inputClass} flex-1`} value={filter} onChange={(event) => setFilter(event.target.value)} />
            <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
              <input type="checkbox" checked={request.showHidden} onChange={(event) => navigate(listing?.current ?? request.path, event.target.checked, false)} />
              {t("Show hidden")}
            </label>
          </div>
          <div aria-busy={loading} className="min-h-24 rounded-lg border border-line bg-canvas p-1">
            {error ? <p role="alert" className="break-words p-2 text-bad">{error}</p>
              : loading ? <p role="status" className="p-2 text-ink-muted">{t("Loading folders…")}</p>
              : visibleEntries.length === 0 ? <p className="p-2 text-ink-muted">{t("No matching folders.")}</p>
              : visibleEntries.map((entry) => (
                <button key={entry.path} type="button" title={entry.path} onClick={() => navigate(entry.path)} className={`${navButton} flex w-full items-center gap-2`}>
                  <Folder aria-hidden="true" className="h-4 w-4 shrink-0 text-accent" />
                  <span className="truncate font-mono">{entry.name}</span>
                  {entry.is_git && <span className="rounded bg-accent-soft px-1.5 text-xs text-ink">git</span>}
                </button>
              ))}
          </div>
        </div>
        <footer className="flex justify-end gap-2 border-t border-line px-4 py-3">
          <button type="button" className={navButton} onClick={onClose}>{t("Cancel")}</button>
          <button
            type="button"
            className="rounded-lg bg-accent px-3 py-1.5 font-medium text-accent-ink hover:bg-accent-hover disabled:opacity-50"
            disabled={!listing || loading || !!error}
            onClick={() => {
              if (!listing || loading || error) return;
              const path = listing.current;
              try {
                localStorage.setItem(recentKey, JSON.stringify([path, ...recentPaths.filter((recent) => recent !== path)].slice(0, recentLimit)));
              } catch {
                // Browsing still works when storage is blocked or full.
              }
              onConfirm(path);
            }}
          >
            {t("Open Current Folder")}
          </button>
        </footer>
      </div>
    </dialog>
  );
}
