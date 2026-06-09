from __future__ import annotations

import csv
import io
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from functools import lru_cache
from html import escape
from pathlib import Path
from uuid import uuid4

from fastapi import Body, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, model_validator

from .auth import Principal, current_principal
from .cleaning import apply_put_call_parity_forwards, clean_quotes
from .jobs import CalibrationService
from .providers import (
    AlpacaProvider,
    ImportedSnapshotProvider,
    MarketDataProviderError,
    SnapshotProvider,
    YahooProvider,
    search_yahoo_underlyings,
)
from .portfolio import (
    InstrumentRepository,
    InstrumentSpec,
    parse_positions_csv,
    validate_positions,
)
from .risk import run_portfolio_risk, surface_volatility
from .settings import Settings, get_settings
from .store import JobStore
from .surface import calibrate_surface
from .underlyings import (
    BUILT_IN_UNDERLYINGS,
    descriptor_for_provider,
    inferred_descriptor,
    normalize_symbol,
)


class CalibrationRequest(BaseModel):
    symbol: str | None = None
    underlying: str | None = None
    market: str = Field(pattern=r"^(US|CN)$")
    provider: str | None = None
    source: str | None = None
    market_snapshot_id: str | None = None
    valuation_date: date = Field(default_factory=date.today)
    beta: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def normalize_compatibility_fields(self):
        self.symbol = normalize_symbol(self.symbol or self.underlying or "")
        self.provider = self.provider or self.source or (
            "snapshot" if self.symbol in BUILT_IN_UNDERLYINGS else "yahoo"
        )
        if self.provider not in {"snapshot", "yahoo", "alpaca", "tushare", "imported"}:
            raise ValueError("unsupported provider")
        if self.provider == "imported" and not self.market_snapshot_id:
            raise ValueError("market_snapshot_id is required for imported provider")
        return self


class RiskRunRequest(BaseModel):
    portfolio_version_id: str
    market_snapshot_id: str | None = None
    surface_version_id: str | None = None
    surface_policy: str = Field(default="auto_expand", pattern=r"^(auto_expand|explicit)$")
    provider_by_underlying: dict[str, str] = Field(default_factory=dict)
    valuation_date: date = Field(default_factory=date.today)
    spot_shocks: list[float] = Field(
        default_factory=lambda: [-0.10, -0.05, -0.02, 0.0, 0.02, 0.05, 0.10],
        min_length=1,
        max_length=25,
    )
    vol_shocks: list[float] = Field(
        default_factory=lambda: [-0.05, -0.02, 0.0, 0.02, 0.05],
        min_length=1,
        max_length=25,
    )

    @model_validator(mode="after")
    def validate_shocks(self):
        if any(not math.isfinite(value) for value in self.spot_shocks + self.vol_shocks):
            raise ValueError("scenario shocks must be finite")
        if any(value <= -1.0 or value > 2.0 for value in self.spot_shocks):
            raise ValueError("spot shocks must be greater than -100% and at most +200%")
        if any(value < -2.0 or value > 5.0 for value in self.vol_shocks):
            raise ValueError("volatility shocks are outside supported bounds")
        if self.surface_policy == "explicit" and (
            not self.market_snapshot_id or not self.surface_version_id
        ):
            raise ValueError(
                "market_snapshot_id and surface_version_id are required for explicit policy"
            )
        if len(self.provider_by_underlying) > 50:
            raise ValueError("provider mapping exceeds the supported underlying limit")
        normalized_providers: dict[str, str] = {}
        for symbol, provider in self.provider_by_underlying.items():
            normalized_symbol = normalize_symbol(symbol)
            if provider not in {"snapshot", "yahoo", "alpaca", "imported"}:
                raise ValueError(f"unsupported risk provider for {normalized_symbol}")
            normalized_providers[normalized_symbol] = provider
        self.provider_by_underlying = normalized_providers
        return self


class PortfolioVersionRequest(BaseModel):
    positions: list[dict] = Field(min_length=1, max_length=10_000)
    instruments: list[dict] = Field(default_factory=list, max_length=2_000)
    base_version_id: str | None = None


class ResolveUnderlyingRequest(BaseModel):
    symbol: str
    market: str = Field(default="US", pattern=r"^(US|CN)$")
    provider: str | None = Field(
        default=None,
        pattern=r"^(snapshot|yahoo|alpaca|imported)$",
    )


