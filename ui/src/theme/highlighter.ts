import {
  createCssVariablesTheme,
  createHighlighterCoreSync,
  type HighlighterCore,
  type LanguageRegistration,
} from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import bashLang from "@shikijs/langs/bash";
import diffLang from "@shikijs/langs/diff";
import jsLang from "@shikijs/langs/javascript";
import jsonLang from "@shikijs/langs/json";
import pythonLang from "@shikijs/langs/python";
import tsLang from "@shikijs/langs/typescript";

const THEME_NAME = "nanotask";

const cssVarTheme = createCssVariablesTheme({
  name: THEME_NAME,
  variablePrefix: "--nt-syn-",
  fontStyle: true,
});

const LANG_ALIASES: Record<string, string> = {
  py: "python",
  python3: "python",
  ts: "typescript",
  js: "javascript",
  mjs: "javascript",
  cjs: "javascript",
  sh: "bash",
  shell: "bash",
  zsh: "bash",
  shellscript: "bash",
  ps1: "powershell",
  pwsh: "powershell",
  cc: "cpp",
  cxx: "cpp",
  "c++": "cpp",
  h: "c",
  hpp: "cpp",
  rs: "rust",
  golang: "go",
  kt: "kotlin",
  objc: "objective-c",
  "obj-c": "objective-c",
  mm: "objective-c",
  arm: "asm",
  arm64: "asm",
  aarch64: "asm",
  x86: "asm",
  x64: "asm",
  assembly: "asm",
  yml: "yaml",
  md: "markdown",
  docker: "dockerfile",
  patch: "diff",
  jsonc: "json",
};

const LAZY_LOADERS: Record<string, () => Promise<{ default: LanguageRegistration[] }>> = {
  tsx: () => import("@shikijs/langs/tsx"),
  jsx: () => import("@shikijs/langs/jsx"),
  powershell: () => import("@shikijs/langs/powershell"),
  c: () => import("@shikijs/langs/c"),
  cpp: () => import("@shikijs/langs/cpp"),
  rust: () => import("@shikijs/langs/rust"),
  go: () => import("@shikijs/langs/go"),
  java: () => import("@shikijs/langs/java"),
  kotlin: () => import("@shikijs/langs/kotlin"),
  swift: () => import("@shikijs/langs/swift"),
  "objective-c": () => import("@shikijs/langs/objective-c"),
  asm: () => import("@shikijs/langs/asm"),
  yaml: () => import("@shikijs/langs/yaml"),
  toml: () => import("@shikijs/langs/toml"),
  sql: () => import("@shikijs/langs/sql"),
  html: () => import("@shikijs/langs/html"),
  xml: () => import("@shikijs/langs/xml"),
  css: () => import("@shikijs/langs/css"),
  markdown: () => import("@shikijs/langs/markdown"),
  dockerfile: () => import("@shikijs/langs/dockerfile"),
  ini: () => import("@shikijs/langs/ini"),
};

let singleton: HighlighterCore | null = null;
const pendingLoads = new Map<string, Promise<boolean>>();

function getHighlighter(): HighlighterCore {
  if (!singleton) {
    singleton = createHighlighterCoreSync({
      themes: [cssVarTheme],
      langs: [pythonLang, tsLang, jsLang, jsonLang, bashLang, diffLang],
      engine: createJavaScriptRegexEngine({ forgiving: true }),
    });
  }
  return singleton;
}

export function normalizeLang(raw: string): string {
  const cleaned = raw.trim().toLowerCase().replace(/^language-/, "");
  if (!cleaned) return "";
  return LANG_ALIASES[cleaned] ?? cleaned;
}

export function highlightCodeSync(code: string, rawLang: string): string | null {
  const lang = normalizeLang(rawLang);
  if (!lang) return null;
  const hl = getHighlighter();
  if (!hl.getLoadedLanguages().includes(lang)) {
    return null;
  }
  try {
    return hl.codeToHtml(code, { lang, theme: THEME_NAME });
  } catch {
    return null;
  }
}

export async function ensureLanguageLoaded(rawLang: string): Promise<boolean> {
  const lang = normalizeLang(rawLang);
  if (!lang) return false;
  const hl = getHighlighter();
  if (hl.getLoadedLanguages().includes(lang)) return true;
  const loader = LAZY_LOADERS[lang];
  if (!loader) return false;

  const inflight = pendingLoads.get(lang);
  if (inflight) return inflight;

  const promise = loader()
    .then(async (mod) => {
      await hl.loadLanguage(mod.default);
      return true;
    })
    .catch(() => false)
    .finally(() => {
      pendingLoads.delete(lang);
    });
  pendingLoads.set(lang, promise);
  return promise;
}
