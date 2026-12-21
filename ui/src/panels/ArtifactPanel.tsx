import { useState } from "react";
import { FileCode, FileDiff, Image as ImageIcon, Maximize2, X } from "lucide-react";
import type { ArtifactView } from "../generated/protocol";
import { t } from "../i18n";

interface Props {
  runId: string;
  token: string;
  artifacts: ArtifactView[];
}

export function ArtifactPanel({ runId, token, artifacts }: Props) {
  const [lightboxSrc, setLightboxSrc] = useState<string | null>(null);

  if (artifacts.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-line-strong p-6 text-center text-sm text-ink-muted">
        {t("Screenshots, file diffs, and offloaded outputs produced during the run appear here.")}
      </div>
    );
  }

  return (
    <>
      <div className="space-y-3">
        {artifacts.map((art) => {
          const imgUrl = `/api/artifacts/${encodeURIComponent(runId)}/${encodeURIComponent(art.id)}${
            token ? `?token=${encodeURIComponent(token)}` : ""
          }`;
          return (
            <div
              key={art.id}
              className="overflow-hidden rounded-xl border border-line bg-surface"
            >
              <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5 text-sm">
                <span className="flex items-center gap-2 font-medium text-ink">
                  {art.kind === "diff" ? (
                    <FileDiff className="h-4 w-4 text-ok" />
                  ) : art.kind === "image" ? (
                    <ImageIcon className="h-4 w-4 text-accent" />
                  ) : (
                    <FileCode className="h-4 w-4 text-ink-muted" />
                  )}
                  {art.title}
                </span>
                <span className="font-mono text-xs text-ink-muted">{art.kind}</span>
              </div>

              <div className="p-3.5">
                {art.kind === "diff" && typeof art.data.diff === "string" ? (
                  <pre className="nt-code max-h-96 overflow-auto rounded-lg border border-line bg-codebg p-3">
                    {art.data.diff.split("\n").map((line, i) => {
                      const color = line.startsWith("+")
                        ? "text-ok"
                        : line.startsWith("-")
                        ? "text-bad"
                        : line.startsWith("@@")
                        ? "text-accent"
                        : "text-ink-secondary";
                      return (
                        <div key={i} className={color}>
                          {line}
                        </div>
                      );
                    })}
                  </pre>
                ) : art.kind === "image" ? (
                  <div className="space-y-2 text-xs text-ink-muted">
                    <div className="group relative">
                      <img
                        src={imgUrl}
                        alt={art.title}
                        onClick={() => setLightboxSrc(imgUrl)}
                        className="max-h-80 w-full cursor-zoom-in rounded-lg border border-line bg-codebg object-contain"
                      />
                      <button
                        type="button"
                        onClick={() => setLightboxSrc(imgUrl)}
                        className="absolute right-2 top-2 rounded-md bg-black/70 p-1.5 text-white opacity-0 transition group-hover:opacity-100"
                      >
                        <Maximize2 className="h-4 w-4" />
                      </button>
                    </div>
                    <div className="truncate font-mono text-xs text-ink-muted">{art.path}</div>
                  </div>
                ) : (
                  <pre className="nt-code max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-codebg p-3 text-ink-secondary">
                    {art.path || JSON.stringify(art.data, null, 2)}
                  </pre>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {lightboxSrc && (
        <div
          onClick={() => setLightboxSrc(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-6"
        >
          <button
            type="button"
            onClick={() => setLightboxSrc(null)}
            className="absolute right-4 top-4 rounded-lg bg-surface p-2 text-ink hover:bg-surface-hover"
          >
            <X className="h-5 w-5" />
          </button>
          <img
            src={lightboxSrc}
            alt={t("Full preview")}
            className="max-h-full max-w-full rounded-xl border border-line-strong object-contain"
          />
        </div>
      )}
    </>
  );
}
