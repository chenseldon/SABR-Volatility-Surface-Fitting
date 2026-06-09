import type { AppSettings } from "./settings";
import { normalizeApiBaseUrl } from "./settings";
import type {
  Job,
  InstrumentSpec,
  PositionRisk,
  PortfolioVersion,
  RiskRun,
  SurfaceVersion,
  UnderlyingDescriptor,
} from "./types";

export type ApiErrorKind = "network" | "timeout" | "http" | "cancelled";

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly kind: ApiErrorKind,
    public readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export type Health = {
  status: string;
  version: string;
  demo_mode: boolean;
  deployment_mode: "local";
  multi_user_isolation: false;
  market_data?: {
    providers: Record<string, {
      configured: boolean;
      feed: string;
    }>;
  };
};

export type ApiClient = ReturnType<typeof createApiClient>;

function joinSignal(external: AbortSignal | undefined, controller: AbortController) {
  if (!external) return () => undefined;
  if (external.aborted) controller.abort();
  const abort = () => controller.abort();
  external.addEventListener("abort", abort, { once: true });
  return () => external.removeEventListener("abort", abort);
}

async function responseErrorMessage(response: Response): Promise<string> {
  const text = await response.text();
  if (!text) return `API returned HTTP ${response.status}.`;
  try {
    const payload = JSON.parse(text) as { detail?: unknown };
    if (typeof payload.detail === "string") return payload.detail;
  } catch {
    // Plain-text API and proxy errors remain useful as-is.
  }
  return text;
}

