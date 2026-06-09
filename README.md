# SABR Volatility Surface Fitting

An end-to-end, bilingual, single-user local volatility and portfolio-risk platform for cleaning option
chains, calibrating fixed-beta SABR smiles, publishing validated surfaces, importing
versioned positions, and calculating Greeks and scenario P&L.

Curve Lab is a local research application. It does not provide tenant isolation or
claim to be safe for shared, remote multi-user deployment.

![Curve Lab dashboard](docs/images/curve-lab-dashboard.png)

## Why this project

Black-Scholes assumes a constant volatility. Real option markets exhibit skew and
smile across strike, plus a term structure across expiry. Curve Lab implements the
workflow used to turn discrete market quotes into a model-consistent surface:

```text
option chain -> liquidity/noise filters -> OTM quote selection -> IV inversion
             -> per-expiry SABR calibration -> surface grid -> diagnostics
```

The default dataset is deterministic and offline, so the repository remains
reproducible without credentials. It includes representative snapshots for:

- `SPY`: US ETF option-chain conventions.
- `510300`: China CSI 300 ETF option-chain conventions, labeled as end-of-day data.

Live providers are isolated behind `MarketDataProvider`. Yahoo Public is installed
with the core project and is the zero-configuration US research source. Alpaca Free
Indicative can be enabled with server-side credentials without exposing secrets to
the browser. Tushare remains an optional deployment-specific integration.

## SABR model

The model follows Hagan's lognormal implied-volatility approximation:

```text
dF_t     = alpha_t F_t^beta dW_t
d alpha_t = nu alpha_t dZ_t
dW_t dZ_t = rho dt
```

Curve Lab uses the common stable calibration policy:

- `F` is external, derived from spot, rates and dividend yield.
- `beta` is fixed (`0.5` by default).
- `alpha`, `rho`, and `nu` are fitted with bounded robust least squares.
- Liquidity weights use volume and open interest.
- Calibration is performed independently by expiry before generating a common
  moneyness grid.

This avoids the identifiability problems created by fitting `F`, `beta`, and all
stochastic-volatility parameters simultaneously.

## Features

- Deterministic US/CN option-chain snapshots and provider interfaces.
- Bid/ask, liquidity, spread, moneyness, OTM, and MAD-based IV filtering.
- Black-76 pricing and implied-volatility inversion.
- Hagan SABR approximation with bounded robust calibration.
- Interactive Plotly WebGL surface with wheel zoom, orbit/pan, axis projections,
  coordinate hover, click-to-pin crosshairs, camera persistence, and PNG export.
- Price-space monotonicity, strike convexity, calendar total-variance, and
  risk-neutral-density checks. Failed surfaces are blocked from publication.
- Put-call-parity forward inference when matched quotes exist, with explicit
  spot/rate/dividend fallback metadata.
- Immutable market snapshot, surface, portfolio, and asynchronous risk-run versions.
- Strict position CSV import plus modal add/edit/delete workflows. Every change creates
  a new immutable portfolio version, and option contracts must come from a verified chain.
- BSM European and CRR American pricing with Delta, Gamma, Vega, and Theta.
- Default 7 x 5 Greek-approximation scenario matrix and CSV/XLSX risk exports.
- Searchable ticker input: built-in SPY/510300 snapshots, current US option chains
  through Yahoo Public or Alpaca Indicative, and imported normalized snapshots for
  China-market symbols.
- Chinese/English UI, underlying/expiry/type/liquidity controls.
- Settings center with four professional themes, three density levels, runtime API
  connection testing, timeouts, and session-only Bearer authentication.
- FastAPI local mode with optional Bearer access control. It is not a multi-user
  authorization boundary.
- SQLite/thread mode for local work; PostgreSQL + Redis/RQ in Docker Compose.
- Nginx reverse proxy with baseline security headers.

## Local development

Python 3.11+ and Node.js 20+ are required.

```powershell
python -m pip install -e ".[dev]"
cd frontend
npm install
cd ..
npm run dev:stack
```

The command keeps both services alive and stops both when you press `Ctrl+C`:

- Dashboard: `http://127.0.0.1:5173`
- API service page: `http://127.0.0.1:8765`
- API health: `http://127.0.0.1:8765/api/health`

Port `8765` is not the React dashboard. Opening it directly shows API service
information. If the API terminal is closed, the dashboard will report the exact
connection address and remain offline until the process is restarted.

For separate terminals, keep both commands running. Both commands bind loopback by
default:

```powershell
# Terminal 1, repository root
python -m uvicorn sabr_platform.api:app --app-dir backend --host 127.0.0.1 --port 8765

# Terminal 2
cd frontend
npm run dev
```

The Settings drawer can change language, density, theme, preferred US market-data
provider, API Base URL, request timeout, and an optional Bearer Token. Appearance
and connection settings persist in `localStorage`; the token is restricted to
`sessionStorage`. Alpaca credentials are never stored in the browser. Configure:

