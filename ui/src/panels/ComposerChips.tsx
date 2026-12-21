import { ClipboardList, FileCode, FileDiff, Folder, Image as ImageIcon, Scissors, X } from "lucide-react";
import type { AttachmentKind } from "../generated/protocol";
import { t } from "../i18n";

export interface DisplayChip {
  id: string;
  kind: AttachmentKind;
  label: string;
  path?: string;
  preview?: string;
  url?: string;
  line_count?: number;
}

interface Props {
  chips: DisplayChip[];
  removable?: boolean;
  onRemove?: (id: string) => void;
  onOpenFile?: (path: string) => void;
}

function ChipIcon({ kind }: { kind: AttachmentKind }) {
  if (kind === "folder") return <Folder className="h-3.5 w-3.5 shrink-0 text-accent" />;
  if (kind === "range") return <Scissors className="h-3.5 w-3.5 shrink-0 text-accent" />;
  if (kind === "image") return <ImageIcon className="h-3.5 w-3.5 shrink-0 text-ok" />;
  if (kind === "pasted") return <ClipboardList className="h-3.5 w-3.5 shrink-0 text-warn" />;
  if (kind === "changes") return <FileDiff className="h-3.5 w-3.5 shrink-0 text-ok" />;
  return <FileCode className="h-3.5 w-3.5 shrink-0 text-accent" />;
}

export function ComposerChips({ chips, removable = false, onRemove, onOpenFile }: Props) {
  if (chips.length === 0) return null;

  return (
    <div className="flex flex-wrap gap-1.5">
      {chips.map((chip) => {
        const clickable = Boolean(chip.path && onOpenFile && chip.kind !== "image" && chip.kind !== "folder");
        return (
          <div
            key={chip.id}
            title={chip.preview || chip.path || chip.label}
            className="inline-flex max-w-64 items-center gap-1.5 rounded-lg border border-line-strong bg-surface px-2 py-1 text-xs text-ink"
          >
            {chip.kind === "image" && chip.url ? (
              <img
                src={chip.url}
                alt={chip.label}
                className="h-5 w-5 shrink-0 rounded object-cover"
              />
            ) : (
              <ChipIcon kind={chip.kind} />
            )}
            {clickable ? (
              <button
                type="button"
                onClick={() => chip.path && onOpenFile?.(chip.path)}
                className="truncate font-mono text-xs text-ink hover:text-accent hover:underline"
              >
                {chip.label}
              </button>
            ) : (
              <span className="truncate font-mono text-xs text-ink">{chip.label}</span>
            )}
            {removable && onRemove && (
              <button
                type="button"
                title={t("Remove attachment")}
                onClick={() => onRemove(chip.id)}
                className="ml-0.5 rounded p-0.5 text-ink-muted hover:bg-surface-hover hover:text-bad"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
