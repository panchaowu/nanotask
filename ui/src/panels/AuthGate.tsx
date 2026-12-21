import { useState } from "react";
import { KeyRound, Sparkles } from "lucide-react";
import { t } from "../i18n";

interface Props {
  initialToken: string;
  error: string | null;
  onConnect: (token: string) => Promise<void>;
}

export function AuthGate({ initialToken, error, onConnect }: Props) {
  const [draft, setDraft] = useState(initialToken);
  const [checking, setChecking] = useState(false);
  const [localError, setLocalError] = useState<string | null>(error);

  const submit = async () => {
    const cleaned = draft.trim();
    if (!cleaned) {
      setLocalError("Please paste the Bearer token printed by `nanotask ui`.");
      return;
    }
    setChecking(true);
    setLocalError(null);
    try {
      await onConnect(cleaned);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err));
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="flex h-screen w-screen items-center justify-center bg-canvas p-4 text-ink">
      <div className="w-full max-w-md space-y-5 rounded-2xl border border-line bg-surface p-6 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent-soft text-accent">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold text-ink">{t("Connect to NanoTask V2")}</h1>
            <p className="text-xs text-ink-muted">{t("Token-protected control plane")}</p>
          </div>
        </div>

        <div className="space-y-2">
          <label className="flex items-center gap-1.5 text-sm font-medium text-ink-secondary">
            <KeyRound className="h-4 w-4 text-accent" />
            {t("Session Token")}
          </label>
          <input
            type="password"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void submit()}
            placeholder={t("Paste token from terminal (`?token=...`)")}
            className="w-full rounded-xl border border-line-strong bg-canvas px-3.5 py-2.5 font-mono text-sm text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
          />
        </div>

        {(localError || error) && (
          <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
            {localError || error}
          </div>
        )}

        <button
          type="button"
          disabled={checking}
          onClick={() => void submit()}
          className="w-full rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-ink transition hover:bg-accent-hover disabled:opacity-50"
        >
          {checking ? "Verifying token..." : "Connect"}
        </button>
      </div>
    </div>
  );
}
