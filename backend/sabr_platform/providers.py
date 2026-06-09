from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from math import exp, isfinite
import json
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic, sleep
from tempfile import gettempdir
from typing import Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from .domain import OptionQuote
from .pricing import black76_price
from .sabr import hagan_lognormal_vol
from .store import JobStore


@dataclass(frozen=True)
class ProviderDiagnostics:
    provider: str
    feed: str
    fetched_at: str
    raw_count: int
    accepted_count: int
    rejection_counts: dict[str, int]
    delayed: bool
    disclaimer: str
    cache_hit: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class OptionChainResult:
    quotes: list[OptionQuote]
    diagnostics: ProviderDiagnostics

    def __iter__(self) -> Iterator[OptionQuote]:
        return iter(self.quotes)

    def __len__(self) -> int:
        return len(self.quotes)

    def __getitem__(self, index):
        return self.quotes[index]


class MarketDataProviderError(RuntimeError):
    def __init__(self, message: str, kind: str = "unavailable"):
        super().__init__(message)
        self.kind = kind


def search_yahoo_underlyings(query: str, *, max_results: int = 12) -> list[dict]:
    try:
        import yfinance as yf
    except ImportError as exc:
        raise MarketDataProviderError(
            "Yahoo support is missing. Reinstall the project dependencies.",
            "configuration",
        ) from exc
    try:
        search = yf.Search(query.strip(), max_results=max_results)
        raw_quotes = getattr(search, "quotes", []) or []
    except Exception as exc:
        raise MarketDataProviderError(
            "Yahoo symbol search is temporarily unavailable.",
            "network",
        ) from exc

    results: list[dict] = []
    seen: set[str] = set()
    for row in raw_quotes:
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol or symbol in seen:
            continue
        quote_type = str(row.get("quoteType") or "unknown").lower()
        results.append(
            {
                "symbol": symbol,
                "name": str(
                    row.get("longname")
                    or row.get("shortname")
                    or row.get("name")
                    or symbol
                ),
                "market": "US",
                "currency": str(row.get("currency") or "USD"),
                "asset_type": {
                    "equity": "equity",
                    "etf": "etf",
                    "index": "index",
                    "future": "future",
                }.get(quote_type, quote_type),
                "provider": "yahoo",
                "exchange": str(
                    row.get("exchange")
                    or row.get("exchDisp")
                    or row.get("exchangeDisp")
                    or ""
                ),
                "capabilities": ["search", "resolve"],
            }
        )
        seen.add(symbol)
    return results


def finite_float(value, *, positive: bool = False) -> float | None:
    try:
        normalized = float(value)
    except (TypeError, ValueError):
        return None
    if not isfinite(normalized) or positive and normalized <= 0:
        return None
    return normalized


def non_negative_int(value) -> int | None:
    normalized = finite_float(value)
    if normalized is None or normalized < 0:
        return None
    return int(normalized)


def _diagnostics(
    provider: str,
    feed: str,
    raw_count: int,
    quotes: list[OptionQuote],
    rejections: dict[str, int],
    *,
    delayed: bool,
    disclaimer: str,
    cache_hit: bool = False,
) -> ProviderDiagnostics:
    return ProviderDiagnostics(
        provider=provider,
        feed=feed,
        fetched_at=datetime.now(timezone.utc).isoformat(),
        raw_count=raw_count,
        accepted_count=len(quotes),
        rejection_counts=dict(rejections),
        delayed=delayed,
        disclaimer=disclaimer,
        cache_hit=cache_hit,
    )


class MarketDataProvider(ABC):
    @abstractmethod
    def option_chain(self, underlying: str, valuation_date: date) -> OptionChainResult:
        raise NotImplementedError


