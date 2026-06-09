from datetime import date
from dataclasses import replace
import json
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pandas as pd
import pytest

from sabr_platform.cleaning import clean_quotes
from sabr_platform.providers import (
    AlpacaProvider,
    MarketDataProviderError,
    YahooProvider,
)


class FakeYahooTicker:
    options = ["2026-07-17", "2026-08-21", "2026-09-18", "2026-10-16", "2026-11-20", "2026-12-18"]
    fast_info = {"last_price": 200.0}

    def option_chain(self, _expiry):
        rows = pd.DataFrame(
            [
                {
                    "strike": 200.0,
                    "bid": 4.0,
                    "ask": 4.2,
                    "volume": float("nan"),
                    "openInterest": float("nan"),
                    "impliedVolatility": float("nan"),
                },
                {
                    "strike": float("nan"),
                    "bid": 3.0,
                    "ask": 3.2,
                    "volume": 20,
                    "openInterest": 100,
                    "impliedVolatility": 0.2,
                },
            ]
        )
        return SimpleNamespace(
            calls=rows,
            puts=rows.iloc[0:0],
            underlying={"regularMarketPrice": 201.5},
        )


def test_yahoo_normalizes_nan_and_limits_expiries(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda _symbol: FakeYahooTicker()),
    )
    result = YahooProvider(cache_ttl_seconds=0).option_chain("AAPL", date.today())

    assert len(result.quotes) == 5
    assert result.quotes[0].volume is None
    assert result.quotes[0].open_interest is None
    assert result.quotes[0].implied_volatility is None
    assert result.diagnostics.raw_count == 10
    assert result.diagnostics.accepted_count == 5
    assert result.diagnostics.rejection_counts == {"invalid_strike": 5}


def test_yahoo_rejects_non_finite_spot(monkeypatch):
    ticker = FakeYahooTicker()
    ticker.fast_info = {"last_price": float("nan")}
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda _symbol: ticker),
    )

    ticker.option_chain = lambda _expiry: SimpleNamespace(
        calls=pd.DataFrame(),
        puts=pd.DataFrame(),
        underlying={},
    )

    with pytest.raises(MarketDataProviderError, match="spot price"):
        YahooProvider(cache_ttl_seconds=0).option_chain("AAPL", date.today())


def test_yahoo_uses_option_chain_metadata_when_fast_info_is_broken(monkeypatch):
    ticker = FakeYahooTicker()

    class BrokenFastInfo:
        def __getitem__(self, _key):
            raise AttributeError("'PriceHistory' object has no attribute '_dividends'")

    ticker.fast_info = BrokenFastInfo()
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda _symbol: ticker),
    )

    result = YahooProvider(cache_ttl_seconds=0).option_chain("AAPL", date.today())

    assert result.quotes[0].spot == 201.5


def test_yahoo_search_returns_provider_results_without_synthetic_ticker(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(
            Search=lambda _query, max_results: SimpleNamespace(
                quotes=[
                    {
                        "symbol": "NASQ.AS",
                        "shortname": "iShares NASDAQ 100 Swap UCITS ETF",
                        "exchange": "AMS",
                        "quoteType": "ETF",
                        "currency": "EUR",
                    }
                ][:max_results]
            )
        ),
    )

    from sabr_platform.providers import search_yahoo_underlyings

    rows = search_yahoo_underlyings("NASQ")

    assert [row["symbol"] for row in rows] == ["NASQ.AS"]
    assert rows[0]["name"].startswith("iShares NASDAQ")


def test_yahoo_cache_separates_standard_and_required_expiry_requests(monkeypatch):
    ticker = FakeYahooTicker()
    calls = []
    original = ticker.option_chain

    def option_chain(expiry):
        calls.append(expiry)
        return original(expiry)

    ticker.option_chain = option_chain
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda _symbol: ticker),
    )
    YahooProvider._cache.clear()

    YahooProvider(cache_ttl_seconds=60).option_chain("AAPL", date.today())
    YahooProvider(
        required_expiry=date(2026, 12, 18),
        cache_ttl_seconds=60,
    ).option_chain("AAPL", date.today())

    assert len(calls) == 11


def test_missing_liquidity_is_not_automatically_rejected(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(Ticker=lambda _symbol: FakeYahooTicker()),
    )
    result = YahooProvider(cache_ttl_seconds=0).option_chain("AAPL", date.today())
    quotes = [
        replace(
            result.quotes[0],
            strike=205.0 + index * 5,
            implied_volatility=0.2,
        )
        for index in range(5)
    ]
    cleaned, reasons = clean_quotes(
        quotes,
        min_volume=10,
        min_open_interest=50,
        min_moneyness=0.5,
        max_moneyness=1.5,
    )

    assert cleaned
    assert reasons.get("illiquid", 0) == 0


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_alpaca_maps_indicative_snapshots_and_paginates():
    calls = []

    def open_url(request, timeout):
        calls.append((request.full_url, timeout, dict(request.header_items())))
        if len(calls) == 1:
            return FakeResponse(
                {
                    "snapshots": {
                        "AAPL260717C00200000": {
                            "latestQuote": {"bp": 4.0, "ap": 4.2},
                            "impliedVolatility": 0.24,
                        }
                    },
                    "next_page_token": "next",
                }
            )
        return FakeResponse(
            {
                "snapshots": {
                    "AAPL260717P00190000": {
                        "latestQuote": {"bp": 2.0, "ap": 2.2},
                        "impliedVolatility": None,
                    }
                }
            }
        )

    provider = AlpacaProvider(
        api_key="key",
        api_secret="secret",
        opener=open_url,
        spot_loader=lambda _symbol: 200.0,
        cache_ttl_seconds=0,
    )
    result = provider.option_chain("AAPL", date(2026, 6, 9))

    assert len(result.quotes) == 2
    assert result.quotes[0].volume is None
    assert result.quotes[0].open_interest is None
    assert result.diagnostics.feed == "indicative"
    assert result.diagnostics.delayed is True
    assert "page_token=next" in calls[1][0]
    headers = {key.lower(): value for key, value in calls[0][2].items()}
    assert headers["apca-api-key-id"] == "key"


def test_alpaca_requires_server_side_credentials():
    with pytest.raises(MarketDataProviderError) as error:
        AlpacaProvider(api_key="", api_secret="").option_chain("AAPL", date.today())
    assert error.value.kind == "credentials"


def test_alpaca_classifies_rate_limits():
    def rate_limited(request, timeout):
        raise HTTPError(request.full_url, 429, "rate limited", {}, None)

    provider = AlpacaProvider(
        api_key="key",
        api_secret="secret",
        opener=rate_limited,
        spot_loader=lambda _symbol: 200.0,
        retry_delay_seconds=0,
        cache_ttl_seconds=0,
    )
    with pytest.raises(MarketDataProviderError) as error:
        provider.option_chain("AAPL", date.today())
    assert error.value.kind == "rate_limit"
