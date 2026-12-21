import { useEffect, useId, useRef, useState } from "react";
import type { ProviderSettingsView, ReasoningEffort } from "../generated/protocol";
import { t } from "../i18n";

const efforts: ReasoningEffort[] = ["off", "minimal", "low", "medium", "high", "xhigh"];
const windows = [32000, 64000, 128000, 200000, 256000, 512000, 1000000];
const compact = (n: number) => n === 1000000 ? "1M" : n >= 1000 && n % 1000 === 0 ? `${n / 1000}k` : n.toLocaleString();
const chip = "rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink hover:bg-surface-hover aria-pressed:border-accent aria-pressed:text-accent";
const input = "min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 text-ink focus:border-accent focus:outline-none";

export function ContextWindowPresets({ value, onSelect }: { value: number; onSelect: (tokens: number) => void }) {
  return <div className="flex flex-wrap gap-1" role="group" aria-label={t("Context window presets")}>
    {windows.map((n) => <button key={n} type="button" className={chip} aria-pressed={value === n} onClick={() => onSelect(n)}>{compact(n)}</button>)}
  </div>;
}

interface Props {
  provider: ProviderSettingsView;
  windowTokens: number;
  occupancy?: number;
  placement: "above" | "below";
  onProvider: (payload: { model?: string; reasoning_effort?: ReasoningEffort; api_surface?: ProviderSettingsView["api_surface"]; refresh_models?: boolean }) => void;
  onWindow: (n: number) => void;
}

export function QuickModelBar({ provider, windowTokens, occupancy, placement, onProvider, onWindow }: Props) {
  const [open, setOpen] = useState<"model" | "window" | null>(null);
  const [query, setQuery] = useState("");
  const [custom, setCustom] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const modelButton = useRef<HTMLButtonElement>(null);
  const windowButton = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(null); };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);
  const models = provider.available_models.filter((m) => m.toLowerCase().includes(query.trim().toLowerCase()));
  const close = () => {
    (open === "model" ? modelButton : windowButton).current?.focus();
    setOpen(null);
  };
  const selectModel = (model: string) => {
    if (!model.trim()) return;
    onProvider({ model: model.trim() });
    close();
  };
  const validWindow = Number.isSafeInteger(Number(custom)) && Number(custom) >= 4000;
  const selectWindow = (n: number) => { onWindow(n); close(); };
  return <div ref={root} className="relative flex min-w-0 items-center gap-1" onKeyDown={(e) => {
    if (e.key === "Escape" && open) { e.stopPropagation(); close(); }
  }}>
    <button ref={modelButton} type="button" aria-label={`Switch model: ${provider.model}`} aria-expanded={open === "model"} aria-controls={open === "model" ? id : undefined}
      className={`${chip} max-w-36 truncate font-mono sm:max-w-56`} onClick={() => { setQuery(""); setOpen(open === "model" ? null : "model"); }}>
      {provider.model}
    </button>
    <button ref={windowButton} type="button" aria-label={`Context window: ${compact(windowTokens)}`} aria-expanded={open === "window"} aria-controls={open === "window" ? id : undefined}
      className={`${chip} shrink-0 font-mono`} onClick={() => { setCustom(String(windowTokens)); setOpen(open === "window" ? null : "window"); }}>
      Ctx {compact(windowTokens)}{occupancy === undefined ? "" : ` · ${occupancy.toFixed(0)}%`}
    </button>
    {open && <div key={open} id={id} role="group" aria-label={open === "model" ? "Model and reasoning" : "Context window"}
      className={`absolute left-0 z-40 w-72 max-w-[80vw] space-y-2 rounded-lg border border-line bg-surface p-3 text-xs shadow-lg ${placement === "above" ? "bottom-full mb-1" : "top-full mt-1"}`}>
      {open === "model" ? <>
        <div className="flex gap-1">
          <input aria-label={t("Search or enter model")} autoFocus className={input} value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => {
            if (e.key === "Enter") { e.preventDefault(); selectModel(models.length === 1 ? models[0] : query); }
          }} />
          <button type="button" className={chip} onClick={() => onProvider({ refresh_models: true })}>{t("Refresh models")}</button>
        </div>
        {models.length ? <div className="max-h-40 space-y-1 overflow-y-auto">
          {models.map((m) => <button key={m} type="button" className={`${chip} block w-full truncate text-left font-mono`} aria-pressed={m === provider.model} onClick={() => selectModel(m)}>{m}</button>)}
        </div> : <p className="text-ink-muted">{t("Enter a model ID and press Enter.")}</p>}
        <div className="space-y-1 border-t border-line pt-2">
          <div className="font-medium text-ink-secondary">{t("Reasoning Effort")}</div>
          <div className="flex flex-wrap gap-1">
            {efforts.map((effort) => <button key={effort} type="button" className={chip} aria-pressed={provider.reasoning_effort === effort} onClick={() => onProvider({ reasoning_effort: effort })}>{effort}</button>)}
          </div>
        </div>
        <div className="space-y-1 border-t border-line pt-2" role="group" aria-label={t("API Surface")}>
          <div className="font-medium text-ink-secondary">{t("API Surface")}</div>
          <div className="flex gap-1">
            {(["responses", "chat"] as const).map((surface) => <button key={surface} type="button" className={chip} aria-pressed={provider.api_surface === surface} onClick={() => onProvider({ api_surface: surface })}>{surface}</button>)}
          </div>
        </div>
      </> : <>
        <ContextWindowPresets value={windowTokens} onSelect={selectWindow} />
        <div className="flex gap-1">
          <input aria-label={t("Custom context tokens")} autoFocus className={input} type="number" min={4000} step={1} value={custom} onChange={(e) => setCustom(e.target.value)} onKeyDown={(e) => {
            if (e.key === "Enter" && validWindow) { e.preventDefault(); selectWindow(Number(custom)); }
          }} />
          <button type="button" className={chip} disabled={!validWindow} onClick={() => selectWindow(Number(custom))}>{t("Set tokens")}</button>
        </div>
      </>}
    </div>}
  </div>;
}
