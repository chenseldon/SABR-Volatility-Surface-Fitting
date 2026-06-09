import { afterEach, describe, expect, it, vi } from "vitest";
import { createApiClient } from "./api";
import { defaultSettings } from "./settings";

const settings = {
  ...defaultSettings(),
  apiBaseUrl: "http://example.test/api",
  timeoutMs: 1_000,
};

describe("API client", () => {
  afterEach(() => vi.useRealTimers());

  it("adds the optional Bearer token", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "healthy", version: "1", demo_mode: false }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await createApiClient(settings, "token-123").health();
    const request = fetchMock.mock.calls[0];
    expect(request[0]).toBe("http://example.test/api/health");
    expect(new Headers(request[1]?.headers).get("Authorization")).toBe("Bearer token-123");
  });

  it("downloads reports with the Bearer token", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("<html>report</html>", { status: 200 }),
    );
    const report = await createApiClient(settings, "report-token").report("CAL-123");
    expect(report.filename).toBe("CAL-123-report.html");
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://example.test/api/calibrations/CAL-123/report",
    );
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get("Authorization")).toBe(
      "Bearer report-token",
    );
  });

  it("classifies HTTP failures", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Alpaca credentials are missing." }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      }),
    );
    await expect(createApiClient(settings).health()).rejects.toMatchObject({
      kind: "http",
      status: 503,
      message: "Alpaca credentials are missing.",
    });
  });

  it("classifies network failures", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(createApiClient(settings).health()).rejects.toMatchObject({
      kind: "network",
    });
  });

  it("aborts requests at the configured timeout", async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, "fetch").mockImplementation((_input, init) =>
      new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
      }),
    );
    const promise = createApiClient(settings).health();
    const rejection = expect(promise).rejects.toMatchObject({ kind: "timeout" });
    await vi.advanceTimersByTimeAsync(1_001);
    await rejection;
  });

  it("creates immutable portfolio versions and auto-expanding risk runs", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({
          id: "PF-2",
          status: "ready",
          position_count: 1,
          positions: [],
          errors: [],
        }), { status: 201, headers: { "Content-Type": "application/json" } }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({
          id: "RISK-1",
          status: "queued",
          portfolio_version_id: "PF-2",
          surface_policy: "auto_expand",
          method: "greek_approximation",
        }), { status: 202, headers: { "Content-Type": "application/json" } }),
      );
    const client = createApiClient(settings);
    await client.createPortfolioVersion(
      [{ portfolio: "Main", book: "Options", instrument_id: "AAPL", quantity: 1, cost_price: 200 }],
      [],
      "PF-1",
    );
    await client.createRiskRun("PF-2", "2026-06-09");

    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toMatchObject({
      base_version_id: "PF-1",
    });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toMatchObject({
      portfolio_version_id: "PF-2",
      surface_policy: "auto_expand",
    });
  });
});