export function createApiClient(settings: AppSettings, bearerToken = "") {
  const apiBaseUrl = normalizeApiBaseUrl(settings.apiBaseUrl);

  async function request<T>(
    path: string,
    init: RequestInit = {},
    externalSignal?: AbortSignal,
  ): Promise<T> {
    const controller = new AbortController();
    const detach = joinSignal(externalSignal, controller);
    let timedOut = false;
    const timer = window.setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, settings.timeoutMs);
    const headers = new Headers(init.headers);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    if (bearerToken.trim()) headers.set("Authorization", `Bearer ${bearerToken.trim()}`);

    try {
      const response = await fetch(`${apiBaseUrl}${path}`, {
        ...init,
        headers,
        signal: controller.signal,
      });
      if (!response.ok) {
        throw new ApiError(
          await responseErrorMessage(response),
          "http",
          response.status,
        );
      }
      return await response.json() as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      if (controller.signal.aborted) {
        if (timedOut) {
          throw new ApiError(
            `API request timed out after ${settings.timeoutMs} ms.`,
            "timeout",
          );
        }
        throw new ApiError("API request was cancelled.", "cancelled");
      }
      throw new ApiError(
        `Cannot reach ${apiBaseUrl}. Keep the API process running and check CORS or firewall settings.`,
        "network",
      );
    } finally {
      window.clearTimeout(timer);
      detach();
    }
  }

  return {
    apiBaseUrl,
    health: (signal?: AbortSignal) => request<Health>("/health", {}, signal),
    searchUnderlyings: (
      query: string,
      provider?: "yahoo" | "alpaca",
      signal?: AbortSignal,
    ) =>
      request<UnderlyingDescriptor[]>(
        `/underlyings/search?q=${encodeURIComponent(query)}${provider ? `&provider=${provider}` : ""}`,
        {},
        signal,
      ),
    resolveUnderlying: (
      symbol: string,
      market: "US" | "CN",
      provider?: string,
      signal?: AbortSignal,
    ) =>
      request<UnderlyingDescriptor>(
        "/underlyings/resolve",
        {
          method: "POST",
          body: JSON.stringify({ symbol, market, provider: provider || null }),
        },
        signal,
      ),
    createCalibration: (
      underlying: UnderlyingDescriptor,
      valuationDate: string,
      signal?: AbortSignal,
    ) =>
      request<Job>(
        "/calibrations",
        {
          method: "POST",
          body: JSON.stringify({
            symbol: underlying.symbol,
            market: underlying.market,
            provider: underlying.provider,
            market_snapshot_id: underlying.market_snapshot_id || null,
            valuation_date: valuationDate,
            beta: 0.5,
          }),
        },
        signal,
      ),
    getCalibration: (jobId: string, signal?: AbortSignal) =>
      request<Job>(`/calibrations/${encodeURIComponent(jobId)}`, {}, signal),
    listCalibrations: (signal?: AbortSignal) =>
      request<Job[]>("/calibrations?limit=8", {}, signal),
    importPortfolio: (content: string, signal?: AbortSignal) =>
      request<PortfolioVersion>(
        "/portfolios/import",
        { method: "POST", headers: { "Content-Type": "text/csv" }, body: content },
        signal,
      ),
    listPortfolios: (signal?: AbortSignal) =>
      request<Array<{ id: string; status: string; payload: PortfolioVersion }>>(
        "/portfolios",
        {},
        signal,
      ),
    searchInstruments: (
      symbol: string,
      provider?: string,
      expiry?: string,
      optionType?: "call" | "put",
      signal?: AbortSignal,
    ) => {
      const params = new URLSearchParams({ symbol });
      if (provider) params.set("provider", provider);
      if (expiry) params.set("expiry", expiry);
      if (optionType) params.set("option_type", optionType);
      return request<InstrumentSpec[]>(
        `/instruments/search?${params.toString()}`,
        {},
        signal,
      );
    },
    createPortfolioVersion: (
      positions: PositionRisk[],
      instruments: InstrumentSpec[] = [],
      baseVersionId?: string,
      signal?: AbortSignal,
    ) =>
      request<PortfolioVersion>(
        "/portfolios",
        {
          method: "POST",
          body: JSON.stringify({
            positions,
            instruments,
            base_version_id: baseVersionId || null,
          }),
        },
        signal,
      ),
    publishSurface: (jobId: string, signal?: AbortSignal) =>
      request<SurfaceVersion>(
        `/surfaces/${encodeURIComponent(jobId)}/publish`,
        { method: "POST" },
        signal,
      ),
    createRiskRun: (
      portfolioVersionId: string,
      valuationDate: string,
      providerByUnderlying: Record<string, string> = {},
      signal?: AbortSignal,
    ) =>
      request<RiskRun>(
        "/risk-runs",
        {
          method: "POST",
          body: JSON.stringify({
            portfolio_version_id: portfolioVersionId,
            valuation_date: valuationDate,
            surface_policy: "auto_expand",
            provider_by_underlying: providerByUnderlying,
          }),
        },
        signal,
      ),
    getRiskRun: (riskId: string, signal?: AbortSignal) =>
      request<RiskRun>(`/risk-runs/${encodeURIComponent(riskId)}`, {}, signal),
    portfolioTemplate: async (signal?: AbortSignal) => {
      const controller = new AbortController();
      const detach = joinSignal(signal, controller);
      const timer = window.setTimeout(() => controller.abort(), settings.timeoutMs);
      try {
        const headers = new Headers();
        if (bearerToken.trim()) headers.set("Authorization", `Bearer ${bearerToken.trim()}`);
        const response = await fetch(`${apiBaseUrl}/templates/portfolio.csv`, {
          headers,
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new ApiError(
            await responseErrorMessage(response),
            "http",
            response.status,
          );
        }
        return await response.blob();
      } finally {
        window.clearTimeout(timer);
        detach();
      }
    },
    report: async (jobId: string, signal?: AbortSignal) => {
      const controller = new AbortController();
      const detach = joinSignal(signal, controller);
      let timedOut = false;
      const timer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, settings.timeoutMs);
      try {
        const headers = new Headers();
        if (bearerToken.trim()) headers.set("Authorization", `Bearer ${bearerToken.trim()}`);
        const response = await fetch(
          `${apiBaseUrl}/calibrations/${encodeURIComponent(jobId)}/report`,
          { headers, signal: controller.signal },
        );
        if (!response.ok) {
          throw new ApiError(
            await responseErrorMessage(response),
            "http",
            response.status,
          );
        }
        return {
          blob: await response.blob(),
          filename: `${jobId}-report.html`,
        };
      } catch (error) {
        if (error instanceof ApiError) throw error;
        if (controller.signal.aborted) {
          throw new ApiError(
            timedOut ? `Report download timed out after ${settings.timeoutMs} ms.` : "Report download was cancelled.",
            timedOut ? "timeout" : "cancelled",
          );
        }
        throw new ApiError(`Cannot download report from ${apiBaseUrl}.`, "network");
      } finally {
        window.clearTimeout(timer);
        detach();
      }
    },
  };
}

export function describeApiError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "http") return `API error${error.status ? ` (${error.status})` : ""}: ${error.message}`;
    return error.message;
  }
  return error instanceof Error ? error.message : "Unknown API error.";
}
