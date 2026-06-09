const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { chromium } = require("../frontend/node_modules/playwright-core");

const root = path.resolve(__dirname, "..");
const frontend = path.join(root, "frontend");
const python = process.env.CURVE_LAB_PYTHON || "python";
const browserCandidates = [
  process.env.CURVE_LAB_BROWSER,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
].filter(Boolean);
const browserPath = browserCandidates.find((candidate) => fs.existsSync(candidate));

if (!browserPath) {
  throw new Error("Chrome or Edge is required for the runtime smoke test.");
}

const processes = [];

function start(command, args, cwd) {
  const child = spawn(command, args, {
    cwd,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  processes.push(child);
  child.stdout.on("data", () => undefined);
  child.stderr.on("data", () => undefined);
  return child;
}

async function waitFor(url, timeoutMs = 20_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch {
      // Service is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function main() {
  start(
    python,
    [
      "-m",
      "uvicorn",
      "sabr_platform.api:app",
      "--app-dir",
      "backend",
      "--host",
      "127.0.0.1",
      "--port",
      "8765",
    ],
    root,
  );
  start(
    process.execPath,
    [
      path.join(frontend, "node_modules/vite/bin/vite.js"),
      "--host",
      "127.0.0.1",
      "--port",
      "5173",
      "--strictPort",
    ],
    frontend,
  );
  await Promise.all([
    waitFor("http://127.0.0.1:8765/api/health"),
    waitFor("http://127.0.0.1:5173"),
  ]);

  const browser = await chromium.launch({ headless: true, executablePath: browserPath });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    const errors = [];
    page.on("console", (message) => {
      if (message.type() === "error") errors.push(message.text());
    });
    await page.goto("http://127.0.0.1:5173", { waitUntil: "networkidle" });
    await page.getByText("Curve Lab", { exact: true }).waitFor();
    await page.locator(".surface-interactive").waitFor({ timeout: 30_000 });
    const layout = await page.evaluate(() => {
      const app = document.querySelector(".app-shell").getBoundingClientRect();
      const workspace = document.querySelector(".workspace").getBoundingClientRect();
      const quoteTable = document.querySelector(".quote-table");
      return {
        viewportHeight: window.innerHeight,
        appHeight: app.height,
        workspaceHeight: workspace.height,
        quoteTableHeight: quoteTable.getBoundingClientRect().height,
        quoteTableScrollHeight: quoteTable.scrollHeight,
      };
    });
    if (Math.abs(layout.appHeight - layout.viewportHeight) > 1) {
      throw new Error(`App shell is not viewport-bound: ${JSON.stringify(layout)}`);
    }
    const dashboardScreenshot = path.join(os.tmpdir(), "curve-lab-dashboard.png");
    await page.screenshot({ path: dashboardScreenshot, fullPage: false });
    await page.getByLabel("Search ticker").fill("AAPL");
    await page.locator(".ticker-results button").first().waitFor();
    const candidate = await page.locator(".ticker-results button").first().innerText();
    await page.getByRole("button", { name: "Portfolio" }).click();
    const templateVisible = await page
      .getByRole("button", { name: "Download CSV template" })
      .isVisible();
    await page.getByRole("button", { name: "Add Position" }).click();
    await page.getByRole("dialog", { name: "Add Position" }).waitFor();
    const modalScreenshot = path.join(os.tmpdir(), "curve-lab-position-modal.png");
    await page.screenshot({ path: modalScreenshot, fullPage: false });
    await page.getByRole("button", { name: "Load contracts" }).click();
    await page.waitForFunction(
      () => document.querySelectorAll('[aria-label="Instrument"] option').length > 1,
    );
    await page.getByLabel("Instrument").selectOption({ index: 1 });
    await page.getByRole("button", { name: "Save as new version" }).click();
    await page.getByText(/valid positions/).waitFor();
    const screenshot = path.join(os.tmpdir(), "curve-lab-runtime.png");
    await page.screenshot({ path: screenshot, fullPage: false });
    await page.getByRole("button", { name: "Open settings" }).click();
    await page.getByRole("heading", { name: "Settings" }).waitFor();
    const settingsScreenshot = path.join(os.tmpdir(), "curve-lab-settings.png");
    await page.screenshot({ path: settingsScreenshot, fullPage: false });
    console.log(
      JSON.stringify({
        title: await page.title(),
        candidate,
        templateVisible,
        workflowCount: await page.locator(".workflow").count(),
        layout,
        errors,
        screenshot,
        dashboardScreenshot,
        modalScreenshot,
        settingsScreenshot,
      }),
    );
  } finally {
    await browser.close();
  }
}

main()
  .finally(() => {
    for (const child of processes) {
      if (!child.killed) child.kill();
    }
  })
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