class SnapshotProvider(MarketDataProvider):
    """Deterministic, reproducible option-chain snapshots for offline use."""

    CONFIG = {
        "SPY": {
            "market": "US",
            "spot": 590.23,
            "rate": 0.043,
            "dividend": 0.012,
            "expiries": [21, 49, 98, 182, 364],
            "params": [
                (4.55, -0.28, 0.72),
                (4.45, -0.25, 0.66),
                (4.35, -0.22, 0.60),
                (4.25, -0.18, 0.54),
                (4.15, -0.15, 0.48),
            ],
        },
        "510300": {
            "market": "CN",
            "spot": 4.02,
            "rate": 0.019,
            "dividend": 0.025,
            "expiries": [24, 52, 87, 178, 360],
            "params": [
                (0.46, -0.34, 0.82),
                (0.45, -0.31, 0.75),
                (0.44, -0.28, 0.68),
                (0.43, -0.24, 0.60),
                (0.42, -0.20, 0.53),
            ],
        },
    }

    def option_chain(self, underlying: str, valuation_date: date) -> OptionChainResult:
        symbol = underlying.upper().replace(" ETF", "")
        if symbol not in self.CONFIG:
            raise ValueError(f"unsupported snapshot underlying: {underlying}")
        config = self.CONFIG[symbol]
        rng = np.random.default_rng(20250608 if symbol == "SPY" else 510300)
        quotes: list[OptionQuote] = []
        beta = 0.5

        for days, (alpha, rho, nu) in zip(config["expiries"], config["params"]):
            expiry = valuation_date + timedelta(days=days)
            maturity = days / 365.0
            forward = config["spot"] * exp(
                (config["rate"] - config["dividend"]) * maturity
            )
            strike_step = 0.025 if symbol == "510300" else 2.5
            raw_strikes = np.linspace(forward * 0.68, forward * 1.32, 27)
            strikes = np.unique(np.round(raw_strikes / strike_step) * strike_step)
            vols = hagan_lognormal_vol(
                forward, strikes, maturity, alpha, beta, rho, nu
            )
            vols = np.maximum(vols + rng.normal(0.0, 0.0015, len(vols)), 0.04)

            for strike, vol in zip(strikes, vols):
                option_type = "put" if strike < forward else "call"
                fair = black76_price(
                    forward,
                    float(strike),
                    maturity,
                    config["rate"],
                    float(vol),
                    option_type,
                )
                tick = 0.001 if symbol == "510300" else 0.01
                spread = max(tick * 2, fair * (0.018 + 0.04 * abs(strike / forward - 1)))
                mid = max(fair, tick * 2)
                bid = max(tick, round((mid - spread / 2) / tick) * tick)
                ask = max(bid + tick, round((mid + spread / 2) / tick) * tick)
                liquidity = exp(-8.0 * abs(strike / forward - 1.0))
                volume = int(80 + 6000 * liquidity * rng.uniform(0.65, 1.25))
                open_interest = int(500 + 30000 * liquidity * rng.uniform(0.7, 1.3))
                quotes.append(
                    OptionQuote(
                        market=config["market"],
                        underlying=symbol,
                        valuation_date=valuation_date,
                        expiry=expiry,
                        option_type=option_type,
                        strike=float(strike),
                        bid=float(bid),
                        ask=float(ask),
                        volume=volume,
                        open_interest=open_interest,
                        spot=config["spot"],
                        rate=config["rate"],
                        dividend_yield=config["dividend"],
                        implied_volatility=float(vol),
                    )
                )
        return OptionChainResult(
            quotes,
            _diagnostics(
                "snapshot",
                "offline",
                len(quotes),
                quotes,
                {},
                delayed=False,
                disclaimer="Deterministic offline research snapshot.",
            ),
        )