def spreadsheet_safe(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


@lru_cache
def calibration_service() -> CalibrationService:
    settings = get_settings()
    return CalibrationService(
        JobStore(settings.resolved_database_url),
        job_mode=settings.job_mode,
        redis_url=settings.redis_url,
        alpaca_api_key=settings.alpaca_api_key,
        alpaca_api_secret=settings.alpaca_api_secret,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.environment != "local" and settings.demo_mode:
        raise RuntimeError("Demo mode is only supported in local deployment mode")
    if settings.environment != "local" and settings.jwt_secret == "change-me-before-production":
        raise RuntimeError("CURVE_LAB_JWT_SECRET must be changed outside local mode")
    service = CalibrationService(
        JobStore(settings.resolved_database_url),
        job_mode=settings.job_mode,
        redis_url=settings.redis_url,
        alpaca_api_key=settings.alpaca_api_key,
        alpaca_api_secret=settings.alpaca_api_secret,
    )
    instrument_repository = InstrumentRepository(service.store)
    app = FastAPI(title=settings.app_name, version="0.4.0")
    risk_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="risk")
    app.dependency_overrides[get_settings] = lambda: settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/", response_class=HTMLResponse)
    def service_home() -> HTMLResponse:
        return HTMLResponse(
            """<!doctype html><html><head><meta charset="utf-8">
<title>Curve Lab API</title><style>
body{font:16px/1.5 system-ui;max-width:760px;margin:64px auto;padding:0 24px;color:#17232b}
code{background:#eef3f5;padding:2px 6px;border-radius:4px}a{color:#1f6feb}
</style></head><body><h1>Curve Lab API</h1>
<p>The API is running. This port serves data, not the React dashboard.</p>
<ul><li>Health: <a href="/api/health"><code>/api/health</code></a></li>
<li>OpenAPI: <a href="/docs"><code>/docs</code></a></li></ul>
<p>For local development, open <code>http://127.0.0.1:5173</code>.</p>
</body></html>"""
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/health")
    def health() -> dict:
        alpaca_configured = bool(
            settings.alpaca_api_key and settings.alpaca_api_secret
        )
        return {
            "status": "healthy",
            "version": "0.4.0",
            "demo_mode": settings.demo_mode,
            "deployment_mode": "local",
            "multi_user_isolation": False,
            "market_data": {
                "providers": {
                    "snapshot": {"configured": True, "feed": "offline"},
                    "yahoo": {"configured": True, "feed": "public"},
                    "alpaca": {
                        "configured": alpaca_configured,
                        "feed": "indicative",
                    },
                    "imported": {"configured": True, "feed": "saved-snapshot"},
                }
            },
        }

    @app.get("/api/underlyings")
    def underlyings(_: Principal = Depends(current_principal)) -> list[dict]:
        return [row.to_dict() for row in BUILT_IN_UNDERLYINGS.values()]

    @app.get("/api/underlyings/search")
    def search_underlyings(
        q: str = Query(default="", max_length=24),
        market: str | None = Query(default=None, pattern=r"^(US|CN)$"),
        provider: str | None = Query(default=None),
        _: Principal = Depends(current_principal),
    ) -> list[dict]:
        query = q.strip().upper()
        result = [
            row.to_dict()
            for row in BUILT_IN_UNDERLYINGS.values()
            if (not query or query in row.symbol or query in row.name.upper())
            and (not market or row.market == market)
            and (not provider or row.provider == provider)
        ]
        imported: dict[str, dict] = {}
        for snapshot in service.store.list_objects("market_snapshot"):
            for row in snapshot["payload"].get("rows", []):
                symbol = str(row.get("underlying", "")).upper()
                row_market = str(row.get("market", "")).upper()
                if not symbol or (query and query not in symbol):
                    continue
                if market and market != row_market:
                    continue
                imported[symbol] = inferred_descriptor(symbol, row_market).to_dict() | {
                    "provider": "imported",
                    "market_snapshot_id": snapshot["id"],
                    "valuation_date": row.get("valuation_date"),
                    "capabilities": ["quotes", "calibration", "risk"],
                }
        result.extend(imported.values())
        if query and (market in {None, "US"}) and provider in {None, "yahoo"}:
            try:
                result.extend(search_yahoo_underlyings(query))
            except MarketDataProviderError as exc:
                if not result:
                    status = 502 if exc.kind == "network" else 503
                    raise HTTPException(status_code=status, detail=str(exc)) from exc
        unique: dict[tuple[str, str, str], dict] = {}
        for row in result:
            unique[(row["provider"], row["market"], row["symbol"])] = row
        return list(unique.values())[:20]

    @app.post("/api/underlyings/resolve")
    def resolve_underlying(
        request: ResolveUnderlyingRequest,
        principal: Principal = Depends(current_principal),
    ) -> dict:
        symbol = normalize_symbol(request.symbol)
        if symbol in BUILT_IN_UNDERLYINGS and request.provider in {None, "snapshot"}:
            return BUILT_IN_UNDERLYINGS[symbol].to_dict()
        if request.market == "CN":
            imported = search_underlyings(
                q=symbol, market="CN", provider="imported", _=principal
            )
            exact = next((row for row in imported if row["symbol"] == symbol), None)
            if not exact:
                raise HTTPException(
                    status_code=404,
                    detail="CN symbol requires an imported normalized market snapshot",
                )
            return exact
        if request.provider not in {None, "yahoo", "alpaca"}:
            raise HTTPException(
                status_code=422,
                detail="Current US ticker resolution supports Yahoo or Alpaca",
            )
        selected_provider = request.provider or "yahoo"
        provider_instance = (
            AlpacaProvider(
                api_key=settings.alpaca_api_key,
                api_secret=settings.alpaca_api_secret,
            )
            if selected_provider == "alpaca"
            else YahooProvider()
        )
        try:
            chain = provider_instance.option_chain(symbol, date.today())
        except MarketDataProviderError as exc:
            status = {
                "credentials": 503,
                "rate_limit": 429,
                "data_quality": 422,
                "no_usable_quotes": 422,
                "network": 502,
            }.get(exc.kind, 503)
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except (RuntimeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return descriptor_for_provider(symbol, "US", selected_provider).to_dict() | {
            "capabilities": ["quotes", "calibration", "risk"],
            "data_feed": chain.diagnostics.feed,
            "delayed": chain.diagnostics.delayed,
        }

    @app.get("/api/templates/portfolio.csv")
    def portfolio_template(_: Principal = Depends(current_principal)) -> Response:
        template_path = Path(__file__).resolve().parents[2] / "templates" / "portfolio-template.csv"
        content = template_path.read_text(encoding="utf-8")
        return Response(
            content,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="portfolio-template.csv"'},
        )

    @app.get("/api/instruments")
    def instruments(_: Principal = Depends(current_principal)) -> list[dict]:
        return [instrument.to_dict() for instrument in instrument_repository.list()]

    @app.get("/api/instruments/search")
    def search_instruments(
        symbol: str = Query(min_length=1, max_length=24),
        provider: str | None = Query(default=None),
        expiry: date | None = Query(default=None),
        option_type: str | None = Query(default=None, pattern=r"^(call|put)$"),
        strike: float | None = Query(default=None, gt=0),
        principal: Principal = Depends(current_principal),
    ) -> list[dict]:
        normalized = normalize_symbol(symbol)
        source = provider or ("snapshot" if normalized in BUILT_IN_UNDERLYINGS else "yahoo")
        try:
            if source == "snapshot":
                chain = SnapshotProvider().option_chain(normalized, date.today())
            elif source == "yahoo":
                chain = YahooProvider(
                    required_expiry=expiry,
                    max_expiries=8,
                ).option_chain(normalized, date.today())
            elif source == "alpaca":
                chain = AlpacaProvider(
                    api_key=settings.alpaca_api_key,
                    api_secret=settings.alpaca_api_secret,
                ).option_chain(normalized, date.today())
            else:
                raise HTTPException(status_code=422, detail="unsupported instrument provider")
        except MarketDataProviderError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        descriptor = BUILT_IN_UNDERLYINGS.get(normalized)
        market = chain.quotes[0].market
        currency = descriptor.currency if descriptor else "USD"
        exchange = "SSE" if market == "CN" else "CBOE"
        multiplier = 10000 if market == "CN" else 100
        exercise_style = "european" if market == "CN" else "american"
        result: list[dict] = []
        seen: set[str] = set()
        for quote in chain.quotes:
            if expiry and quote.expiry != expiry:
                continue
            if option_type and quote.option_type != option_type:
                continue
            if strike and abs(quote.strike - strike) > max(0.0001, quote.strike * 0.00001):
                continue
            strike_text = (
                f"{quote.strike:.2f}" if quote.strike < 10 else f"{quote.strike:g}"
            )
            instrument_id = (
                f"{normalized}-{quote.expiry:%Y%m%d}-"
                f"{quote.option_type[0].upper()}-{strike_text}"
            )
            if instrument_id in seen:
                continue
            spec = InstrumentSpec(
                instrument_id,
                "option",
                normalized,
                exchange,
                currency,
                multiplier,
                exercise_style,
                "physical",
                quote.option_type,
                quote.strike,
                quote.expiry.isoformat(),
            )
            instrument_repository.save(spec, created_by=principal.subject)
            result.append(spec.to_dict())
            seen.add(instrument_id)
        return result[:500]

    @app.post("/api/market-snapshots/import", status_code=201)
    def import_market_snapshot(
        content: str = Body(media_type="text/csv"),
        principal: Principal = Depends(current_principal),
    ) -> dict:
        if len(content.encode("utf-8")) > settings.max_import_bytes:
            raise HTTPException(status_code=413, detail="market CSV exceeds local import limit")
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
        required = {
            "market", "underlying", "valuation_date", "expiry", "option_type",
            "strike", "bid", "ask", "volume", "open_interest", "spot", "rate",
            "dividend_yield",
        }
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise HTTPException(status_code=422, detail=f"missing required columns: {', '.join(missing)}")
        rows = []
        for line_number, row in enumerate(reader, start=2):
            if len(rows) >= settings.max_import_rows:
                raise HTTPException(status_code=413, detail="market CSV row limit exceeded")
            try:
                normalize_symbol(str(row["underlying"]))
                if any(len(str(value)) > 128 for value in row.values()):
                    raise ValueError("text fields must be at most 128 characters")
                if str(row["market"]).upper() not in {"US", "CN"}:
                    raise ValueError("market must be US or CN")
                date.fromisoformat(str(row["valuation_date"]))
                date.fromisoformat(str(row["expiry"]))
                if str(row["option_type"]).lower() not in {"call", "put"}:
                    raise ValueError("option_type must be call or put")
                numeric = [
                    float(row[column])
                    for column in (
                        "strike", "bid", "ask", "volume", "open_interest",
                        "spot", "rate", "dividend_yield",
                    )
                ]
                if any(not math.isfinite(value) for value in numeric):
                    raise ValueError("numeric values must be finite")
                if numeric[0] <= 0 or numeric[1] < 0 or numeric[2] <= numeric[1]:
                    raise ValueError("invalid strike or bid/ask")
            except (KeyError, TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"invalid market CSV row {line_number}: {exc}",
                ) from exc
            rows.append(row)
        snapshot_id = f"MKT-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        payload = {
            "schema_version": 1,
            "source": "csv",
            "row_count": len(rows),
            "columns": reader.fieldnames,
            "rows": rows,
        }
        service.store.create_object(
            snapshot_id, "market_snapshot", payload, created_by=principal.subject
        )
        preview = {**payload, "rows": rows[:10]}
        return {"id": snapshot_id, "status": "ready", **preview}

    @app.get("/api/market-snapshots")
    def market_snapshots(_: Principal = Depends(current_principal)) -> list[dict]:
        return service.store.list_objects("market_snapshot")

    @app.post("/api/portfolios/import", status_code=201)
    def import_portfolio(
        content: str = Body(media_type="text/csv"),
        principal: Principal = Depends(current_principal),
    ) -> dict:
        try:
            positions, errors = parse_positions_csv(content, instrument_repository)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        portfolio_id = f"PF-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        payload = {
            "schema_version": 1,
            "positions": positions,
            "position_count": len(positions),
            "errors": errors,
        }
        status = "ready" if positions else "rejected"
        service.store.create_object(
            portfolio_id, "portfolio", payload, created_by=principal.subject, status=status
        )
        return {"id": portfolio_id, "status": status, **payload}

    @app.post("/api/portfolios", status_code=201)
    def create_portfolio_version(
        request: PortfolioVersionRequest,
        principal: Principal = Depends(current_principal),
    ) -> dict:
        if request.base_version_id and not service.store.get_object(
            request.base_version_id, "portfolio"
        ):
            raise HTTPException(status_code=404, detail="Base portfolio version not found")
        try:
            for raw_spec in request.instruments:
                supplied = InstrumentSpec(**raw_spec)
                verified = instrument_repository.get(supplied.instrument_id)
                if verified is None or verified != supplied:
                    raise ValueError(
                        f"{supplied.instrument_id} must come from verified instrument search"
                    )
            positions, errors = validate_positions(
                request.positions,
                instrument_repository,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if errors:
            raise HTTPException(status_code=422, detail=errors)
        portfolio_id = f"PF-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        payload = {
            "schema_version": 1,
            "base_version_id": request.base_version_id,
            "positions": positions,
            "position_count": len(positions),
            "errors": [],
        }
        service.store.create_object(
            portfolio_id,
            "portfolio",
            payload,
            created_by=principal.subject,
            status="ready",
        )
        return {"id": portfolio_id, "status": "ready", **payload}

    @app.get("/api/portfolios")
    def portfolios(_: Principal = Depends(current_principal)) -> list[dict]:
        return service.store.list_objects("portfolio")

    @app.post("/api/surfaces/{job_id}/publish", status_code=201)
    def publish_surface(
        job_id: str,
        principal: Principal = Depends(current_principal),
    ) -> dict:
        job = service.store.get(job_id)
        if not job or not job.get("result"):
            raise HTTPException(status_code=404, detail="Completed calibration not found")
        result = job["result"]
        if not result["summary"]["converged"]:
            raise HTTPException(status_code=409, detail="Surface calibration did not converge")
        if result["validation"]["status"] != "pass":
            raise HTTPException(status_code=409, detail="Surface failed no-arbitrage checks")
        existing = service.store.find_object(
            "surface",
            lambda row: row["payload"].get("calibration_job_id") == job_id,
        )
        if existing:
            return {"id": existing["id"], "status": existing["status"], **existing["payload"]}
        market_snapshot_id = result["metadata"].get("market_snapshot_id")
        if not market_snapshot_id:
            market_snapshot_id = (
                f"MKT-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
            )
            service.store.create_object(
                market_snapshot_id,
                "market_snapshot",
                {
                    "schema_version": 1,
                    "source": result["metadata"]["source"],
                    "row_count": len(result["quotes"]),
                    "columns": list(result["quotes"][0]),
                    "rows": result["quotes"],
                },
                created_by=principal.subject,
            )
        surface_id = f"SURF-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        payload = {
            "calibration_job_id": job_id,
            "underlying": job["underlying"],
            "valuation_date": job["valuation_date"],
            "model": "SABR-Hagan",
            "calibrations": result["calibrations"],
            "surface": result["surface"],
            "validation": result["validation"],
            "market_snapshot_id": market_snapshot_id,
        }
        service.store.create_object(
            surface_id, "surface", payload, created_by=principal.subject, status="published"
        )
        return {"id": surface_id, "status": "published", **payload}

    @app.get("/api/surfaces")
    def surfaces(_: Principal = Depends(current_principal)) -> list[dict]:
        return service.store.list_objects("surface")

    def surface_covers(surface: dict, specs: list[InstrumentSpec]) -> bool:
        try:
            for spec in specs:
                if spec.asset_class == "option":
                    surface_volatility(
                        surface,
                        str(spec.expiry),
                        float(spec.strike),
                    )
            return True
        except (TypeError, ValueError):
            return False

    def create_surface_for_requirements(
        symbol: str,
        specs: list[InstrumentSpec],
        valuation_date: date,
        provider_name: str,
        created_by: str,
    ) -> tuple[dict, dict, str]:
        required_expiries = [
            date.fromisoformat(str(spec.expiry))
            for spec in specs
            if spec.asset_class == "option" and spec.expiry
        ]
        required_expiry = max(required_expiries) if required_expiries else None
        if provider_name == "snapshot":
            provider_instance = SnapshotProvider()
        elif provider_name == "yahoo":
            provider_instance = YahooProvider(
                max_expiries=8,
                required_expiry=required_expiry,
                max_contracts=8_000,
            )
        elif provider_name == "alpaca":
            provider_instance = AlpacaProvider(
                api_key=settings.alpaca_api_key,
                api_secret=settings.alpaca_api_secret,
                max_expiries=24,
                max_contracts=8_000,
            )
        elif provider_name == "imported":
            snapshot = next(
                (
                    row
                    for row in service.store.list_objects("market_snapshot", limit=100)
                    if any(
                        str(quote.get("underlying", "")).upper() == symbol
                        and str(quote.get("valuation_date")) == valuation_date.isoformat()
                        for quote in row["payload"].get("rows", [])
                    )
                ),
                None,
            )
            if not snapshot:
                raise ValueError(
                    f"{symbol}: no imported market snapshot exists for "
                    f"{valuation_date.isoformat()}"
                )
            provider_instance = ImportedSnapshotProvider(service.store, snapshot["id"])
        else:
            raise ValueError(f"{symbol}: unsupported risk provider {provider_name}")

        chain = provider_instance.option_chain(symbol, valuation_date)
        normalized, parity_forwards = apply_put_call_parity_forwards(
            chain.quotes,
            allow_parity=chain.quotes[0].market == "CN",
        )
        cleaned, rejection_reasons = clean_quotes(normalized)
        if not cleaned:
            raise ValueError(f"{symbol}: all quotes failed data-quality checks")
        result = calibrate_surface(cleaned)
        if not result["summary"]["converged"]:
            raise ValueError(f"{symbol}: SABR calibration did not converge")
        if result["validation"]["status"] != "pass":
            raise ValueError(f"{symbol}: calibrated surface failed no-arbitrage checks")
        result["quotes"] = [quote.to_dict() for quote in cleaned]
        result["data_quality"] = {
            "raw_count": len(normalized),
            "clean_count": len(cleaned),
            "rejections": rejection_reasons,
        }
        result["metadata"] = {
            "underlying": symbol,
            "source": provider_name,
            "valuation_date": valuation_date.isoformat(),
            "beta": 0.5,
            "forward_source": (
                "put-call parity" if parity_forwards else "spot-rate-dividend fallback"
            ),
            "provider_diagnostics": chain.diagnostics.to_dict(),
        }
        market_snapshot_id = (
            f"MKT-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        )
        service.store.create_object(
            market_snapshot_id,
            "market_snapshot",
            {
                "schema_version": 1,
                "source": provider_name,
                "row_count": len(result["quotes"]),
                "columns": list(result["quotes"][0]),
                "rows": result["quotes"],
            },
            created_by=created_by,
        )
        surface_id = f"SURF-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        surface_payload = {
            "calibration_job_id": None,
            "underlying": symbol,
            "valuation_date": valuation_date.isoformat(),
            "model": "SABR-Hagan",
            "calibrations": result["calibrations"],
            "surface": result["surface"],
            "validation": result["validation"],
            "market_snapshot_id": market_snapshot_id,
            "provider": provider_name,
        }
        service.store.create_object(
            surface_id,
            "surface",
            surface_payload,
            created_by=created_by,
            status="published",
        )
        return (
            service.store.get_object(surface_id, "surface"),
            service.store.get_object(market_snapshot_id, "market_snapshot"),
            "generated",
        )

    def prepare_risk_inputs(
        request: RiskRunRequest,
        portfolio: dict,
        created_by: str,
    ) -> tuple[dict[str, dict], dict[str, dict], dict[str, dict], dict[str, InstrumentSpec]]:
        instrument_map: dict[str, InstrumentSpec] = {}
        specs_by_underlying: dict[str, list[InstrumentSpec]] = {}
        for position in portfolio["payload"]["positions"]:
            spec = instrument_repository.get(position["instrument_id"])
            if not spec:
                raise ValueError(f"unknown instrument {position['instrument_id']}")
            instrument_map[spec.instrument_id] = spec
            specs_by_underlying.setdefault(spec.underlying, []).append(spec)

        surfaces: dict[str, dict] = {}
        snapshots: dict[str, dict] = {}
        references: dict[str, dict] = {}
        if request.surface_policy == "explicit":
            surface = service.store.get_object(str(request.surface_version_id), "surface")
            snapshot = service.store.get_object(
                str(request.market_snapshot_id),
                "market_snapshot",
            )
            if not surface or not snapshot:
                raise ValueError("explicit surface or market snapshot was not found")
            symbol = str(surface["payload"]["underlying"])
            if set(specs_by_underlying) != {symbol}:
                raise ValueError(
                    "explicit single-surface risk only supports one underlying"
                )
            if not surface_covers(surface, specs_by_underlying[symbol]):
                raise ValueError(f"{symbol}: explicit surface does not cover all positions")
            surfaces[symbol] = surface
            snapshots[symbol] = snapshot
            references[symbol] = {
                "surface_version_id": surface["id"],
                "market_snapshot_id": snapshot["id"],
                "action": "explicit",
            }
            return surfaces, snapshots, references, instrument_map

        published = service.store.list_objects("surface", limit=100)
        for symbol, specs in specs_by_underlying.items():
            option_specs = [spec for spec in specs if spec.asset_class == "option"]
            candidate = next(
                (
                    row
                    for row in published
                    if row["status"] == "published"
                    and row["payload"].get("underlying") == symbol
                    and row["payload"].get("valuation_date")
                    == request.valuation_date.isoformat()
                    and surface_covers(row, option_specs)
                ),
                None,
            )
            action = "reused"
            if candidate:
                snapshot = service.store.get_object(
                    candidate["payload"]["market_snapshot_id"],
                    "market_snapshot",
                )
            else:
                provider_name = request.provider_by_underlying.get(symbol) or (
                    "snapshot" if symbol in BUILT_IN_UNDERLYINGS else "yahoo"
                )
                if not option_specs:
                    option_specs = specs
                candidate, snapshot, action = create_surface_for_requirements(
                    symbol,
                    option_specs,
                    request.valuation_date,
                    provider_name,
                    created_by,
                )
            if not candidate or not snapshot:
                raise ValueError(f"{symbol}: required market snapshot is unavailable")
            surfaces[symbol] = candidate
            snapshots[symbol] = snapshot
            calibrations = candidate["payload"]["calibrations"]
            references[symbol] = {
                "surface_version_id": candidate["id"],
                "market_snapshot_id": snapshot["id"],
                "coverage_start": calibrations[0]["expiry"],
                "coverage_end": calibrations[-1]["expiry"],
                "action": action,
            }
        return surfaces, snapshots, references, instrument_map

    def execute_risk_run(
        risk_id: str,
        request: RiskRunRequest,
        portfolio: dict,
        created_by: str,
    ) -> None:
        payload = {
            "portfolio_version_id": request.portfolio_version_id,
            "market_snapshot_id": request.market_snapshot_id,
            "surface_version_id": request.surface_version_id,
            "surface_policy": request.surface_policy,
            "valuation_date": request.valuation_date.isoformat(),
            "spot_shocks": request.spot_shocks,
            "vol_shocks": request.vol_shocks,
            "method": "greek_approximation",
            "preparation": {},
        }
        try:
            service.store.update_object(
                risk_id,
                status="running",
                payload={**payload, "preparation": {"stage": "preparing_surfaces"}},
            )
            surfaces, snapshots, references, instrument_map = prepare_risk_inputs(
                request,
                portfolio,
                created_by,
            )
            market: dict[str, dict] = {}
            for snapshot in snapshots.values():
                for row in snapshot["payload"].get("rows", []):
                    symbol = str(row["underlying"]).upper()
                    market[symbol] = {
                        "spot": float(row["spot"]),
                        "rate": float(row["rate"]),
                        "dividend": float(row["dividend_yield"]),
                        "volatility": float(row.get("implied_volatility") or 0.20),
                        "forward": float(row.get("forward") or row["spot"]),
                    }
            result = run_portfolio_risk(
                portfolio["payload"]["positions"],
                market,
                request.valuation_date,
                request.spot_shocks,
                request.vol_shocks,
                surfaces=surfaces,
                instruments=instrument_map,
            )
            service.store.update_object(
                risk_id,
                status="completed",
                payload={
                    **payload,
                    "surface_references": references,
                    "preparation": {"stage": "completed"},
                    **result,
                },
            )
        except Exception as exc:
            service.store.update_object(
                risk_id,
                status="failed",
                payload={
                    **payload,
                    "preparation": {"stage": "failed", "error": str(exc)},
                    "error": str(exc),
                },
            )

    @app.post("/api/risk-runs", status_code=202)
    def create_risk_run(
        request: RiskRunRequest,
        principal: Principal = Depends(current_principal),
    ) -> dict:
        portfolio = service.store.get_object(request.portfolio_version_id, "portfolio")
        if not portfolio:
            raise HTTPException(status_code=404, detail="Portfolio version not found")
        if portfolio["status"] != "ready":
            raise HTTPException(status_code=409, detail="Portfolio has no valid positions")
        if len(request.spot_shocks) * len(request.vol_shocks) > settings.max_scenario_cells:
            raise HTTPException(status_code=422, detail="scenario grid exceeds configured limit")
        risk_id = f"RISK-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8].upper()}"
        payload = {
            "portfolio_version_id": request.portfolio_version_id,
            "market_snapshot_id": request.market_snapshot_id,
            "surface_version_id": request.surface_version_id,
            "surface_policy": request.surface_policy,
            "valuation_date": request.valuation_date.isoformat(),
            "spot_shocks": request.spot_shocks,
            "vol_shocks": request.vol_shocks,
            "method": "greek_approximation",
            "preparation": {"stage": "queued"},
        }
        service.store.create_object(
            risk_id, "risk_run", payload, created_by=principal.subject, status="queued"
        )
        risk_executor.submit(
            execute_risk_run,
            risk_id,
            request,
            portfolio,
            principal.subject,
        )
        return {"id": risk_id, "status": "queued", **payload}

    @app.get("/api/risk-runs")
    def risk_runs(_: Principal = Depends(current_principal)) -> list[dict]:
        return service.store.list_objects("risk_run")

    @app.get("/api/risk-runs/{risk_id}")
    def get_risk_run(
        risk_id: str,
        _: Principal = Depends(current_principal),
    ) -> dict:
        risk_run = service.store.get_object(risk_id, "risk_run")
        if not risk_run:
            raise HTTPException(status_code=404, detail="Risk run not found")
        return {"id": risk_run["id"], "status": risk_run["status"], **risk_run["payload"]}

    @app.get("/api/risk-runs/{risk_id}/export.csv")
    def export_risk_csv(
        risk_id: str,
        _: Principal = Depends(current_principal),
    ) -> Response:
        risk_run = service.store.get_object(risk_id, "risk_run")
        if not risk_run:
            raise HTTPException(status_code=404, detail="Risk run not found")
        if risk_run["status"] != "completed":
            raise HTTPException(status_code=409, detail="Risk run is not completed")
        output = io.StringIO()
        columns = [
            "portfolio", "book", "instrument_id", "quantity", "currency", "model",
            "price", "market_value", "pnl", "delta", "gamma", "vega", "theta",
        ]
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(
            {
                key: spreadsheet_safe(value)
                for key, value in row.items()
            }
            for row in risk_run["payload"]["positions"]
        )
        return Response(
            output.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{risk_id}.csv"'},
        )

    @app.get("/api/risk-runs/{risk_id}/export.xlsx")
    def export_risk_xlsx(
        risk_id: str,
        _: Principal = Depends(current_principal),
    ) -> Response:
        from openpyxl import Workbook

        risk_run = service.store.get_object(risk_id, "risk_run")
        if not risk_run:
            raise HTTPException(status_code=404, detail="Risk run not found")
        if risk_run["status"] != "completed":
            raise HTTPException(status_code=409, detail="Risk run is not completed")
        workbook = Workbook()
        positions_sheet = workbook.active
        positions_sheet.title = "Position Risk"
        columns = [
            "portfolio", "book", "instrument_id", "quantity", "currency", "model",
            "price", "market_value", "pnl", "delta", "gamma", "vega", "theta",
        ]
        positions_sheet.append(columns)
        for row in risk_run["payload"]["positions"]:
            positions_sheet.append(
                [spreadsheet_safe(row.get(column)) for column in columns]
            )
        scenario_sheet = workbook.create_sheet("Scenarios")
        scenario_sheet.append(["spot_shock", "vol_shock", "currency", "pnl"])
        for row in risk_run["payload"]["scenarios"]:
            for currency, pnl in row["pnl_by_currency"].items():
                scenario_sheet.append(
                    [row["spot_shock"], row["vol_shock"], currency, pnl]
                )
        output = io.BytesIO()
        workbook.save(output)
        return Response(
            output.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{risk_id}.xlsx"'},
        )

    @app.get("/api/quotes/{underlying}")
    def quotes(
        underlying: str,
        valuation_date: date = Query(default_factory=date.today),
        provider: str = Query(
            default="snapshot",
            pattern=r"^(snapshot|yahoo|alpaca)$",
        ),
        _: Principal = Depends(current_principal),
    ) -> dict:
        try:
            provider_instance = {
                "snapshot": SnapshotProvider(),
                "yahoo": YahooProvider(),
                "alpaca": AlpacaProvider(
                    api_key=settings.alpaca_api_key,
                    api_secret=settings.alpaca_api_secret,
                ),
            }[provider]
            chain = provider_instance.option_chain(underlying, valuation_date)
        except MarketDataProviderError as exc:
            status = 429 if exc.kind == "rate_limit" else 503
            raise HTTPException(status_code=status, detail=str(exc)) from exc
        except (RuntimeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "underlying": underlying,
            "quotes": [row.to_dict() for row in chain.quotes],
            "diagnostics": chain.diagnostics.to_dict(),
        }

    @app.post("/api/calibrations", status_code=202)
    def start_calibration(
        request: CalibrationRequest,
        principal: Principal = Depends(current_principal),
    ) -> dict:
        if principal.role not in {"analyst", "admin"}:
            raise HTTPException(status_code=403, detail="Analyst role required")
        descriptor = inferred_descriptor(str(request.symbol), request.market)
        if descriptor.market != request.market and request.provider == "snapshot":
            raise HTTPException(status_code=422, detail="Underlying and market do not match")
        if request.provider == "snapshot" and request.symbol not in BUILT_IN_UNDERLYINGS:
            raise HTTPException(status_code=422, detail="Snapshot provider only supports SPY and 510300")
        return service.submit(
            underlying=str(request.symbol),
            market=request.market,
            source=str(request.provider),
            valuation_date=request.valuation_date,
            beta=request.beta,
            market_snapshot_id=request.market_snapshot_id,
        )

    @app.get("/api/calibrations")
    def list_calibrations(
        limit: int = Query(default=20, ge=1, le=100),
        _: Principal = Depends(current_principal),
    ) -> list[dict]:
        return service.store.list(limit)

    @app.get("/api/calibrations/{job_id}")
    def get_calibration(
        job_id: str,
        _: Principal = Depends(current_principal),
    ) -> dict:
        job = service.store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Calibration job not found")
        return job

    @app.get("/api/calibrations/{job_id}/report", response_class=HTMLResponse)
    def calibration_report(
        job_id: str,
        _: Principal = Depends(current_principal),
    ) -> HTMLResponse:
        job = service.store.get(job_id)
        if job is None or job["status"] != "completed" or not job["result"]:
            raise HTTPException(status_code=404, detail="Completed calibration not found")
        result = job["result"]
        parameter_rows = "".join(
            (
                "<tr>"
                f"<td>{escape(row['expiry'])}</td>"
                f"<td>{row['forward']:.4f}</td>"
                f"<td>{row['alpha']:.6f}</td>"
                f"<td>{row['rho']:.6f}</td>"
                f"<td>{row['nu']:.6f}</td>"
                f"<td>{row['rmse']:.6f}</td>"
                "</tr>"
            )
            for row in result["calibrations"]
        )
        html = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Curve Lab Report</title>
