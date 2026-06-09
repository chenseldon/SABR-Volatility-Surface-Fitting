import { useEffect, useMemo, useState } from "react";
import { createApiClient, describeApiError, type Health } from "./api";
import {
  defaultSettings,
  type AppSettings,
  type FontScale,
  type MarketDataProvider,
  type ThemeName,
} from "./settings";

type Props = {
  open: boolean;
  settings: AppSettings;
  bearerToken: string;
  health?: Health | null;
  onClose: () => void;
  onApply: (settings: AppSettings, bearerToken: string) => void;
};

type TestState =
  | { status: "idle"; message: string }
  | { status: "testing"; message: string }
  | { status: "success"; message: string; health: Health }
  | { status: "error"; message: string };

const themes: Array<{ id: ThemeName; label: string; colors: string[] }> = [
  { id: "amber-dark", label: "Amber Dark", colors: ["#061016", "#f59e0b", "#43c6b9"] },
  { id: "blue-dark", label: "Blue Dark", colors: ["#07101c", "#4f8cff", "#56c2ff"] },
  { id: "teal-dark", label: "Teal Dark", colors: ["#061513", "#23b7a4", "#8bd3c7"] },
  { id: "light-research", label: "Light Research", colors: ["#f4f7f8", "#1f6feb", "#0f766e"] },
];

const fontScales: Array<{ id: FontScale; en: string; zh: string }> = [
  { id: "compact", en: "Compact", zh: "紧凑" },
  { id: "standard", en: "Standard", zh: "标准" },
  { id: "comfortable", en: "Comfortable", zh: "舒适" },
];