class _CachedCurrentProvider(MarketDataProvider):
    _cache: dict[tuple[str, str, str, str], tuple[float, OptionChainResult]] = {}
    _cache_lock = Lock()

    def __init__(self, *, cache_ttl_seconds: float = 60):
        self.cache_ttl_seconds = cache_ttl_seconds

    def option_chain(self, underlying: str, valuation_date: date) -> OptionChainResult:
        if valuation_date != date.today():
            raise MarketDataProviderError(
                f"{self.provider_name} option chains are current-only; use a saved snapshot for history",
                "unsupported_date",
            )
        symbol = underlying.strip().upper()
        key = (
            self.provider_name,
            symbol,
            valuation_date.isoformat(),
            self.cache_variant,
        )
        if self.cache_ttl_seconds > 0:
            with self._cache_lock:
                cached = self._cache.get(key)
                if cached and monotonic() - cached[0] < self.cache_ttl_seconds:
                    result = cached[1]
                    return OptionChainResult(
                        result.quotes,
                        ProviderDiagnostics(
                            **{**result.diagnostics.to_dict(), "cache_hit": True}
                        ),
                    )
        result = self._fetch(symbol, valuation_date)
        if self.cache_ttl_seconds > 0:
            with self._cache_lock:
                self._cache[key] = (monotonic(), result)
        return result

    @property
    @abstractmethod
    def provider_name(self) -> str:
        raise NotImplementedError

    @property
    def cache_variant(self) -> str:
        return "default"

    @abstractmethod
    def _fetch(self, underlying: str, valuation_date: date) -> OptionChainResult:
        raise NotImplementedError


