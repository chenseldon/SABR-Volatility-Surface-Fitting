import type { Language } from "./i18n";

export type FontScale = "compact" | "standard" | "comfortable";
export type ThemeName = "amber-dark" | "blue-dark" | "teal-dark" | "light-research";
export type MarketDataProvider = "yahoo" | "alpaca";

export type AppSettings = {
  language: Language;
  fontScale: FontScale;
  theme: ThemeName;
  marketDataProvider: MarketDataProvider;
  apiBaseUrl: string;
  timeoutMs: number;
};

type StoredSettings = {
  version: 1;
  settings: AppSettings;
};

export const SETTINGS_STORAGE_KEY = "curve-lab:settings:v1";
export const TOKEN_STORAGE_KEY = "curve-lab:bearer-token";

export function defaultApiBaseUrl(): string {
  return import.meta.env.VITE_API_ROOT ??
    (import.meta.env.DEV ? "http://127.0.0.1:8765/api" : "/api");
}

export function normalizeApiBaseUrl(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) throw new Error("API Base URL is required.");
  const withoutSlash = trimmed.replace(/\/+$/, "");
  return withoutSlash.endsWith("/api") ? withoutSlash : `${withoutSlash}/api`;
}

export function defaultSettings(): AppSettings {
  return {
    language: "en",
    fontScale: "standard",
    theme: "amber-dark",
    marketDataProvider: "yahoo",
    apiBaseUrl: defaultApiBaseUrl(),
    timeoutMs: 10_000,
  };
}

export function loadSettings(storage: Storage = window.localStorage): AppSettings {
  const defaults = defaultSettings();
  try {
    const raw = storage.getItem(SETTINGS_STORAGE_KEY);
    if (!raw) return defaults;
    const stored = JSON.parse(raw) as StoredSettings;
    if (stored.version !== 1 || !stored.settings) return defaults;
    return {
      ...defaults,
      ...stored.settings,
      apiBaseUrl: normalizeApiBaseUrl(stored.settings.apiBaseUrl),
      timeoutMs: Math.min(Math.max(Number(stored.settings.timeoutMs), 1_000), 120_000),
    };
  } catch {
    return defaults;
  }
}

export function saveSettings(
  settings: AppSettings,
  storage: Storage = window.localStorage,
): void {
  const payload: StoredSettings = {
    version: 1,
    settings: { ...settings, apiBaseUrl: normalizeApiBaseUrl(settings.apiBaseUrl) },
  };
  storage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(payload));
}

export function loadBearerToken(storage: Storage = window.sessionStorage): string {
  return storage.getItem(TOKEN_STORAGE_KEY) ?? "";
}

export function saveBearerToken(
  token: string,
  storage: Storage = window.sessionStorage,
): void {
  const normalized = token.trim();
  if (normalized) storage.setItem(TOKEN_STORAGE_KEY, normalized);
  else storage.removeItem(TOKEN_STORAGE_KEY);
}
