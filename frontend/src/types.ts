export type Quote = {
  expiry: string;
  option_type: "call" | "put";
  strike: number;
  bid: number;
  ask: number;
  mid: number;
  volume: number | null;
  open_interest: number | null;
  implied_volatility: number;
  forward: number;
  moneyness: number;
};

export type UnderlyingDescriptor = {
  symbol: string;
  name: string;
  market: "US" | "CN";
  currency: string;
  asset_type: string;
  provider: "snapshot" | "yahoo" | "imported" | string;
  capabilities: string[];
  market_snapshot_id?: string;
  valuation_date?: string;
  data_feed?: string;
  delayed?: boolean;
};

export type Calibration = {
  expiry: string;
  maturity: number;
  forward: number;
  alpha: number;
  beta: number;
  rho: number;
  nu: number;
  rmse: number;
  success: boolean;
  iterations: number;
};

export type SmilePoint = {
  expiry: string;
  maturity: number;
  moneyness: number;
  strike: number;
  market_iv: number;
  model_iv: number;
};

export type SurfacePoint = {
  expiry: string;
  maturity: number;
  moneyness: number;
  strike: number;
  iv: number;
};

export type ValidationCheck = {
  name: string;
  status: "pass" | "fail";
  violation_count: number;
  violations: Array<Record<string, string | number>>;
};

export type CalibrationResult = {
  calibrations: Calibration[];
  smiles: SmilePoint[];
  surface: SurfacePoint[];
  residuals: Array<SmilePoint & { residual: number }>;
  quotes: Quote[];
  summary: {
    expiries: number;
    observations: number;
    rmse: number;
    max_abs_error: number;
    converged: boolean;
  };
  data_quality: {
    raw_count: number;
    clean_count: number;
    rejections: Record<string, number>;
  };
  metadata: {
    underlying: string;
    source: string;
    valuation_date: string;
    beta: number;
    forward_source: string;
    provider_diagnostics?: {
      provider: string;
      feed: string;
      fetched_at: string;
      raw_count: number;
      accepted_count: number;
      rejection_counts: Record<string, number>;
      delayed: boolean;
      disclaimer: string;
      cache_hit: boolean;
    };
  };
  validation: {
    status: "pass" | "fail";
    method: string;
    checks: Record<"monotonicity" | "butterfly" | "calendar" | "density", ValidationCheck>;
  };
  publication: {
    status: "publishable" | "blocked";
    projection_applied: boolean;
    max_adjustment: number;
  };
};

export type Job = {
  id: string;
  underlying: string;
  market: string;
  source: string;
  valuation_date: string;
  status: "queued" | "running" | "completed" | "failed";
  progress: number;
  created_at: string;
  updated_at: string;
  error: string | null;
  result: CalibrationResult | null;
};

export type PortfolioVersion = {
  id: string;
  status: "ready" | "rejected";
  position_count: number;
  positions: PositionRisk[];
  errors: Array<{ line: number; instrument_id: string; error: string }>;
};

export type InstrumentSpec = {
  instrument_id: string;
  asset_class: "equity" | "etf" | "index" | "future" | "option";
  underlying: string;
  exchange: string;
  currency: string;
  multiplier: number;
  exercise_style: "none" | "european" | "american";
  settlement: "cash" | "physical";
  option_type?: "call" | "put" | null;
  strike?: number | null;
  expiry?: string | null;
  underlying_type?: "spot" | "future";
};

export type PositionRisk = {
  portfolio: string;
  book: string;
  instrument_id: string;
  quantity: number;
  cost_price: number;
  currency?: string;
  model?: string;
  price?: number;
  market_value?: number;
  pnl?: number;
  delta?: number;
  gamma?: number;
  vega?: number;
  theta?: number;
};

export type SurfaceVersion = {
  id: string;
  status: "published";
  underlying: string;
  valuation_date: string;
  market_snapshot_id: string;
};

export type RiskRun = {
  id: string;
  status: "queued" | "running" | "completed" | "failed";
  portfolio_version_id: string;
  market_snapshot_id?: string | null;
  surface_version_id?: string | null;
  surface_policy?: "auto_expand" | "explicit";
  method: "greek_approximation";
  error?: string;
  preparation?: { stage: string; error?: string };
  surface_references?: Record<string, {
    surface_version_id: string;
    market_snapshot_id: string;
    coverage_start?: string;
    coverage_end?: string;
    action: "reused" | "generated" | "explicit";
  }>;
  positions?: PositionRisk[];
  totals_by_currency?: Record<
    string,
    Record<"market_value" | "pnl" | "delta" | "gamma" | "vega" | "theta", number>
  >;
  base_currency_total?: Record<string, number> | null;
  scenarios?: Array<{
    spot_shock: number;
    vol_shock: number;
    pnl_by_currency: Record<string, number>;
  }>;
};