class YahooProvider(_CachedCurrentProvider):
    provider_name = "yahoo"

    def __init__(
        self,
        *,
        max_expiries: int = 5,
        required_expiry: date | None = None,
        max_contracts: int = 2_000,
        cache_ttl_seconds: float = 60,
    ):
        super().__init__(cache_ttl_seconds=cache_ttl_seconds)
        self.max_expiries = max_expiries
        self.required_expiry = required_expiry
        self.max_contracts = max_contracts

    @property
    def cache_variant(self) -> str:
        return (
            f"expiries={self.max_expiries};"
            f"required={self.required_expiry.isoformat() if self.required_expiry else ''};"
            f"contracts={self.max_contracts}"
        )

    def _fetch(self, underlying: str, valuation_date: date) -> OptionChainResult:
        try:
            import yfinance as yf
        except ImportError as exc:
            raise MarketDataProviderError(
                "Yahoo support is missing. Reinstall the project dependencies.",
                "configuration",
            ) from exc
        default_cache_directory = Path(gettempdir()) / "curve-lab-yfinance"
        cache_directory = Path(
            os.getenv("CURVE_LAB_YFINANCE_CACHE") or default_cache_directory
        )
        cache_directory.mkdir(parents=True, exist_ok=True)
        set_cache_location = getattr(yf, "set_tz_cache_location", None)
        if set_cache_location:
            set_cache_location(str(cache_directory))
        rate = float(os.getenv("CURVE_LAB_US_RATE", "0.043"))
        dividend = float(os.getenv("CURVE_LAB_US_DIVIDEND_YIELD", "0.012"))
        quotes: list[OptionQuote] = []
        rejections: defaultdict[str, int] = defaultdict(int)
        raw_count = 0
        try:
            ticker = yf.Ticker(underlying)
            available_expiries = sorted(
                value
                for value in ticker.options
                if date.fromisoformat(value) > valuation_date
            )
            if not available_expiries:
                raise MarketDataProviderError(
                    f"Yahoo returned no current option expiries for {underlying}",
                    "no_options",
                )
            expiry_count = self.max_expiries
            if self.required_expiry:
                covering_index = next(
                    (
                        index
                        for index, value in enumerate(available_expiries)
                        if date.fromisoformat(value) >= self.required_expiry
                    ),
                    None,
                )
                if covering_index is None:
                    raise MarketDataProviderError(
                        f"Yahoo has no option expiry covering {self.required_expiry.isoformat()} "
                        f"for {underlying}",
                        "coverage",
                    )
                expiry_count = max(expiry_count, covering_index + 1)
            expiry_texts = available_expiries[:expiry_count]
            chains = [(expiry_text, ticker.option_chain(expiry_text)) for expiry_text in expiry_texts]
            spot = None
            for _, chain in chains:
                metadata = getattr(chain, "underlying", None)
                if not isinstance(metadata, dict):
                    continue
                for key in (
                    "regularMarketPrice",
                    "postMarketPrice",
                    "preMarketPrice",
                    "regularMarketPreviousClose",
                ):
                    spot = finite_float(metadata.get(key), positive=True)
                    if spot is not None:
                        break
                if spot is not None:
                    break
            if spot is None:
                try:
                    spot = finite_float(ticker.fast_info["last_price"], positive=True)
                except Exception:
                    spot = None
            if spot is None:
                try:
                    history = ticker.history(period="5d", auto_adjust=False)
                    closes = history["Close"].dropna()
                    spot = finite_float(closes.iloc[-1], positive=True) if len(closes) else None
                except Exception:
                    spot = None
            if spot is None:
                raise MarketDataProviderError(
                    f"Yahoo could not load a finite positive spot price for {underlying}",
                    "data_quality",
                )
            for expiry_text, chain in chains:
                expiry = date.fromisoformat(expiry_text)
                for option_type, frame in (("call", chain.calls), ("put", chain.puts)):
                    if frame is None:
                        continue
                    for row in frame.itertuples():
                        raw_count += 1
                        if len(quotes) >= self.max_contracts:
                            rejections["contract_limit"] += 1
                            continue
                        strike = finite_float(getattr(row, "strike", None), positive=True)
                        bid = finite_float(getattr(row, "bid", None), positive=True)
                        ask = finite_float(getattr(row, "ask", None), positive=True)
                        if strike is None:
                            rejections["invalid_strike"] += 1
                            continue
                        if bid is None or ask is None or ask <= bid:
                            rejections["invalid_market"] += 1
                            continue
                        quotes.append(
                            OptionQuote(
                                market="US",
                                underlying=underlying,
                                valuation_date=valuation_date,
                                expiry=expiry,
                                option_type=option_type,
                                strike=strike,
                                bid=bid,
                                ask=ask,
                                volume=non_negative_int(getattr(row, "volume", None)),
                                open_interest=non_negative_int(
                                    getattr(row, "openInterest", None)
                                ),
                                spot=spot,
                                rate=rate,
                                dividend_yield=dividend,
                                implied_volatility=finite_float(
                                    getattr(row, "impliedVolatility", None),
                                    positive=True,
                                ),
                            )
                        )
        except MarketDataProviderError:
            raise
        except Exception as exc:
            raise MarketDataProviderError(
                f"Yahoo option-chain request failed for {underlying}.", "network"
            ) from exc
        if not quotes:
            detail = ", ".join(f"{key}={value}" for key, value in sorted(rejections.items()))
            raise MarketDataProviderError(
                f"Yahoo returned no usable option quotes for {underlying}"
                + (f" ({detail})" if detail else ""),
                "no_usable_quotes",
            )
        return OptionChainResult(
            quotes,
            _diagnostics(
                "yahoo",
                "public",
                raw_count,
                quotes,
                rejections,
                delayed=True,
                disclaimer="Yahoo public data is for personal research and has no service guarantee.",
            ),
        )


_OCC_SYMBOL = re.compile(
    r"^(?P<root>[A-Z0-9.]{1,6})(?P<expiry>\d{6})(?P<type>[CP])(?P<strike>\d{8})$"
)


