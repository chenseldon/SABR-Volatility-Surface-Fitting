import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

describe("top status controls", () => {
  afterEach(() => vi.restoreAllMocks());

  it("moves health details and settings out of the bottom footer", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({
          status: "healthy",
          version: "0.4.0",
          demo_mode: true,
          deployment_mode: "local",
          multi_user_isolation: false,
          market_data: {
            providers: {
              yahoo: { configured: true, feed: "public" },
              alpaca: { configured: false, feed: "indicative" },
            },
          },
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/calibrations") && !url.match(/\/calibrations\/[^?]+$/)) {
        return new Response(JSON.stringify({
          id: "CAL-1",
          underlying: "SPY",
          market: "US",
          source: "snapshot",
          valuation_date: "2026-06-09",
          status: "failed",
          progress: 100,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          error: "test stop",
          result: null,
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/underlyings/search")) {
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });

    const user = userEvent.setup();
    const { container } = render(<App />);

    const status = await screen.findByRole("button", { name: /API status/i });
    expect(container.querySelector(".app-shell > footer")).toBeNull();
    expect(screen.queryByText("Valuation Date")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "中文" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open settings" })).toBeInTheDocument();
    await user.click(status);
    expect(screen.getByText("Local single-user research")).toBeInTheDocument();
    expect(screen.getByText("http://127.0.0.1:8765/api")).toBeInTheDocument();
  });

  it("opens the manual position dialog from the portfolio workspace", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({
          status: "healthy",
          version: "0.4.0",
          demo_mode: true,
          deployment_mode: "local",
          multi_user_isolation: false,
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/calibrations") && !url.match(/\/calibrations\/[^?]+$/)) {
        return new Response(JSON.stringify({
          id: "CAL-1",
          underlying: "SPY",
          market: "US",
          source: "snapshot",
          valuation_date: "2026-06-09",
          status: "failed",
          progress: 100,
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          error: "test stop",
          result: null,
        }), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const user = userEvent.setup();
    render(<App />);

    await user.click(screen.getByRole("button", { name: "Portfolio" }));
    await user.click(screen.getByRole("button", { name: "Add Position" }));

    expect(screen.getByRole("dialog", { name: "Add Position" })).toBeInTheDocument();
    expect(screen.getByLabelText("Instrument")).toBeInTheDocument();
  });
});