<style>
body{{font:14px/1.5 system-ui;margin:40px;color:#17232b}}h1{{margin-bottom:4px}}
.meta{{color:#60717b}}.summary{{display:flex;gap:32px;margin:28px 0}}
.summary b{{display:block;font-size:24px}}table{{border-collapse:collapse;width:100%}}
th,td{{padding:9px;border-bottom:1px solid #d7e0e4;text-align:right}}
th:first-child,td:first-child{{text-align:left}}footer{{margin-top:32px;color:#60717b}}
</style></head><body>
<h1>SABR Volatility Surface Report</h1>
<div class="meta">{escape(job['underlying'])} · {escape(job['valuation_date'])}
 · source: {escape(job['source'])}</div>
<div class="summary">
<div><b>{result['summary']['expiries']}</b>expiries</div>
<div><b>{result['summary']['observations']}</b>observations</div>
<div><b>{result['summary']['rmse'] * 100:.3f}%</b>surface RMSE</div>
<div><b>{result['summary']['max_abs_error'] * 100:.3f}%</b>max error</div>
</div>
<h2>Calibrated parameters</h2>
<table><thead><tr><th>Expiry</th><th>Forward</th><th>Alpha</th><th>Rho</th>
<th>Nu</th><th>RMSE</th></tr></thead><tbody>{parameter_rows}</tbody></table>
<footer>Generated by Curve Lab · fixed beta {result['metadata']['beta']:.2f}</footer>
</body></html>"""
        return HTMLResponse(
            html,
            headers={
                "Content-Disposition": f'attachment; filename="{escape(job_id)}-report.html"'
            },
        )

    return app


app = create_app()
