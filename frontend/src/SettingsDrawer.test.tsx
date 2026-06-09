import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { defaultSettings } from "./settings";
import { SettingsDrawer } from "./SettingsDrawer";

describe("SettingsDrawer", () => {
  it("closes from the close button", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <SettingsDrawer
        open
        settings={defaultSettings()}
        bearerToken=""
        onClose={onClose}
        onApply={() => undefined}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Close settings" }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("changes appearance and requires a successful connection before applying", async () => {
    const user = userEvent.setup();
    const onApply = vi.fn();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "healthy", version: "0.2.0", demo_mode: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <SettingsDrawer
        open
        settings={defaultSettings()}
        bearerToken=""
        onClose={() => undefined}
        onApply={onApply}
      />,
    );

    const apply = screen.getByRole("button", { name: "Apply" });
    expect(apply).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Blue Dark" }));
    await user.click(screen.getByRole("button", { name: "Comfortable" }));
    await user.click(screen.getByRole("button", { name: "Alpaca Indicative" }));
    await user.click(screen.getByRole("button", { name: "中文" }));
    await user.click(screen.getByRole("button", { name: "测试连接" }));
    expect(await screen.findByText(/连接成功/)).toBeInTheDocument();
    const localizedApply = screen.getByRole("button", { name: "应用设置" });
    expect(localizedApply).toBeEnabled();
    await user.click(localizedApply);
    expect(onApply).toHaveBeenCalledWith(
      expect.objectContaining({
        language: "zh",
        fontScale: "comfortable",
        theme: "blue-dark",
        marketDataProvider: "alpaca",
      }),
      "",
    );
  });
});
