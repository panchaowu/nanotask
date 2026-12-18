export interface ThemeTokens {
  bgCanvas: string;
  bgSidebar: string;
  bgSurface: string;
  bgSurfaceHover: string;
  bgCode: string;
  bgUser: string;
  border: string;
  borderStrong: string;
  inkPrimary: string;
  inkSecondary: string;
  inkMuted: string;
  accent: string;
  accentHover: string;
  accentSoft: string;
  accentInk: string;
  success: string;
  warning: string;
  danger: string;
  synKeyword: string;
  synString: string;
  synComment: string;
  synConstant: string;
  synFunction: string;
  synParameter: string;
  synPunctuation: string;
  synLink: string;
}

export interface ThemePreset {
  id: string;
  label: string;
  colorScheme: "dark" | "light";
  tokens: ThemeTokens;
}

export type FontDensity = "compact" | "standard" | "spacious" | "large";
export type ReadWidthPreset = "narrow" | "comfortable" | "wide" | "full";

export interface AppearanceConfig {
  presetId: string;
  customAccent: string;
  density: FontDensity;
  readWidth: ReadWidthPreset;
  sansFont: string;
  monoFont: string;
  tokenOverrides: Partial<ThemeTokens>;
}

export const DEFAULT_SANS_FONT =
  '"Inter", "Segoe UI Variable Text", "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", system-ui, -apple-system, sans-serif';

export const DEFAULT_MONO_FONT =
  '"JetBrains Mono", "Cascadia Code", "Fira Code", "SF Mono", "Consolas", "Microsoft YaHei UI", ui-monospace, monospace';

export const DENSITY_SCALE: Record<FontDensity, { label: string; basePx: number; codePx: number }> = {
  compact: { label: "Compact (13px)", basePx: 13, codePx: 12 },
  standard: { label: "Standard (14px)", basePx: 14, codePx: 13 },
  spacious: { label: "Spacious (15px)", basePx: 15, codePx: 13.5 },
  large: { label: "Large (16px)", basePx: 16, codePx: 14.5 },
};

export const READ_WIDTH_MAP: Record<ReadWidthPreset, { label: string; value: string }> = {
  narrow: { label: "Focused (780px)", value: "780px" },
  comfortable: { label: "Balanced (920px)", value: "920px" },
  wide: { label: "Wide (1140px)", value: "1140px" },
  full: { label: "Full Width", value: "100%" },
};

/**
 * Extensible Theme Registry:
 * Add a new ThemePreset entry here (or pass tokenOverrides in Appearance) — zero component edits needed.
 */
