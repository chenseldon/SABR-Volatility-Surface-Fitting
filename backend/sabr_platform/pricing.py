from __future__ import annotations

from math import erf, exp, log, pi, sqrt


SQRT_2 = sqrt(2.0)


def normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + erf(value / SQRT_2))


def black76_price(
    forward: float,
    strike: float,
    maturity: float,
    rate: float,
    volatility: float,
    option_type: str,
) -> float:
    discount = exp(-rate * maturity)
    if maturity <= 0 or volatility <= 0:
        intrinsic = max(forward - strike, 0.0)
        if option_type == "put":
            intrinsic = max(strike - forward, 0.0)
        return discount * intrinsic

    sigma_root_t = volatility * sqrt(maturity)
    d1 = (log(forward / strike) + 0.5 * volatility * volatility * maturity) / sigma_root_t
    d2 = d1 - sigma_root_t
    if option_type == "call":
        return discount * (forward * normal_cdf(d1) - strike * normal_cdf(d2))
    return discount * (strike * normal_cdf(-d2) - forward * normal_cdf(-d1))


def black76_vega(
    forward: float, strike: float, maturity: float, rate: float, volatility: float
) -> float:
    if maturity <= 0 or volatility <= 0:
        return 0.0
    sigma_root_t = volatility * sqrt(maturity)
    d1 = (log(forward / strike) + 0.5 * volatility * volatility * maturity) / sigma_root_t
    density = exp(-0.5 * d1 * d1) / sqrt(2.0 * pi)
    return exp(-rate * maturity) * forward * density * sqrt(maturity)


def implied_volatility(
    price: float,
    forward: float,
    strike: float,
    maturity: float,
    rate: float,
    option_type: str,
    *,
    lower: float = 1e-4,
    upper: float = 5.0,
    tolerance: float = 1e-8,
    max_iterations: int = 100,
) -> float | None:
    intrinsic = black76_price(forward, strike, maturity, rate, 0.0, option_type)
    maximum = exp(-rate * maturity) * (forward if option_type == "call" else strike)
    if price <= intrinsic + tolerance or price >= maximum:
        return None

    lo, hi = lower, upper
    for _ in range(max_iterations):
        mid = (lo + hi) / 2.0
        model = black76_price(forward, strike, maturity, rate, mid, option_type)
        if abs(model - price) <= tolerance:
            return mid
        if model > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2.0

