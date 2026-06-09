import { beforeEach, describe, expect, it } from "vitest";
import {
  defaultSettings,
  loadBearerToken,
  loadSettings,
  normalizeApiBaseUrl,
  saveBearerToken,
  saveSettings,
} from "./settings";

describe("settings persistence", () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it("normalizes API base URLs", () => {
    expect(normalizeApiBaseUrl("http://127.0.0.1:8765/")).toBe(
      "http://127.0.0.1:8765/api",
    );
    expect(normalizeApiBaseUrl("/api/")).toBe("/api");
  });

  it("persists versioned appearance and connection settings", () => {
    const settings = {
      ...defaultSettings(),
      language: "zh" as const,
      fontScale: "comfortable" as const,
      theme: "teal-dark" as const,
      marketDataProvider: "alpaca" as const,
      apiBaseUrl: "http://localhost:9999",
      timeoutMs: 12_000,
    };
    saveSettings(settings);
    expect(loadSettings()).toEqual({
      ...settings,
      apiBaseUrl: "http://localhost:9999/api",
    });
  });

  it("stores the Bearer token only in session storage", () => {
    saveBearerToken("secret-token");
    expect(loadBearerToken()).toBe("secret-token");
    expect(localStorage.length).toBe(0);
    saveBearerToken("");
    expect(loadBearerToken()).toBe("");
  });
});