```dotenv
CURVE_LAB_ALPACA_API_KEY=your-key-id
CURVE_LAB_ALPACA_API_SECRET=your-secret-key
```

Restart the API after changing these values. The free Alpaca feed is indicative
and must not be presented as OPRA real-time data.

Yahoo's local timezone/cookie cache defaults to the operating-system temporary
directory. Override it with `CURVE_LAB_YFINANCE_CACHE` only when a deployment
requires a specific writable cache location.

![Curve Lab settings center](docs/images/settings-center.png)

## Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Open `http://127.0.0.1:8080`. Compose publishes only to loopback.

Non-local deployment is intentionally unsupported. The API refuses to start with
Demo mode outside `CURVE_LAB_ENVIRONMENT=local`. A future team edition would require
OIDC, workspace ownership, object-level authorization and a separate threat model.

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Health and mode |
| `GET` | `/api/underlyings` | Supported instruments |
| `GET` | `/api/underlyings/search` | Search built-in, imported and US ticker candidates |
| `POST` | `/api/underlyings/resolve` | Verify a ticker/provider capability |
| `GET` | `/api/templates/portfolio.csv` | Download the standard position template |
| `GET` | `/api/quotes/{underlying}` | Reproducible raw snapshot |
| `POST` | `/api/calibrations` | Queue a calibration |
| `GET` | `/api/calibrations` | Job history |
| `GET` | `/api/calibrations/{job_id}` | Progress and result |
| `GET` | `/api/instruments` | Built-in and persisted dynamic instrument master |
| `GET` | `/api/instruments/search` | Search verified contracts from a current option chain |
| `POST` | `/api/market-snapshots/import` | Import normalized option-chain CSV |
| `POST` | `/api/portfolios/import` | Import and validate position CSV |
| `POST` | `/api/portfolios` | Create an immutable portfolio version from JSON positions |
| `POST` | `/api/surfaces/{job_id}/publish` | Publish a validated surface version |
| `POST` | `/api/risk-runs` | Run version-bound portfolio risk |
| `GET` | `/api/risk-runs/{id}` | Poll an asynchronous risk run |
| `GET` | `/api/risk-runs/{id}/export.csv` | Export position risk |
| `GET` | `/api/risk-runs/{id}/export.xlsx` | Export position and scenario sheets |

Position CSV contract:

```csv
portfolio,book,instrument_id,quantity,cost_price
Main,Equity,SPY,50,575
Main,Vol,SPY-20261218-C-600,2,12.5
Main,Hedge,SPY-20261218-P-560,-1,10.2
China,Equity,510300,10000,4.02
China,Vol,510300-20261223-C-4.10,3,0.18
China,Hedge,510300-20261223-P-3.90,-2,0.14
```

The same file is available at `templates/portfolio-template.csv` and from the
Portfolio workspace. Imports reject missing columns, unknown contracts, duplicate
rows, non-finite numbers and oversized files instead of guessing.

Risk runs use `surface_policy: "auto_expand"` by default. The API groups positions by
underlying, reuses a published surface only when it covers every required expiry and
strike, and otherwise calibrates a wider surface from real provider expiries. This is
not mathematical extrapolation: if a provider cannot supply adequate contracts, the
entire risk run is blocked and reports the failing preparation stage.

Database schema changes are managed with Alembic:

```powershell
alembic upgrade head
```

Example:

```json
{
  "symbol": "SPY",
  "market": "US",
  "provider": "snapshot",
  "valuation_date": "2026-06-09",
  "beta": 0.5
}
```

## Validation

```powershell
python -m pytest -q
cd frontend
npm run build
```

Tests cover synthetic calibration, explicit arbitrage violations, analytic Greeks
against finite differences, CSV validation, asynchronous surface publication,
portfolio risk, and CSV/XLSX exports.

## Repository structure

```text
backend/sabr_platform/  pricing, SABR, cleaning, providers, jobs, API
frontend/src/           Curve Lab React interface and Plotly/SVG charts
tests/                  numerical and API tests
deploy/                 Nginx production configuration
docker-compose.yml      PostgreSQL, Redis, API, worker, web
```

## Data and model limitations

- Included quotes are synthetic deterministic snapshots, not investment advice.
- Portfolio totals remain separated by currency unless a versioned FX snapshot is
  explicitly supplied; the current release does not create a synthetic base total.
- Scenario P&L is a Greek approximation, not full bump-and-reprice.
- Tushare's standard option endpoint is end-of-day; it must not be presented as a
  realtime exchange T-shaped quote feed.
- Yahoo Finance is convenient for research but is not an exchange-grade SLA source.
- Alpaca Free Indicative options data is delayed/indicative and is not OPRA real-time.
- Failing surfaces are rejected rather than automatically projected. A constrained
  no-arbitrage projection optimizer remains a future model-governance enhancement.
- American exercise, discrete dividends, settlement conventions, and vendor symbol
  mapping require market-specific production adapters.
- The built-in instrument master is deliberately small. Production use requires a
  licensed security master and approved market-data adapter.
