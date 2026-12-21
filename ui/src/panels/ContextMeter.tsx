import { useState } from "react";
import { Cpu, ImageOff, Pin, Zap } from "lucide-react";
import type { ContextMeterView } from "../generated/protocol";
import { ContextWindowPresets } from "./QuickModelBar";
import { t } from "../i18n";

interface Props {
  context: ContextMeterView;
  systemPrompt?: string;
  tools?: string[];
  onPinFact?: (fact: string) => void;
  onWindowChange: (tokens: number) => void;
}

export function ContextMeter({ context, systemPrompt = "", tools = [], onPinFact, onWindowChange }: Props) {
  const [factDraft, setFactDraft] = useState("");
  const barPct = Math.min(100, Math.max(0, context.occupancy_pct));
  const barColor = barPct >= 80 ? "bg-bad" : barPct >= 60 ? "bg-warn" : "bg-accent";

  const handlePin = () => {
    const cleaned = factDraft.trim();
    if (!cleaned || !onPinFact) return;
    onPinFact(cleaned);
    setFactDraft("");
  };

  return (
    <div className="space-y-4 rounded-xl border border-line bg-surface p-4 text-sm">
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-2 font-semibold text-ink">
          <Cpu className="h-4 w-4 text-accent" />
          {t("Context & Prompt Cache")}
        </span>
        <span className="font-mono text-xs text-ink-secondary">
          {context.occupancy_pct.toFixed(1)}%
        </span>
      </div>

      <div className="h-2 w-full overflow-hidden rounded-full bg-codebg">
        <div className={`h-full transition-all ${barColor}`} style={{ width: `${barPct}%` }} />
      </div>

      <div className="grid grid-cols-2 gap-2.5 text-xs">
        <div className="rounded-lg border border-line bg-codebg p-2.5">
          <div className="text-ink-muted">{t("Real Input Tokens / Context Window")}</div>
          <div className="mt-0.5 font-mono text-sm font-medium text-ink">
            {context.last_real_input_tokens.toLocaleString()} / {context.context_window_tokens.toLocaleString()}
          </div>
        </div>
        <div className="rounded-lg border border-line bg-codebg p-2.5">
          <div className="flex items-center gap-1 text-ink-muted">
            <Zap className="h-3.5 w-3.5 text-ok" /> {t("KV Cache Hit")}
          </div>
          <div className="mt-0.5 font-mono text-sm font-medium text-ok">
            {context.cache_hit_pct.toFixed(1)}%
          </div>
        </div>
      </div>

      <div className="flex flex-wrap gap-2 text-xs">
        <span className="rounded-md border border-line bg-codebg px-2 py-1 text-ink-secondary">
          Total Tokens: {(context.total_tokens ?? 0).toLocaleString()}
        </span>
        <span className="rounded-md border border-line bg-codebg px-2 py-1 text-ink-secondary">
          L2/L3 Compactions: {context.compactions ?? 0}
        </span>
      </div>

      <ContextWindowPresets value={context.context_window_tokens} onSelect={onWindowChange} />

      {context.decayed_images > 0 && (
        <div className="flex items-center gap-2 rounded-lg border border-line bg-codebg px-3 py-2 text-xs text-ink-secondary">
          <ImageOff className="h-4 w-4 text-warn" />
          <span>{context.decayed_images} older screenshot(s) decayed to text anchors</span>
        </div>
      )}

      <div className="space-y-2">
        <div className="flex items-center gap-1.5 text-xs font-medium text-ink-secondary">
          <Pin className="h-3.5 w-3.5 text-accent" />
          Pinned Facts ({context.pinned_facts.length})
        </div>
        {context.pinned_facts.length > 0 ? (
          <ul className="space-y-1.5 text-xs text-ink">
            {context.pinned_facts.map((fact, idx) => (
              <li key={idx} className="rounded-lg border border-line bg-codebg px-2.5 py-1.5 font-mono">
                {fact}
              </li>
            ))}
          </ul>
        ) : (
          <div className="text-xs text-ink-muted">{t("No facts pinned yet.")}</div>
        )}

        {onPinFact && (
          <div className="flex gap-1.5 pt-1">
            <input
              value={factDraft}
              onChange={(e) => setFactDraft(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handlePin()}
              placeholder={t("Pin an invariant fact...")}
              className="flex-1 rounded-lg border border-line-strong bg-canvas px-3 py-1.5 text-xs text-ink placeholder-ink-muted focus:border-accent focus:outline-none"
            />
            <button
              type="button"
              onClick={handlePin}
              className="rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-accent-ink hover:bg-accent-hover"
            >
              {t("Pin")}
            </button>
          </div>
        )}
      </div>

      {systemPrompt && (
        <div className="space-y-1.5 border-t border-line pt-3">
          <div className="text-xs font-medium text-ink-secondary">{t("System Prompt (Block 0)")}</div>
          <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-line bg-codebg p-2.5 font-mono text-xs text-ink-secondary">
            {systemPrompt}
          </pre>
        </div>
      )}

      {tools.length > 0 && (
        <div className="space-y-1.5 border-t border-line pt-3">
          <div className="text-xs font-medium text-ink-secondary">{t("Active Tools ({n})", { n: tools.length })}</div>
          <div className="flex flex-wrap gap-1.5">
            {tools.map((t) => (
              <span
                key={t}
                className="rounded-md border border-line bg-codebg px-2 py-0.5 font-mono text-xs text-accent"
              >
                {t}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