class AlpacaProvider(_CachedCurrentProvider):
    provider_name = "alpaca"
    base_url = "https://data.alpaca.markets"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        opener: Callable | None = None,
        spot_loader: Callable[[str], float] | None = None,
        max_expiries: int = 5,
        max_contracts: int = 2_000,
        request_timeout_seconds: float = 10,
        retry_delay_seconds: float = 0.25,
        cache_ttl_seconds: float = 60,
    ):
        super().__init__(cache_ttl_seconds=cache_ttl_seconds)
        self.api_key = api_key if api_key is not None else os.getenv(
            "CURVE_LAB_ALPACA_API_KEY", ""
        )
        self.api_secret = api_secret if api_secret is not None else os.getenv(
            "CURVE_LAB_ALPACA_API_SECRET", ""
        )
        self.opener = opener or urlopen
        self.spot_loader = spot_loader
        self.max_expiries = max_expiries
        self.max_contracts = max_contracts
        self.request_timeout_seconds = request_timeout_seconds
        self.retry_delay_seconds = retry_delay_seconds

    def _request_json(self, path: str, params: dict[str, str]) -> dict:
        query = urlencode(params)
        request = Request(
            f"{self.base_url}{path}?{query}",
            headers={
                "APCA-API-KEY-ID": self.api_key,
                "APCA-API-SECRET-KEY": self.api_secret,
                "Accept": "application/json",
            },
        )
        for attempt in range(2):
            try:
                with self.opener(request, timeout=self.request_timeout_seconds) as response:
                    return json.loads(response.read())
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= exc.code < 600
                if retryable and attempt == 0:
                    sleep(self.retry_delay_seconds)
                    continue
                kind = "rate_limit" if exc.code == 429 else "http"
                raise MarketDataProviderError(
                    f"Alpaca returned HTTP {exc.code}: {exc.reason}", kind
                ) from exc
            except (URLError, TimeoutError, OSError) as exc:
                if attempt == 0:
                    sleep(self.retry_delay_seconds)
                    continue
                raise MarketDataProviderError(
                    f"Alpaca network request failed: {exc}", "network"
                ) from exc
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise MarketDataProviderError(
                    f"Alpaca returned malformed JSON: {exc}", "data_quality"
                ) from exc
        raise MarketDataProviderError("Alpaca request failed", "unavailable")

    def _spot(self, underlying: str) -> float | None:
        if self.spot_loader:
            return finite_float(self.spot_loader(underlying), positive=True)
        payload = self._request_json(
            f"/v2/stocks/{underlying}/snapshot",
            {"feed": "iex"},
        )
        for path in (
            ("latestTrade", "p"),
            ("minuteBar", "c"),
            ("dailyBar", "c"),
            ("prevDailyBar", "c"),
        ):
            value = payload
            for key in path:
                value = value.get(key, {}) if isinstance(value, dict) else None
            normalized = finite_float(value, positive=True)
            if normalized is not None:
                return normalized
        return None

    def _fetch(self, underlying: str, valuation_date: date) -> OptionChainResult:
        if not self.api_key or not self.api_secret:
            raise MarketDataProviderError(
                "Alpaca is not configured. Set CURVE_LAB_ALPACA_API_KEY and "
                "CURVE_LAB_ALPACA_API_SECRET on the API server.",
                "credentials",
            )
        spot = self._spot(underlying)
        if spot is None:
            raise MarketDataProviderError(
                f"Alpaca returned no finite positive spot for {underlying}", "data_quality"
            )
        rate = float(os.getenv("CURVE_LAB_US_RATE", "0.043"))
        dividend = float(os.getenv("CURVE_LAB_US_DIVIDEND_YIELD", "0.012"))
        parsed: list[OptionQuote] = []
        rejections: defaultdict[str, int] = defaultdict(int)
        raw_count = 0
        page_token = ""

        while len(parsed) < self.max_contracts:
            params = {"feed": "indicative", "limit": "1000"}
            if page_token:
                params["page_token"] = page_token
            payload = self._request_json(
                f"/v1beta1/options/snapshots/{underlying}",
                params,
            )
            snapshots = payload.get("snapshots", {})
            if not isinstance(snapshots, dict):
                raise MarketDataProviderError(
                    "Alpaca option-chain response has no snapshots object", "data_quality"
                )
            for contract_symbol, snapshot in snapshots.items():
                raw_count += 1
                match = _OCC_SYMBOL.fullmatch(str(contract_symbol))
                if not match:
                    rejections["invalid_contract_symbol"] += 1
                    continue
                expiry = datetime.strptime(match.group("expiry"), "%y%m%d").date()
                if expiry <= valuation_date:
                    rejections["expired"] += 1
                    continue
                quote = snapshot.get("latestQuote") or {}
                bid = finite_float(quote.get("bp"), positive=True)
                ask = finite_float(quote.get("ap"), positive=True)
                if bid is None or ask is None or ask <= bid:
                    rejections["invalid_market"] += 1
                    continue
                parsed.append(
                    OptionQuote(
                        market="US",
                        underlying=underlying,
                        valuation_date=valuation_date,
                        expiry=expiry,
                        option_type="call" if match.group("type") == "C" else "put",
                        strike=int(match.group("strike")) / 1000.0,
                        bid=bid,
                        ask=ask,
                        volume=None,
                        open_interest=None,
                        spot=spot,
                        rate=rate,
                        dividend_yield=dividend,
                        implied_volatility=finite_float(
                            snapshot.get("impliedVolatility"), positive=True
                        ),
                    )
                )
                if len(parsed) >= self.max_contracts:
                    break
            page_token = str(payload.get("next_page_token") or "")
            if not page_token:
                break

        selected_expiries = sorted({quote.expiry for quote in parsed})[: self.max_expiries]
        quotes = [quote for quote in parsed if quote.expiry in selected_expiries]
        rejections["outside_expiry_limit"] += len(parsed) - len(quotes)
        if not rejections["outside_expiry_limit"]:
            del rejections["outside_expiry_limit"]
        if not quotes:
            detail = ", ".join(f"{key}={value}" for key, value in sorted(rejections.items()))
            raise MarketDataProviderError(
                f"Alpaca returned no usable option quotes for {underlying}"
                + (f" ({detail})" if detail else ""),
                "no_usable_quotes",
            )
        return OptionChainResult(
            quotes,
            _diagnostics(
                "alpaca",
                "indicative",
                raw_count,
                quotes,
                rejections,
                delayed=True,
                disclaimer="Alpaca free indicative data is not OPRA real-time market data.",
            ),
        )


