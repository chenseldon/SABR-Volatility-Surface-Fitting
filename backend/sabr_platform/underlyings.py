from __future__ import annotations

import re
from dataclasses import asdict, dataclass


SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,23}$")


@dataclass(frozen=True)
class UnderlyingDescriptor:
    symbol: str
    name: str
    market: str
    currency: str
    asset_type: str
    provider: str
    capabilities: tuple[str, ...]

    def to_dict(self) -> dict:
        value = asdict(self)
        value["capabilities"] = list(self.capabilities)
        return value


BUILT_IN_UNDERLYINGS = {
    "SPY": UnderlyingDescriptor(
        "SPY",
        "SPDR S&P 500 ETF Trust",
        "US",
        "USD",
        "etf",
        "snapshot",
        ("quotes", "calibration", "risk"),
    ),
    "510300": UnderlyingDescriptor(
        "510300",
        "Huatai-PineBridge CSI 300 ETF",
        "CN",
        "CNY",
        "etf",
        "snapshot",
        ("quotes", "calibration", "risk"),
    ),
}


def normalize_symbol(value: str) -> str:
    symbol = value.strip().upper().replace(" ", "")
    if not SYMBOL_PATTERN.fullmatch(symbol):
        raise ValueError("symbol must contain only letters, digits, dot or hyphen")
    return symbol


def inferred_descriptor(symbol: str, market: str = "US") -> UnderlyingDescriptor:
    symbol = normalize_symbol(symbol)
    if symbol in BUILT_IN_UNDERLYINGS:
        return BUILT_IN_UNDERLYINGS[symbol]
    if market == "CN":
        return UnderlyingDescriptor(
            symbol,
            symbol,
            "CN",
            "CNY",
            "unknown",
            "imported",
            ("search",),
        )
    return UnderlyingDescriptor(
        symbol,
        symbol,
        "US",
        "USD",
        "equity",
        "yahoo",
        ("search", "resolve"),
    )


def descriptor_for_provider(
    symbol: str,
    market: str,
    provider: str,
) -> UnderlyingDescriptor:
    descriptor = inferred_descriptor(symbol, market)
    if market != "US" or provider not in {"yahoo", "alpaca"}:
        return descriptor
    return UnderlyingDescriptor(
        descriptor.symbol,
        descriptor.name,
        descriptor.market,
        descriptor.currency,
        descriptor.asset_type,
        provider,
        ("search", "resolve", "quotes", "calibration", "risk"),
    )
