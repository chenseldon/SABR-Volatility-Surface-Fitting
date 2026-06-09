import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createApiClient, describeApiError, type Health } from "./api";
import { ResidualChart, SmileChart, SurfaceChart } from "./charts";
import { useCopy } from "./i18n";
import {
  loadBearerToken,
  loadSettings,
  saveBearerToken,
  saveSettings,
  type AppSettings,
} from "./settings";
import { SettingsDrawer } from "./SettingsDrawer";
import type {
  Job,
  InstrumentSpec,
  PortfolioVersion,
  PositionRisk,
  Quote,
  RiskRun,
  SurfaceVersion,
  UnderlyingDescriptor,
} from "./types";
import "./styles.css";

const CHART_COLORS = ["#f59e0b", "#4f8cff", "#43c6b9", "#ba7cff", "#f2c94c"];
const DEFAULT_UNDERLYING: UnderlyingDescriptor = {
  symbol: "SPY",
  name: "SPDR S&P 500 ETF Trust",
  market: "US",
  currency: "USD",
  asset_type: "etf",
  provider: "snapshot",
  capabilities: ["quotes", "calibration", "risk"],
};
const today = () => new Date().toISOString().slice(0, 10);

const number = (value: number, digits = 4) =>
  new Intl.NumberFormat("en-US", { maximumFractionDigits: digits }).format(value);

function Logo() {
  return <div className="brand-mark" aria-hidden="true"><span /><span /><span /></div>;
}

function wait(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(resolve, milliseconds);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}