export function SettingsDrawer({
  open,
  settings,
  bearerToken,
  health,
  onClose,
  onApply,
}: Props) {
  const [draft, setDraft] = useState(settings);
  const [draftToken, setDraftToken] = useState(bearerToken);
  const [testState, setTestState] = useState<TestState>({
    status: "idle",
    message: "Test the connection before applying.",
  });
  const zh = draft.language === "zh";

  useEffect(() => {
    if (!open) return;
    setDraft(settings);
    setDraftToken(bearerToken);
    setTestState({
      status: "idle",
      message: settings.language === "zh" ? "应用前请先测试连接。" : "Test the connection before applying.",
    });
  }, [open, settings, bearerToken]);

  const connectionFingerprint = useMemo(
    () => `${draft.apiBaseUrl}|${draft.timeoutMs}|${draftToken.trim()}`,
    [draft.apiBaseUrl, draft.timeoutMs, draftToken],
  );
  const [testedFingerprint, setTestedFingerprint] = useState("");
  const connectionIsCurrent =
    testState.status === "success" && testedFingerprint === connectionFingerprint;
  const alpacaConfigured =
    (testState.status === "success" ? testState.health : health)
      ?.market_data?.providers.alpaca?.configured;

  const change = <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => {
    setDraft((current) => ({ ...current, [key]: value }));
    if (key === "apiBaseUrl" || key === "timeoutMs") setTestState({
      status: "idle",
      message: zh ? "连接配置已更改，请重新测试。" : "Connection settings changed. Test again.",
    });
  };

  const testConnection = async () => {
    setTestState({ status: "testing", message: zh ? "正在连接..." : "Connecting..." });
    try {
      const health = await createApiClient(draft, draftToken).health();
      setTestedFingerprint(connectionFingerprint);
      setTestState({
        status: "success",
        message: zh
          ? `连接成功 · API ${health.version}`
          : `Connected · API ${health.version}`,
        health,
      });
    } catch (error) {
      setTestedFingerprint("");
      setTestState({ status: "error", message: describeApiError(error) });
    }
  };

  const reset = () => {
    setDraft(defaultSettings());
    setDraftToken("");
    setTestedFingerprint("");
    setTestState({
      status: "idle",
      message: zh ? "已恢复默认值，请测试连接。" : "Defaults restored. Test the connection.",
    });
  };

  if (!open) return null;

  return (
    <div className="settings-layer" role="presentation">
      <button className="settings-scrim" aria-label="Close settings backdrop" onClick={onClose} />
      <aside className="settings-drawer" role="dialog" aria-modal="true" aria-labelledby="settings-title">
        <header>
          <div>
            <h2 id="settings-title">{zh ? "设置中心" : "Settings"}</h2>
            <p>{zh ? "外观、语言与 API 连接" : "Appearance, language, and API connection"}</p>
          </div>
          <button className="icon-button" onClick={onClose} aria-label="Close settings">×</button>
        </header>

        <section className="settings-section">
          <h3>{zh ? "语言" : "Language"}</h3>
          <div className="settings-segmented">
            <button className={draft.language === "en" ? "selected" : ""} onClick={() => change("language", "en")}>English</button>
            <button className={draft.language === "zh" ? "selected" : ""} onClick={() => change("language", "zh")}>中文</button>
          </div>
        </section>

        <section className="settings-section">
          <h3>{zh ? "字体与密度" : "Font size and density"}</h3>
          <div className="settings-segmented">
            {fontScales.map((scale) => (
              <button key={scale.id} className={draft.fontScale === scale.id ? "selected" : ""} onClick={() => change("fontScale", scale.id)}>
                {zh ? scale.zh : scale.en}
              </button>
            ))}
          </div>
        </section>

        <section className="settings-section">
          <h3>{zh ? "界面主题" : "UI theme"}</h3>
          <div className="theme-grid">
            {themes.map((theme) => (
              <button key={theme.id} className={`theme-option ${draft.theme === theme.id ? "selected" : ""}`} onClick={() => change("theme", theme.id)}>
                <span className="theme-swatches">{theme.colors.map((color) => <i key={color} style={{ background: color }} />)}</span>
                <span>{theme.label}</span>
              </button>
            ))}
          </div>
        </section>

        <section className="settings-section api-settings">
          <h3>{zh ? "行情供应商" : "Market data provider"}</h3>
          <div className="settings-segmented provider-options">
            {([
              ["yahoo", "Yahoo Public"],
              ["alpaca", "Alpaca Indicative"],
            ] as Array<[MarketDataProvider, string]>).map(([provider, label]) => (
              <button
                key={provider}
                className={draft.marketDataProvider === provider ? "selected" : ""}
                disabled={provider === "alpaca" && alpacaConfigured === false}
                title={
                  provider === "alpaca" && alpacaConfigured === false
                    ? "Configure Alpaca credentials on the API server."
                    : undefined
                }
                onClick={() => change("marketDataProvider", provider)}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="provider-note">
            {draft.marketDataProvider === "alpaca"
              ? (zh ? "免费 Indicative 数据，不是 OPRA 实时行情。" : "Free indicative data, not OPRA real-time.")
              : (zh ? "公开研究数据，无可用性保证。" : "Public research data with no availability guarantee.")}
          </p>
        </section>

        <section className="settings-section api-settings">
          <h3>{zh ? "API 连接" : "API connection"}</h3>
          <label>
            <span>Base URL</span>
            <input value={draft.apiBaseUrl} onChange={(event) => change("apiBaseUrl", event.target.value)} placeholder="http://127.0.0.1:8765/api" />
          </label>
          <label>
            <span>{zh ? "Bearer Token（仅当前会话）" : "Bearer Token (session only)"}</span>
            <input type="password" autoComplete="off" value={draftToken} onChange={(event) => {
              setDraftToken(event.target.value);
              setTestState({ status: "idle", message: zh ? "Token 已更改，请重新测试。" : "Token changed. Test again." });
            }} placeholder={zh ? "Demo 模式可留空" : "Optional in Demo mode"} />
          </label>
          <label>
            <span>{zh ? "超时（毫秒）" : "Timeout (milliseconds)"}</span>
            <input type="number" min="1000" max="120000" step="1000" value={draft.timeoutMs} onChange={(event) => change("timeoutMs", Number(event.target.value))} />
          </label>
          <button className="test-connection-button" onClick={() => void testConnection()} disabled={testState.status === "testing"}>
            {testState.status === "testing" ? (zh ? "测试中..." : "Testing...") : (zh ? "测试连接" : "Test Connection")}
          </button>
          <div className={`connection-result ${testState.status}`} role="status">
            <i />{testState.message}
          </div>
        </section>

        <footer>
          <button className="secondary-button" onClick={reset}>{zh ? "恢复默认" : "Reset"}</button>
          <button className="secondary-button" onClick={onClose}>{zh ? "取消" : "Cancel"}</button>
          <button className="apply-button" disabled={!connectionIsCurrent} onClick={() => onApply(draft, draftToken)}>
            {zh ? "应用设置" : "Apply"}
          </button>
        </footer>
      </aside>
    </div>
  );
}
