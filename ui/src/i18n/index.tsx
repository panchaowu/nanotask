import {
  DEFAULT_LOCALE,
  LOCALES,
  translate,
  type LocaleId,
} from "./locales";

export { LOCALES };
export type { LocaleId };

const STORAGE_KEY = "nanotask_v2_locale";

function loadLocale(): LocaleId {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === "en" || raw === "zh") return raw;
  } catch {
    // ignore storage errors
  }
  return DEFAULT_LOCALE;
}

let currentLocale: LocaleId = loadLocale();

export function getLocale(): LocaleId {
  return currentLocale;
}

/** Apply locale to document + persistence, then reload so all UI text re-renders. */
export function setLocale(locale: LocaleId): void {
  currentLocale = locale;
  try {
    window.localStorage.setItem(STORAGE_KEY, locale);
  } catch {
    // ignore storage errors
  }
  document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
  window.location.reload();
}

/** Initialize document.lang from stored locale (called once at startup). */
export function initLocale(): void {
  document.documentElement.lang = currentLocale === "zh" ? "zh-CN" : "en";
}

/** Translate an English source string into the active locale. */
export function t(source: string, params?: Record<string, string | number>): string {
  return translate(currentLocale, source, params);
}
