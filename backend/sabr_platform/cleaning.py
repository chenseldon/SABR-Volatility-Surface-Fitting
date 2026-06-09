from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np

from .domain import OptionQuote
from .pricing import implied_volatility


def apply_put_call_parity_forwards(
    quotes: list[OptionQuote],
    *,
    allow_parity: bool = True,
) -> tuple[list[OptionQuote], dict[str, float]]:
    """Infer expiry forwards from matched call/put mids when both sides are available."""
    if not allow_parity:
        return quotes, {}
    pairs: defaultdict[tuple[object, float], dict[str, OptionQuote]] = defaultdict(dict)
    for quote in quotes:
        pairs[(quote.expiry, quote.strike)][quote.option_type] = quote
    candidates: defaultdict[object, list[float]] = defaultdict(list)
    for (expiry, strike), pair in pairs.items():
        if "call" not in pair or "put" not in pair:
            continue
        call, put = pair["call"], pair["put"]
        forward = strike + (call.mid - put.mid) * np.exp(call.rate * call.maturity)
        if forward > 0 and np.isfinite(forward):
            candidates[expiry].append(float(forward))
    forwards = {
        expiry: float(np.median(values))
        for expiry, values in candidates.items()
        if len(values) >= 3
    }
    return [
        replace(quote, forward_override=forwards.get(quote.expiry))
        if quote.expiry in forwards else quote
        for quote in quotes
    ], {expiry.isoformat(): value for expiry, value in forwards.items()}


def clean_quotes(
    quotes: list[OptionQuote],
    *,
    min_volume: int = 10,
    min_open_interest: int = 50,
    max_relative_spread: float = 0.35,
    min_moneyness: float = 0.65,
    max_moneyness: float = 1.35,
) -> tuple[list[OptionQuote], dict[str, int]]:
    reasons: defaultdict[str, int] = defaultdict(int)
    cleaned: list[OptionQuote] = []

    for quote in quotes:
        if quote.bid <= 0 or quote.ask <= quote.bid:
            reasons["invalid_market"] += 1
            continue
        if (
            (quote.volume is not None and quote.volume < min_volume)
            or (
                quote.open_interest is not None
                and quote.open_interest < min_open_interest
            )
        ):
            reasons["illiquid"] += 1
            continue
        if (quote.ask - quote.bid) / quote.mid > max_relative_spread:
            reasons["wide_spread"] += 1
            continue
        if not min_moneyness <= quote.moneyness <= max_moneyness:
            reasons["deep_moneyness"] += 1
            continue

        # Use OTM options because they are generally the most liquid and least
        # sensitive to exercise-style and dividend modeling errors.
        if quote.option_type == "call" and quote.strike < quote.forward:
            reasons["non_otm"] += 1
            continue
        if quote.option_type == "put" and quote.strike >= quote.forward:
            reasons["non_otm"] += 1
            continue

        iv = quote.implied_volatility or implied_volatility(
            quote.mid,
            quote.forward,
            quote.strike,
            quote.maturity,
            quote.rate,
            quote.option_type,
        )
        if iv is None or not 0.03 <= iv <= 3.0 or not np.isfinite(iv):
            reasons["invalid_iv"] += 1
            continue
        cleaned.append(replace(quote, implied_volatility=float(iv)))

    by_expiry: defaultdict[object, list[OptionQuote]] = defaultdict(list)
    for quote in cleaned:
        by_expiry[quote.expiry].append(quote)

    final: list[OptionQuote] = []
    for expiry_quotes in by_expiry.values():
        vols = np.array([quote.implied_volatility for quote in expiry_quotes], dtype=float)
        if len(vols) < 5:
            reasons["sparse_expiry"] += len(expiry_quotes)
            continue
        median = float(np.median(vols))
        mad = float(np.median(np.abs(vols - median)))
        threshold = max(6.0 * mad, 0.08)
        for quote in expiry_quotes:
            if abs(float(quote.implied_volatility) - median) > threshold:
                reasons["iv_outlier"] += 1
            else:
                final.append(quote)
    return final, dict(reasons)