export const THEME_PRESETS: Record<string, ThemePreset> = {
  "warm-dark": {
    id: "warm-dark",
    label: "Warm Charcoal (Dark)",
    colorScheme: "dark",
    tokens: {
      bgCanvas: "#1a1918",
      bgSidebar: "#141312",
      bgSurface: "#232220",
      bgSurfaceHover: "#2c2b28",
      bgCode: "#151413",
      bgUser: "#2b2621",
      border: "#302f2b",
      borderStrong: "#44423c",
      inkPrimary: "#eceae4",
      inkSecondary: "#b0ada5",
      inkMuted: "#7d7a72",
      accent: "#d97757",
      accentHover: "#e4896b",
      accentSoft: "rgba(217, 119, 87, 0.15)",
      accentInk: "#ffffff",
      success: "#52b788",
      warning: "#e0a458",
      danger: "#e06c75",
      synKeyword: "#e07a5f",
      synString: "#8ecae6",
      synComment: "#7a7770",
      synConstant: "#e9c46a",
      synFunction: "#b8c0ff",
      synParameter: "#f2cc8f",
      synPunctuation: "#9a968e",
      synLink: "#81b29a",
    },
  },
  "warm-light": {
    id: "warm-light",
    label: "Warm Parchment (Light)",
    colorScheme: "light",
    tokens: {
      bgCanvas: "#faf9f5",
      bgSidebar: "#f2f0e8",
      bgSurface: "#ffffff",
      bgSurfaceHover: "#ece9df",
      bgCode: "#f4f2ec",
      bgUser: "#f5ece4",
      border: "#e5e2d9",
      borderStrong: "#cdc8ba",
      inkPrimary: "#1f1e1b",
      inkSecondary: "#57554f",
      inkMuted: "#87847c",
      accent: "#c96442",
      accentHover: "#b55636",
      accentSoft: "rgba(201, 100, 66, 0.12)",
      accentInk: "#ffffff",
      success: "#2a855a",
      warning: "#b5771b",
      danger: "#c64550",
      synKeyword: "#b6482b",
      synString: "#1f6f54",
      synComment: "#8a867e",
      synConstant: "#9b5d16",
      synFunction: "#4a56a6",
      synParameter: "#7a4b2a",
      synPunctuation: "#6b6860",
      synLink: "#1d6f8a",
    },
  },
  "slate-dark": {
    id: "slate-dark",
    label: "Cool Graphite (Dark)",
    colorScheme: "dark",
    tokens: {
      bgCanvas: "#111419",
      bgSidebar: "#0c0f14",
      bgSurface: "#181d25",
      bgSurfaceHover: "#202732",
      bgCode: "#0d1117",
      bgUser: "#192231",
      border: "#252d3a",
      borderStrong: "#384355",
      inkPrimary: "#e6edf5",
      inkSecondary: "#9aa8bc",
      inkMuted: "#68768a",
      accent: "#4f8ff7",
      accentHover: "#6ba1fa",
      accentSoft: "rgba(79, 143, 247, 0.16)",
      accentInk: "#ffffff",
      success: "#3fb984",
      warning: "#e5a93c",
      danger: "#f06a72",
      synKeyword: "#ff7b72",
      synString: "#a5d6ff",
      synComment: "#768390",
      synConstant: "#79c0ff",
      synFunction: "#d2a8ff",
      synParameter: "#ffa657",
      synPunctuation: "#8b949e",
      synLink: "#58a6ff",
    },
  },
  "slate-light": {
    id: "slate-light",
    label: "Crisp Slate (Light)",
    colorScheme: "light",
    tokens: {
      bgCanvas: "#f8fafc",
      bgSidebar: "#f1f5f9",
      bgSurface: "#ffffff",
      bgSurfaceHover: "#e2e8f0",
      bgCode: "#f1f5f9",
      bgUser: "#eff6ff",
      border: "#e2e8f0",
      borderStrong: "#cbd5e1",
      inkPrimary: "#0f172a",
      inkSecondary: "#475569",
      inkMuted: "#64748b",
      accent: "#2563eb",
      accentHover: "#1d4ed8",
      accentSoft: "rgba(37, 99, 235, 0.12)",
      accentInk: "#ffffff",
      success: "#15803d",
      warning: "#b45309",
      danger: "#dc2626",
      synKeyword: "#cf222e",
      synString: "#0a3069",
      synComment: "#6e7781",
      synConstant: "#0550ae",
      synFunction: "#8250df",
      synParameter: "#953800",
      synPunctuation: "#57606a",
      synLink: "#0969da",
    },
  },
};

export const DEFAULT_APPEARANCE: AppearanceConfig = {
  presetId: "warm-dark",
  customAccent: "",
  density: "spacious",
  readWidth: "comfortable",
  sansFont: "",
  monoFont: "",
  tokenOverrides: {},
};

const STORAGE_KEY = "nanotask_v2_appearance";