function App() {
  const [settings, setSettings] = useState<AppSettings>(() => loadSettings());
  const [bearerToken, setBearerToken] = useState(() => loadBearerToken());
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [statusOpen, setStatusOpen] = useState(false);
  const [underlying, setUnderlying] = useState<UnderlyingDescriptor>(DEFAULT_UNDERLYING);
  const [tickerQuery, setTickerQuery] = useState("SPY");
  const [tickerResults, setTickerResults] = useState<UnderlyingDescriptor[]>([]);
  const [tickerOpen, setTickerOpen] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedExpiry, setSelectedExpiry] = useState("");
  const [optionType, setOptionType] = useState<"all" | "call" | "put">("all");
  const [minVolume, setMinVolume] = useState(100);
  const [error, setError] = useState("");
  const [health, setHealth] = useState<Health | null>(null);
  const [connection, setConnection] = useState<"checking" | "online" | "offline">("checking");
  const [workspace, setWorkspace] = useState<"surface" | "portfolio" | "risk">("surface");
  const [portfolio, setPortfolio] = useState<PortfolioVersion | null>(null);
  const [surfaceVersion, setSurfaceVersion] = useState<SurfaceVersion | null>(null);
  const [riskRun, setRiskRun] = useState<RiskRun | null>(null);
  const [workspaceBusy, setWorkspaceBusy] = useState(false);
  const activeRun = useRef<AbortController | null>(null);
  const searchSequence = useRef(0);
  const copy = useCopy(settings.language);
  const result = job?.result ?? null;
  const valuationDate = underlying.valuation_date ?? today();
  const client = useMemo(
    () => createApiClient(settings, bearerToken),
    [settings.apiBaseUrl, settings.timeoutMs, bearerToken],
  );

  const refreshJobs = useCallback(async (signal?: AbortSignal) => {
    try {
      setJobs(await client.listCalibrations(signal));
    } catch (cause) {
      if (cause instanceof Error && cause.message.includes("cancelled")) return;
    }
  }, [client]);

  const runCalibration = useCallback(async (
    selected: UnderlyingDescriptor,
    selectedValuationDate: string,
  ) => {
    activeRun.current?.abort();
    const controller = new AbortController();
    activeRun.current = controller;
    setError("");
    setJob(null);
    setConnection("checking");
    try {
      const status = await client.health(controller.signal);
      setHealth(status);
      setConnection("online");
      const created = await client.createCalibration(
        selected,
        selectedValuationDate,
        controller.signal,
      );
      setJob(created);
      let current = created;
      while (current.status !== "completed" && current.status !== "failed") {
        await wait(350, controller.signal);
        current = await client.getCalibration(created.id, controller.signal);
        setJob(current);
      }
      if (current.status === "completed") {
        setSelectedExpiry(current.result?.calibrations[0]?.expiry ?? "");
        await refreshJobs(controller.signal);
      } else {
        setError(current.error ?? "Calibration failed.");
      }
    } catch (cause) {
      const message = describeApiError(cause);
      if (message.includes("cancelled")) return;
      setConnection("offline");
      setError(message);
    }
  }, [client, refreshJobs]);

  useEffect(() => {
    const timer = window.setTimeout(
      () => void runCalibration(underlying, valuationDate),
      0,
    );
    return () => {
      window.clearTimeout(timer);
      activeRun.current?.abort();
    };
  }, [runCalibration]);

  useEffect(() => {
    document.documentElement.lang = settings.language;
  }, [settings.language]);

  useEffect(() => {
    if (!tickerQuery.trim()) {
      setTickerResults([]);
      return;
    }
    const sequence = ++searchSequence.current;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void client.searchUnderlyings(
        tickerQuery,
        settings.marketDataProvider,
        controller.signal,
      )
        .then((rows) => {
          if (sequence === searchSequence.current) setTickerResults(rows);
        })
        .catch(() => {
          if (sequence === searchSequence.current) setTickerResults([]);
        });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [client, settings.marketDataProvider, tickerQuery]);

  const selectUnderlying = (selected: UnderlyingDescriptor) => {
    setUnderlying(selected);
    setTickerQuery(selected.symbol);
    setTickerOpen(false);
    setSelectedExpiry("");
    setJob(null);
    setSurfaceVersion(null);
    setRiskRun(null);
  };

  const expiries = result?.calibrations.map((row) => row.expiry) ?? [];
  const activeCalibration =
    result?.calibrations.find((row) => row.expiry === selectedExpiry) ??
    result?.calibrations[0];
  const visibleQuotes = useMemo(() => {
    if (!result) return [];
    return result.quotes
      .filter((quote) => !selectedExpiry || quote.expiry === selectedExpiry)
      .filter((quote) => optionType === "all" || quote.option_type === optionType)
      .filter((quote) => quote.volume === null || quote.volume >= minVolume)
      .sort((a, b) => a.strike - b.strike);
  }, [result, selectedExpiry, optionType, minVolume]);

  const applySettings = (next: AppSettings, token: string) => {
    saveSettings(next);
    saveBearerToken(token);
    setSettings(next);
    setBearerToken(token);
    setSettingsOpen(false);
  };

  const exportReport = async () => {
    if (!job?.result) return;
    try {
      const { blob, filename } = await client.report(job.id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (cause) {
      setError(describeApiError(cause));
    }
  };

  const importPortfolio = async (file: File) => {
    setWorkspaceBusy(true);
    setError("");
    try {
      const imported = await client.importPortfolio(await file.text());
      setPortfolio(imported);
      setRiskRun(null);
    } catch (cause) {
      setError(describeApiError(cause));
    } finally {
      setWorkspaceBusy(false);
    }
  };

  const savePortfolioVersion = async (
    positions: PositionRisk[],
    instruments: InstrumentSpec[] = [],
  ) => {
    setWorkspaceBusy(true);
    setError("");
    try {
      const created = await client.createPortfolioVersion(
        positions,
        instruments,
        portfolio?.id,
      );
      setPortfolio(created);
      setRiskRun(null);
    } catch (cause) {
      setError(describeApiError(cause));
      throw cause;
    } finally {
      setWorkspaceBusy(false);
    }
  };

  const runRisk = async () => {
    if (!portfolio) return;
    setWorkspaceBusy(true);
    setError("");
    try {
      let current = await client.createRiskRun(
        portfolio.id,
        valuationDate,
      );
      setRiskRun(current);
      while (current.status === "queued" || current.status === "running") {
        await new Promise((resolve) => window.setTimeout(resolve, 250));
        current = await client.getRiskRun(current.id);
        setRiskRun(current);
      }
      if (current.status === "failed") {
        throw new Error(current.error || "Risk calculation failed.");
      }
    } catch (cause) {
      setError(describeApiError(cause));
    } finally {
      setWorkspaceBusy(false);
    }
  };

  return (
    <main className="app-shell" data-theme={settings.theme} data-density={settings.fontScale}>
      <header className="topbar">
        <div className="brand">
          <Logo />
          <div><strong>Curve Lab</strong><small>{copy.subtitle}</small></div>
          <div className="status-control">
            <button
              className={`top-status ${connection}`}
              aria-label="API status"
              aria-expanded={statusOpen}
              onClick={() => setStatusOpen((current) => !current)}
            >
              <i />
              <span>
                {connection === "online"
                  ? `API ${health?.version ?? "0.4.0"} · ${copy.healthy}`
                  : connection === "checking"
                    ? "API · Checking"
                    : "API · Offline"}
              </span>
            </button>
            {statusOpen ? <div className="status-popover" role="status">
              <strong>Curve Lab API {health?.version ?? "0.4.0"}</strong>
              <span>{client.apiBaseUrl}</span>
              <span>Local single-user research</span>
              <span>
                Yahoo Public · Alpaca Indicative {
                  health?.market_data?.providers.alpaca?.configured
                    ? "configured"
                    : "not configured"
                }
              </span>
            </div> : null}
          </div>
        </div>
        <div className="top-actions">
          <button className="run-button" onClick={() => void runCalibration(underlying, valuationDate)} disabled={job?.status === "running" || job?.status === "queued"}>▶ {copy.run}</button>
          <button className="report-button" disabled={!result} onClick={() => void exportReport()}>Export</button>
          <button className="settings-button top-settings" onClick={() => setSettingsOpen(true)} aria-label="Open settings">⚙</button>
        </div>
      </header>

      <nav className="workspace-tabs" aria-label="Workspace">
        {(["portfolio", "surface", "risk"] as const).map((name) => (
          <button key={name} className={workspace === name ? "active" : ""} onClick={() => setWorkspace(name)}>
            {name === "portfolio" ? "Portfolio" : name === "surface" ? "Surface" : "Risk"}
          </button>
        ))}
        <span>{surfaceVersion ? `Published ${surfaceVersion.id}` : result?.publication.status === "blocked" ? "Surface publication blocked" : "Research workspace"}</span>
      </nav>

      {workspace === "surface" ? <section className="workspace">
        <aside className="chain-panel">
          <div className="underlying-row">
            <div className="ticker-combobox">
              <input
                aria-label="Search ticker"
                value={tickerQuery}
                onFocus={() => setTickerOpen(true)}
                onChange={(event) => {
                  setTickerQuery(event.target.value.toUpperCase());
                  setTickerResults([]);
                  setTickerOpen(true);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && tickerResults[0]) {
                    event.preventDefault();
                    selectUnderlying(tickerResults[0]);
                  }
                }}
              />
              {tickerOpen && tickerResults.length ? <div className="ticker-results">
                {tickerResults.map((row) => <button
                  key={`${row.provider}-${row.symbol}-${row.market_snapshot_id ?? ""}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => selectUnderlying(row)}
                >
                  <b>{row.symbol}</b><span>{row.name}</span><small>{row.market} · {row.provider}</small>
                </button>)}
              </div> : null}
            </div>
            <span>{underlying.name}</span>
            <small className="provider-badge">
              {underlying.provider === "alpaca"
                ? "Alpaca Indicative"
                : underlying.provider === "yahoo"
                  ? "Yahoo Public"
                  : underlying.provider === "snapshot"
                    ? "Offline Snapshot"
                    : "Imported Snapshot"}
            </small>
            <b>{activeCalibration ? number(activeCalibration.forward, 2) : "—"}</b>
          </div>
          <div className="filter-grid">
            <label>{copy.expiry}<select value={selectedExpiry} onChange={(event) => setSelectedExpiry(event.target.value)}>{expiries.map((expiry) => <option key={expiry}>{expiry}</option>)}</select></label>
            <div className="segmented"><button className={optionType === "call" ? "selected" : ""} onClick={() => setOptionType("call")}>{copy.calls}</button><button className={optionType === "put" ? "selected" : ""} onClick={() => setOptionType("put")}>{copy.puts}</button><button className={optionType === "all" ? "selected" : ""} onClick={() => setOptionType("all")}>{copy.all}</button></div>
            <label>{copy.liquidity}<select value={minVolume} onChange={(event) => setMinVolume(Number(event.target.value))}><option value="0">All</option><option value="100">Good</option><option value="1000">High</option></select></label>
            <span className="quote-count">{visibleQuotes.length} {copy.rows}</span>
          </div>
          <QuoteTable quotes={visibleQuotes} />
        </aside>

        <section className="analytics">
          <div className="panel smile-panel">
            <div className="panel-heading"><div><h2>{copy.smile}</h2><span>Market vs SABR</span></div><div className="legend">{expiries.map((expiry, index) => <button className={expiry === selectedExpiry ? "active" : ""} onClick={() => setSelectedExpiry(expiry)} key={expiry}><i style={{ background: CHART_COLORS[index] }} />{Math.round((result?.calibrations[index].maturity ?? 0) * 365)}D</button>)}</div></div>
            {result ? <SmileChart points={result.smiles} selectedExpiry={selectedExpiry} /> : <LoadingState job={job} copy={copy.loading} error={error} apiBaseUrl={client.apiBaseUrl} />}
          </div>
          <div className="lower-charts">
            <div className="panel surface-panel">
              <div className="panel-heading"><div><h2>{copy.surface}</h2><span>SABR (Hagan 2002)</span></div><span className="view-label">3D Surface ▾</span></div>
              {result ? <SurfaceChart points={result.surface} resetKey={`${underlying.symbol}-${job?.id ?? ""}`} /> : <div className="chart-placeholder" />}
            </div>
            <div className="panel residual-panel">
              <div className="panel-heading"><div><h2>{copy.residuals}</h2><span>Model - Market (vol points)</span></div></div>
              {result ? <ResidualChart points={result.residuals} /> : <div className="chart-placeholder" />}
              <div className="residual-stats"><span>RMSE <b>{result ? (result.summary.rmse * 100).toFixed(3) : "—"}%</b></span><span>MAX <b>{result ? (result.summary.max_abs_error * 100).toFixed(3) : "—"}%</b></span></div>
            </div>
          </div>
        </section>

        <aside className="diagnostics">
          {result ? <DiagnosticSection title="Validated Publication Checks">
            {Object.values(result.validation.checks).map((check) => (
              <Metric key={check.name} label={check.name} value={check.status === "pass" ? "Pass" : `${check.violation_count} violations`} success={check.status === "pass"} />
            ))}
            <Metric label="Publication" value={result.publication.status} success={result.publication.status === "publishable"} />
          </DiagnosticSection> : null}
          <div className="diagnostic-title"><h2>{copy.model}</h2><span>⌃</span></div>
          <DiagnosticSection title="Model">
            <Metric label="Model" value="SABR (Hagan)" />
            <Metric label="Forward F (Ext.)" value={activeCalibration ? number(activeCalibration.forward, 4) : "—"} />
            <Metric label="Beta (fixed)" value={activeCalibration ? activeCalibration.beta.toFixed(2) : "0.50"} locked />
          </DiagnosticSection>
          <DiagnosticSection title={copy.fitted}><Metric label="Alpha" value={activeCalibration ? activeCalibration.alpha.toFixed(4) : "—"} /><Metric label="Rho" value={activeCalibration ? activeCalibration.rho.toFixed(4) : "—"} /><Metric label="Nu" value={activeCalibration ? activeCalibration.nu.toFixed(4) : "—"} /></DiagnosticSection>
          <DiagnosticSection title={copy.statistics}><Metric label="RMSE" value={activeCalibration ? activeCalibration.rmse.toFixed(6) : "—"} /><Metric label="Max Abs Error" value={result ? result.summary.max_abs_error.toFixed(6) : "—"} /><Metric label="Observations" value={result ? String(result.summary.observations) : "—"} /></DiagnosticSection>
          <DiagnosticSection title={copy.convergence}><Metric label={copy.converged} value={result?.summary.converged ? "● Pass" : "○ Pending"} success={result?.summary.converged} /><Metric label="Iterations" value={activeCalibration ? String(activeCalibration.iterations) : "—"} /></DiagnosticSection>
          <DiagnosticSection title={copy.dataQuality}><Metric label={copy.source} value={result?.metadata.source.toUpperCase() ?? underlying.provider.toUpperCase()} /><Metric label={copy.coverage} value={result ? `${result.data_quality.clean_count}/${result.data_quality.raw_count}` : "—"} /><Metric label="Valuation date" value={valuationDate} /></DiagnosticSection>
        </aside>
      </section> : workspace === "portfolio" ? (
        <PortfolioWorkspace
          portfolio={portfolio}
          busy={workspaceBusy}
          error={error}
          onImport={importPortfolio}
          onSave={savePortfolioVersion}
          onSearchInstruments={client.searchInstruments}
          onDownloadTemplate={async () => {
          const blob = await client.portfolioTemplate();
          const url = URL.createObjectURL(blob);
          const anchor = document.createElement("a");
          anchor.href = url;
          anchor.download = "portfolio-template.csv";
          anchor.click();
          URL.revokeObjectURL(url);
        }} />
      ) : (
        <RiskWorkspace portfolio={portfolio} riskRun={riskRun} busy={workspaceBusy} error={error} onRun={runRisk} />
      )}

      <JobPanel jobs={jobs.length ? jobs : job ? [job] : []} copy={copy} />
      <SettingsDrawer open={settingsOpen} settings={settings} bearerToken={bearerToken} health={health} onClose={() => setSettingsOpen(false)} onApply={applySettings} />
    </main>
  );
}

function PortfolioWorkspace({
  portfolio,
  busy,
  error,
  onImport,
  onSave,
  onSearchInstruments,
  onDownloadTemplate,
}: {
  portfolio: PortfolioVersion | null;
  busy: boolean;
  error: string;
  onImport: (file: File) => Promise<void>;
  onSave: (positions: PositionRisk[], instruments?: InstrumentSpec[]) => Promise<void>;
  onSearchInstruments: (
    symbol: string,
    provider?: string,
    expiry?: string,
    optionType?: "call" | "put",
    signal?: AbortSignal,
  ) => Promise<InstrumentSpec[]>;
  onDownloadTemplate: () => Promise<void>;
}) {
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [form, setForm] = useState({
    portfolio: "Main",
    book: "Options",
    symbol: "SPY",
    provider: "snapshot",
    expiry: "",
    optionType: "call" as "call" | "put",
    instrumentId: "",
    quantity: "1",
    costPrice: "0",
  });
  const [contracts, setContracts] = useState<InstrumentSpec[]>([]);
  const [loadingContracts, setLoadingContracts] = useState(false);

  const openAdd = () => {
    setEditingIndex(null);
    setContracts([]);
    setForm({
      portfolio: "Main",
      book: "Options",
      symbol: "SPY",
      provider: "snapshot",
      expiry: "",
      optionType: "call",
      instrumentId: "",
      quantity: "1",
      costPrice: "0",
    });
    setDialogOpen(true);
  };

  const openEdit = (position: PositionRisk, index: number) => {
    setEditingIndex(index);
    setContracts([]);
    setForm({
      portfolio: position.portfolio,
      book: position.book,
      symbol: position.instrument_id.split("-")[0],
      provider: position.instrument_id.startsWith("510300") || position.instrument_id.startsWith("SPY") ? "snapshot" : "yahoo",
      expiry: "",
      optionType: position.instrument_id.includes("-P-") ? "put" : "call",
      instrumentId: position.instrument_id,
      quantity: String(position.quantity),
      costPrice: String(position.cost_price),
    });
    setDialogOpen(true);
  };

  const loadContracts = async () => {
    setLoadingContracts(true);
    try {
      const rows = await onSearchInstruments(
        form.symbol.trim().toUpperCase(),
        form.provider,
        form.expiry || undefined,
        form.optionType,
      );
      setContracts(rows);
      setForm((current) => ({
        ...current,
        instrumentId: rows[0]?.instrument_id ?? current.instrumentId,
      }));
    } finally {
      setLoadingContracts(false);
    }
  };

  const submitPosition = async (event: React.FormEvent) => {
    event.preventDefault();
    const selected = contracts.find((row) => row.instrument_id === form.instrumentId);
    if (!form.instrumentId) return;
    const nextPosition: PositionRisk = {
      portfolio: form.portfolio.trim(),
      book: form.book.trim(),
      instrument_id: form.instrumentId,
      quantity: Number(form.quantity),
      cost_price: Number(form.costPrice),
    };
    const positions = [...(portfolio?.positions ?? [])];
    if (editingIndex === null) positions.push(nextPosition);
    else positions[editingIndex] = nextPosition;
    await onSave(positions, selected ? [selected] : []);
    setDialogOpen(false);
  };

  const removePosition = async (index: number) => {
    const positions = (portfolio?.positions ?? []).filter((_, rowIndex) => rowIndex !== index);
    if (positions.length) await onSave(positions);
  };

  return <section className="business-workspace">
    <div className="workspace-hero">
      <div><span>VERSIONED INPUT</span><h1>Portfolio</h1><p>Import a strict, auditable position file. Unknown instruments and duplicate rows are reported instead of guessed.</p></div>
      <div className="portfolio-actions">
        <button className="primary-button" onClick={openAdd}>Add Position</button>
        <button className="secondary-button" onClick={() => void onDownloadTemplate()}>Download CSV template</button>
        <label className="upload-button">{busy ? "Importing..." : "Import positions CSV"}
          <input type="file" accept=".csv,text/csv" disabled={busy} onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void onImport(file);
          }} />
        </label>
      </div>
    </div>
    <div className="contract-note"><code>portfolio,book,instrument_id,quantity,cost_price</code><span>Supported examples: SPY, SPY-20261218-C-600, 510300-20261223-C-4.10</span></div>
    {error ? <div className="workspace-error">{error}</div> : null}
    {portfolio ? <div className="workspace-grid">
      <section className="work-card"><h2>Portfolio version</h2><b>{portfolio.id}</b><span>{portfolio.position_count} valid positions</span><span>{portfolio.errors.length} rejected rows</span></section>
      <section className="work-card table-card"><h2>Validated positions</h2><table><thead><tr><th>Portfolio</th><th>Book</th><th>Instrument</th><th>Quantity</th><th>Cost</th><th>Actions</th></tr></thead>
        <tbody>{portfolio.positions.map((position, index) => <tr key={`${position.book}-${position.instrument_id}`}>
          <td>{position.portfolio}</td><td>{position.book}</td><td>{position.instrument_id}</td><td>{position.quantity}</td><td>{position.cost_price}</td>
          <td className="row-actions"><button onClick={() => openEdit(position, index)}>Edit</button><button onClick={() => void removePosition(index)}>Delete</button></td>
        </tr>)}</tbody></table></section>
      <section className="work-card table-card"><h2>Import errors</h2>{portfolio.errors.length ?
        <table><thead><tr><th>Line</th><th>Instrument</th><th>Error</th></tr></thead><tbody>{portfolio.errors.map((row) =>
          <tr key={row.line}><td>{row.line}</td><td>{row.instrument_id}</td><td>{row.error}</td></tr>)}</tbody></table>
        : <p>No rejected rows.</p>}</section>
    </div> : <div className="empty-workspace">Add a position manually or import a CSV to create the first immutable portfolio version.</div>}
    {dialogOpen ? <div className="modal-backdrop" onMouseDown={() => setDialogOpen(false)}>
      <form className="position-modal" role="dialog" aria-modal="true" aria-label={editingIndex === null ? "Add Position" : "Edit Position"} onSubmit={(event) => void submitPosition(event)} onMouseDown={(event) => event.stopPropagation()}>
        <div className="modal-heading"><h2>{editingIndex === null ? "Add Position" : "Edit Position"}</h2><button type="button" onClick={() => setDialogOpen(false)} aria-label="Close">×</button></div>
        <div className="position-form-grid">
          <label>Portfolio<input value={form.portfolio} maxLength={128} required onChange={(event) => setForm({ ...form, portfolio: event.target.value })} /></label>
          <label>Book<input value={form.book} maxLength={128} required onChange={(event) => setForm({ ...form, book: event.target.value })} /></label>
          <label>Symbol<input value={form.symbol} disabled={editingIndex !== null} onChange={(event) => setForm({ ...form, symbol: event.target.value.toUpperCase(), instrumentId: "" })} /></label>
          <label>Provider<select value={form.provider} disabled={editingIndex !== null} onChange={(event) => setForm({ ...form, provider: event.target.value, instrumentId: "" })}><option value="snapshot">Offline Snapshot</option><option value="yahoo">Yahoo</option><option value="alpaca">Alpaca</option></select></label>
          <label>Expiry<input type="date" value={form.expiry} disabled={editingIndex !== null} onChange={(event) => setForm({ ...form, expiry: event.target.value, instrumentId: "" })} /></label>
          <label>Type<select value={form.optionType} disabled={editingIndex !== null} onChange={(event) => setForm({ ...form, optionType: event.target.value as "call" | "put", instrumentId: "" })}><option value="call">Call</option><option value="put">Put</option></select></label>
          <button type="button" className="secondary-button load-contracts" disabled={editingIndex !== null || loadingContracts} onClick={() => void loadContracts()}>{loadingContracts ? "Loading..." : "Load contracts"}</button>
          <label className="instrument-field">Instrument<select aria-label="Instrument" value={form.instrumentId} required onChange={(event) => setForm({ ...form, instrumentId: event.target.value })}>
            {form.instrumentId && !contracts.some((row) => row.instrument_id === form.instrumentId) ? <option value={form.instrumentId}>{form.instrumentId}</option> : null}
            <option value="">Select a verified contract</option>
            {contracts.map((contract) => <option key={contract.instrument_id} value={contract.instrument_id}>{contract.instrument_id}</option>)}
          </select></label>
          <label>Quantity<input type="number" step="any" value={form.quantity} required onChange={(event) => setForm({ ...form, quantity: event.target.value })} /></label>
          <label>Cost Price<input type="number" min="0" step="any" value={form.costPrice} required onChange={(event) => setForm({ ...form, costPrice: event.target.value })} /></label>
        </div>
        <div className="modal-actions"><button type="button" className="secondary-button" onClick={() => setDialogOpen(false)}>Cancel</button><button className="primary-button" disabled={busy}>Save as new version</button></div>
      </form>
    </div> : null}
  </section>;
}

function RiskWorkspace({
  portfolio,
  riskRun,
  busy,
  error,
  onRun,
}: {
  portfolio: PortfolioVersion | null;
  riskRun: RiskRun | null;
  busy: boolean;
  error: string;
  onRun: () => Promise<void>;
}) {
  const spotShocks = [-10, -5, -2, 0, 2, 5, 10];
  const volShocks = [-5, -2, 0, 2, 5];
  return <section className="business-workspace">
    <div className="workspace-hero"><div><span>REPRODUCIBLE ANALYTICS</span><h1>Portfolio Risk</h1><p>Greeks and scenario P&amp;L are bound to a portfolio version and a validated published surface.</p></div>
      <button className="run-risk-button" disabled={!portfolio || busy} onClick={() => void onRun()}>{busy ? "Preparing surfaces..." : "Prepare surfaces & run risk"}</button>
    </div>
    {error ? <div className="workspace-error">{error}</div> : null}
    {!portfolio ? <div className="empty-workspace">Import or create a portfolio first.</div> : !riskRun ? <div className="empty-workspace">Ready to prepare one validated surface per underlying and calculate the default 7 x 5 scenario matrix.</div> : riskRun.status !== "completed" ? <div className="empty-workspace">{riskRun.status === "failed" ? riskRun.error : `Risk stage: ${riskRun.preparation?.stage ?? "running"}`}</div> :
      <>
        <div className="risk-method">Method: Greek approximation. Results are reported separately by currency.</div>
        <div className="surface-reference-grid">{Object.entries(riskRun.surface_references ?? {}).map(([symbol, reference]) => <div key={symbol}><b>{symbol}</b><span>{reference.action} · {reference.coverage_start} to {reference.coverage_end}</span><code>{reference.surface_version_id}</code></div>)}</div>
        {Object.entries(riskRun.totals_by_currency ?? {}).map(([currency, totals]) =>
          <div className="risk-kpis" key={currency}>{Object.entries(totals).map(([key, value]) => <div key={`${currency}-${key}`}><span>{currency} · {key.replace("_", " ")}</span><b>{number(value, 2)}</b></div>)}</div>
        )}
        <div className="workspace-grid risk-layout">
          <section className="work-card table-card"><h2>Position risk</h2><table><thead><tr><th>Instrument</th><th>CCY</th><th>Model</th><th>Value</th><th>P&amp;L</th><th>Delta</th><th>Gamma</th><th>Vega</th><th>Theta</th></tr></thead>
            <tbody>{(riskRun.positions ?? []).map((row) => <tr key={row.instrument_id}><td>{row.instrument_id}</td><td>{row.currency}</td><td>{row.model}</td><td>{number(row.market_value ?? 0, 2)}</td><td>{number(row.pnl ?? 0, 2)}</td><td>{number(row.delta ?? 0, 2)}</td><td>{number(row.gamma ?? 0, 2)}</td><td>{number(row.vega ?? 0, 2)}</td><td>{number(row.theta ?? 0, 2)}</td></tr>)}</tbody></table></section>
          <section className="work-card scenario-card"><h2>Scenario P&amp;L</h2><table><thead><tr><th>Spot / Vol</th>{volShocks.map((shock) => <th key={shock}>{shock > 0 ? "+" : ""}{shock} vol</th>)}</tr></thead>
            <tbody>{spotShocks.map((spot) => <tr key={spot}><th>{spot > 0 ? "+" : ""}{spot}%</th>{volShocks.map((vol) => {
              const scenario = (riskRun.scenarios ?? []).find((row) => row.spot_shock === spot / 100 && row.vol_shock === vol / 100);
              const values = Object.entries(scenario?.pnl_by_currency ?? {});
              return <td className={values.every(([, value]) => value >= 0) ? "positive" : "negative"} key={vol}>{values.map(([currency, value]) => <span key={currency}>{currency} {number(value, 0)}</span>)}</td>;
            })}</tr>)}</tbody></table></section>
        </div>
      </>}
  </section>;
}

function QuoteTable({ quotes }: { quotes: Quote[] }) {
  return <div className="quote-table"><table><thead><tr><th>Type</th><th>Strike</th><th>Bid</th><th>Ask</th><th>Mid</th><th>Volume</th><th>OI</th><th>IV</th></tr></thead><tbody>{quotes.map((quote) => <tr className={Math.abs(quote.moneyness - 1) < 0.035 ? "near-atm" : ""} key={`${quote.expiry}-${quote.strike}-${quote.option_type}`}><td>{quote.option_type === "call" ? "C" : "P"}</td><td>{quote.strike.toFixed(quote.strike < 10 ? 3 : 1)}</td><td>{quote.bid.toFixed(2)}</td><td>{quote.ask.toFixed(2)}</td><td>{quote.mid.toFixed(2)}</td><td>{quote.volume === null ? "—" : quote.volume.toLocaleString()}</td><td>{quote.open_interest === null ? "—" : quote.open_interest.toLocaleString()}</td><td>{(quote.implied_volatility * 100).toFixed(2)}%</td></tr>)}</tbody></table>{quotes.length === 0 ? <div className="empty-table">No quotes match the current filters.</div> : null}</div>;
}

function DiagnosticSection({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="diagnostic-section"><h3>{title}</h3>{children}</section>;
}

function Metric({ label, value: rawValue, success: rawSuccess, locked }: { label: string; value: string; success?: boolean; locked?: boolean }) {
  return <div className="metric"><span>{label}</span><b className={rawSuccess ? "success" : ""}>{rawValue}{locked ? "  ⌑" : ""}</b></div>;
}

function LoadingState({ job, copy, error, apiBaseUrl }: { job: Job | null; copy: string; error: string; apiBaseUrl: string }) {
  return <div className="loading-state"><div className="loading-orbit" /><strong>{error || copy}</strong><span>{error ? `API: ${apiBaseUrl}` : `${job?.progress ?? 0}%`}</span>{!error ? <div className="progress-track"><i style={{ width: `${job?.progress ?? 0}%` }} /></div> : null}</div>;
}

function JobPanel({ jobs, copy }: { jobs: Job[]; copy: ReturnType<typeof useCopy> }) {
  return <section className="jobs-panel"><div className="jobs-tabs"><h2>{copy.jobs}</h2><span className="active">{copy.running} ({jobs.filter((item) => item.status === "running" || item.status === "queued").length})</span><span>{copy.completed} ({jobs.filter((item) => item.status === "completed").length})</span><span>{copy.failed} ({jobs.filter((item) => item.status === "failed").length})</span></div><div className="job-rows">{jobs.slice(0, 3).map((item) => <div className="job-row" key={item.id}><code>{item.id}</code><span>{item.underlying}</span><span>SABR (Hagan)</span><span className={`job-status ${item.status}`}>● {item.status}</span><div className="job-progress"><i style={{ width: `${item.progress}%` }} /></div><b>{item.progress}%</b><time>{new Date(item.updated_at).toLocaleTimeString()}</time></div>)}</div></section>;
}

export default App;