class TushareProvider(MarketDataProvider):
    def option_chain(self, underlying: str, valuation_date: date) -> OptionChainResult:
        raise RuntimeError(
            "Tushare provides end-of-day CN option data, not exchange-grade realtime "
            "quotes. Configure TUSHARE_TOKEN and the deployment-specific contract mapping."
        )


class ImportedSnapshotProvider(MarketDataProvider):
    def __init__(self, store: JobStore, snapshot_id: str):
        self.store = store
        self.snapshot_id = snapshot_id

    def option_chain(self, underlying: str, valuation_date: date) -> OptionChainResult:
        snapshot = self.store.get_object(self.snapshot_id, "market_snapshot")
        if not snapshot:
            raise ValueError("market snapshot not found")
        quotes: list[OptionQuote] = []
        for row in snapshot["payload"].get("rows", []):
            if str(row.get("underlying", "")).upper() != underlying.upper():
                continue
            if date.fromisoformat(str(row["valuation_date"])) != valuation_date:
                continue
            try:
                quotes.append(
                    OptionQuote(
                        market=str(row["market"]).upper(),
                        underlying=underlying.upper(),
                        valuation_date=valuation_date,
                        expiry=date.fromisoformat(str(row["expiry"])),
                        option_type=str(row["option_type"]).lower(),
                        strike=float(row["strike"]),
                        bid=float(row["bid"]),
                        ask=float(row["ask"]),
                        volume=non_negative_int(row.get("volume")),
                        open_interest=non_negative_int(row.get("open_interest")),
                        spot=float(row["spot"]),
                        rate=float(row["rate"]),
                        dividend_yield=float(row["dividend_yield"]),
                        implied_volatility=finite_float(
                            row.get("implied_volatility"), positive=True
                        ),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid normalized market snapshot row: {exc}") from exc
        if not quotes:
            raise ValueError(
                f"snapshot {self.snapshot_id} has no {underlying} rows for {valuation_date}"
            )
        return OptionChainResult(
            quotes,
            _diagnostics(
                "imported",
                "saved-snapshot",
                len(quotes),
                quotes,
                {},
                delayed=True,
                disclaimer="User-imported immutable market snapshot.",
            ),
        )