const TOKEN_CSS_VAR: Record<keyof ThemeTokens, string> = {
  bgCanvas: "--nt-bg-canvas",
  bgSidebar: "--nt-bg-sidebar",
  bgSurface: "--nt-bg-surface",
  bgSurfaceHover: "--nt-bg-surface-hover",
  bgCode: "--nt-bg-code",
  bgUser: "--nt-bg-user",
  border: "--nt-border",
  borderStrong: "--nt-border-strong",
  inkPrimary: "--nt-ink-primary",
  inkSecondary: "--nt-ink-secondary",
  inkMuted: "--nt-ink-muted",
  accent: "--nt-accent",
  accentHover: "--nt-accent-hover",
  accentSoft: "--nt-accent-soft",
  accentInk: "--nt-accent-ink",
  success: "--nt-success",
  warning: "--nt-warning",
  danger: "--nt-danger",
  synKeyword: "--nt-syn-token-keyword",
  synString: "--nt-syn-token-string",
  synComment: "--nt-syn-token-comment",
  synConstant: "--nt-syn-token-constant",
  synFunction: "--nt-syn-token-function",
  synParameter: "--nt-syn-token-parameter",
  synPunctuation: "--nt-syn-token-punctuation",
  synLink: "--nt-syn-token-link",
};

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "").trim();
  if (clean.length !== 6) return `rgba(217, 119, 87, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) {
    return `rgba(217, 119, 87, ${alpha})`;
  }
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export function resolveThemeTokens(config: AppearanceConfig): {
  preset: ThemePreset;
  tokens: ThemeTokens;
} {
  const preset = THEME_PRESETS[config.presetId] ?? THEME_PRESETS["warm-dark"];
  const tokens: ThemeTokens = { ...preset.tokens, ...config.tokenOverrides };
  if (config.customAccent && /^#[0-9a-fA-F]{6}$/.test(config.customAccent.trim())) {
    const hex = config.customAccent.trim();
    tokens.accent = hex;
    tokens.accentHover = hex;
    tokens.accentSoft = hexToRgba(hex, preset.colorScheme === "dark" ? 0.16 : 0.12);
  }
  return { preset, tokens };
}

export function applyAppearanceToDocument(config: AppearanceConfig): void {
  const root = document.documentElement;
  const { preset, tokens } = resolveThemeTokens(config);
  root.setAttribute("data-theme", preset.id);
  root.style.colorScheme = preset.colorScheme;

  for (const [key, cssVar] of Object.entries(TOKEN_CSS_VAR)) {
    root.style.setProperty(cssVar, tokens[key as keyof ThemeTokens]);
  }
  // Bind Shiki derived variables so syntax highlights stay 100% synced with semantic tokens
  root.style.setProperty("--nt-syn-background", tokens.bgCode);
  root.style.setProperty("--nt-syn-foreground", tokens.inkPrimary);
  root.style.setProperty("--nt-syn-token-string-expression", tokens.synString);
  root.style.setProperty("--nt-syn-token-inserted", tokens.success);
  root.style.setProperty("--nt-syn-token-deleted", tokens.danger);
  root.style.setProperty("--nt-syn-token-changed", tokens.warning);

  const scale = DENSITY_SCALE[config.density] ?? DENSITY_SCALE.spacious;
  const width = READ_WIDTH_MAP[config.readWidth] ?? READ_WIDTH_MAP.comfortable;
  root.style.setProperty("--nt-font-size-base", `${scale.basePx}px`);
  root.style.setProperty("--nt-font-size-code", `${scale.codePx}px`);
  root.style.setProperty("--nt-read-width", width.value);
  root.style.setProperty("--nt-font-sans", config.sansFont.trim() || DEFAULT_SANS_FONT);
  root.style.setProperty("--nt-font-mono", config.monoFont.trim() || DEFAULT_MONO_FONT);
}

export function loadAppearance(): AppearanceConfig {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_APPEARANCE };
    const parsed = JSON.parse(raw) as Partial<AppearanceConfig>;
    return {
      ...DEFAULT_APPEARANCE,
      ...parsed,
      tokenOverrides: { ...(parsed.tokenOverrides ?? {}) },
    };
  } catch {
    return { ...DEFAULT_APPEARANCE };
  }
}

export function saveAppearance(config: AppearanceConfig): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // ignore storage errors
  }
}
