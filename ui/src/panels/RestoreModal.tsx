import { useEffect, useState } from "react";
import { AlertTriangle, FileDiff, GitFork, RotateCcw, X } from "lucide-react";
import { t } from "../i18n";

export type RestoreMode = "files_and_chat" | "files_only" | "fork_and_files";

interface ImpactFile {
  path: string;
  action: "modify" | "restore" | "delete";
  added: number;
  removed: number;
}

interface Props {
  open: boolean;
  hostId: string;
  token: string;
  runId: string;
  snapshotId: string;
  promptPreview: string;
  onClose: () => void;
  onRestored: (promptToRefill: string) => void;
}

export function RestoreModal({
  open,
  hostId,
  token,
  runId,
  snapshotId,
  promptPreview,
  onClose,
  onRestored,
}: Props) {
  const [mode, setMode] = useState<RestoreMode>("files_and_chat");
  const [backend, setBackend] = useState<string>("");
  const [files, setFiles] = useState<ImpactFile[]>([]);
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !snapshotId) return;
    setMode("files_and_chat");
    setLoading(true);
    setError(null);
    fetch(
      `/api/workspace/snapshots/preview?snapshot_id=${encodeURIComponent(snapshotId)}&host_id=${encodeURIComponent(hostId)}`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    )
      .then(async (r) => {
        const data = (await r.json()) as {
          backend?: string;
          files?: ImpactFile[];
          error?: string;
        };
        if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
        setBackend(data.backend ?? "");
        setFiles(data.files ?? []);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false));
  }, [open, snapshotId, hostId, token]);

  if (!open) return null;

  const executeRestore = async () => {
    setApplying(true);
    setError(null);
    try {
      const resp = await fetch("/api/workspace/snapshots/restore", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          host_id: hostId,
          run_id: runId,
          snapshot_id: snapshotId,
          mode,
        }),
      });
      const data = (await resp.json()) as {
        ok?: boolean;
        prompt_to_refill?: string;
        error?: string;
      };
      if (!resp.ok || !data.ok) {
        throw new Error(data.error || `Restore failed (HTTP ${resp.status})`);
      }
      onRestored(data.prompt_to_refill ?? "");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setApplying(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-xs">
      <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl border border-line bg-surface p-5 shadow-2xl">
        <div className="flex items-center justify-between border-b border-line pb-3">
          <span className="flex items-center gap-2 text-base font-semibold text-ink">
            <RotateCcw className="h-4 w-4 text-accent" />
            {t("Restore Checkpoint")}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-4 text-sm">
          <div className="rounded-xl border border-line bg-canvas p-3">
            <div className="mb-1 flex items-center justify-between text-xs text-ink-muted">
              <span>{t("Target Checkpoint (before this prompt)")}</span>
              {backend && (
                <span className="rounded bg-codebg px-2 py-0.5 font-mono text-[11px] text-accent">
                  {backend === "git" ? "Git Shadow Index" : "Non-Git CAS Snapshot"}
                </span>
              )}
            </div>
            <div className="line-clamp-2 font-medium text-ink">{promptPreview || snapshotId}</div>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-ink-muted">
              <span className="flex items-center gap-1.5">
                <FileDiff className="h-3.5 w-3.5" /> Workspace File Impact ({files.length})
              </span>
              <span className="font-normal normal-case text-ink-muted">
                {t("Auto safety snapshot taken before restore (Undoable)")}
              </span>
            </div>

            {loading ? (
              <div className="rounded-xl border border-line bg-codebg p-4 text-xs text-ink-muted">
                {t("Computing exact file diff...")}
              </div>
            ) : files.length === 0 ? (
              <div className="rounded-xl border border-line bg-codebg p-4 text-xs text-ink-muted">
                {t("Workspace files already match this checkpoint (0 file changes needed).")}
              </div>
            ) : (
              <div className="max-h-44 space-y-1 overflow-y-auto rounded-xl border border-line bg-codebg p-2.5 font-mono text-xs">
                {files.map((f) => {
                  const badgeColor =
                    f.action === "delete"
                      ? "text-bad"
                      : f.action === "restore"
                      ? "text-ok"
                      : "text-warn";
                  const badgeLabel =
                    f.action === "delete"
                      ? "DEL"
                      : f.action === "restore"
                      ? "ADD"
                      : "MOD";
                  return (
                    <div key={f.path} className="flex items-center justify-between gap-2 px-1 py-0.5">
                      <span className="flex min-w-0 items-center gap-2">
                        <span className={`w-8 shrink-0 font-bold ${badgeColor}`}>{badgeLabel}</span>
                        <span className="truncate text-ink">{f.path}</span>
                      </span>
                      {(f.added > 0 || f.removed > 0) && (
                        <span className="shrink-0 text-[11px]">
                          <span className="text-ok">+{f.added}</span>{" "}
                          <span className="text-bad">-{f.removed}</span>
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              {t("Restore Mode")}
            </div>
            {(
              [
                {
                  id: "files_and_chat" as const,
                  title: "Restore Files + Rewind Chat & Edit Prompt",
                  desc: "Reverts workspace files, removes this & later turns from chat, and refills your prompt into the input box.",
                },
                {
                  id: "files_only" as const,
                  title: "Restore Files Only",
                  desc: "Reverts workspace files back to this point while keeping the full chat history intact.",
                },
                {
                  id: "fork_and_files" as const,
                  title: "Fork Session & Restore Files",
                  desc: "Preserves the current failed attempt in its own session and opens a clean forked session with reverted files.",
                },
              ]
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setMode(opt.id)}
                className={`flex w-full items-start gap-3 rounded-xl border p-3 text-left transition ${
                  mode === opt.id
                    ? "border-accent bg-accent-soft text-ink"
                    : "border-line bg-canvas text-ink-secondary hover:bg-surface-hover"
                }`}
              >
                <span className="mt-0.5 shrink-0">
                  {opt.id === "fork_and_files" ? (
                    <GitFork className="h-4 w-4 text-accent" />
                  ) : (
                    <RotateCcw className="h-4 w-4 text-accent" />
                  )}
                </span>
                <div>
                  <div className="font-semibold text-ink">{opt.title}</div>
                  <div className="mt-0.5 text-xs text-ink-muted">{opt.desc}</div>
                </div>
              </button>
            ))}
          </div>

          {error && (
            <div className="flex items-center gap-2 rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>

        <div className="mt-5 flex justify-end gap-2 border-t border-line pt-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-line-strong px-4 py-2 text-sm text-ink-secondary hover:bg-surface-hover"
          >
            {t("Cancel")}
          </button>
          <button
            type="button"
            disabled={applying || loading}
            onClick={() => void executeRestore()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-accent-ink hover:bg-accent-hover disabled:opacity-50"
          >
            <RotateCcw className="h-4 w-4" />
            {applying ? "Restoring..." : "Confirm Restore"}
          </button>
        </div>
      </div>
    </div>
  );
}
