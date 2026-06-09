from __future__ import annotations

from collections import defaultdict
from datetime import date
from math import exp, log, pi, sqrt

from .portfolio import INSTRUMENTS, maturity
from .pricing import normal_cdf


def normal_pdf(value: float) -> float:
    return exp(-0.5 * value * value) / sqrt(2.0 * pi)


def bsm_value_greeks(
    spot: float,
    strike: float,
    maturity_years: float,
    rate: float,
    dividend: float,
    volatility: float,
    option_type: str,
) -> dict:
    if maturity_years <= 0 or volatility <= 0:
        intrinsic = max(spot - strike, 0.0) if option_type == "call" else max(strike - spot, 0.0)
        delta = (
            (1.0 if spot > strike else 0.0)
            if option_type == "call"
            else (-1.0 if spot < strike else 0.0)
        )
        return {"price": intrinsic, "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    root_t = sqrt(maturity_years)
    d1 = (
        log(spot / strike)
        + (rate - dividend + 0.5 * volatility * volatility) * maturity_years
    ) / (volatility * root_t)
    d2 = d1 - volatility * root_t
    discount_r = exp(-rate * maturity_years)
    discount_q = exp(-dividend * maturity_years)
    density = normal_pdf(d1)
    if option_type == "call":
        price = spot * discount_q * normal_cdf(d1) - strike * discount_r * normal_cdf(d2)
        delta = discount_q * normal_cdf(d1)
        theta = (
            -spot * discount_q * density * volatility / (2 * root_t)
            - rate * strike * discount_r * normal_cdf(d2)
            + dividend * spot * discount_q * normal_cdf(d1)
        ) / 365.0
    else:
        price = strike * discount_r * normal_cdf(-d2) - spot * discount_q * normal_cdf(-d1)
        delta = discount_q * (normal_cdf(d1) - 1)
        theta = (
            -spot * discount_q * density * volatility / (2 * root_t)
            + rate * strike * discount_r * normal_cdf(-d2)
            - dividend * spot * discount_q * normal_cdf(-d1)
        ) / 365.0
    gamma = discount_q * density / (spot * volatility * root_t)
    vega = spot * discount_q * density * root_t / 100.0
    return {"price": price, "delta": delta, "gamma": gamma, "vega": vega, "theta": theta}


def black76_value_greeks(
    forward: float,
    strike: float,
    maturity_years: float,
    rate: float,
    volatility: float,
    option_type: str,
) -> dict:
    discount = exp(-rate * maturity_years)
    if maturity_years <= 0 or volatility <= 0:
        intrinsic = max(forward - strike, 0.0) if option_type == "call" else max(strike - forward, 0.0)
        delta = discount * (
            (1.0 if forward > strike else 0.0)
            if option_type == "call"
            else (-1.0 if forward < strike else 0.0)
        )
        return {"price": discount * intrinsic, "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    root_t = sqrt(maturity_years)
    d1 = (log(forward / strike) + 0.5 * volatility**2 * maturity_years) / (
        volatility * root_t
    )
    d2 = d1 - volatility * root_t
    density = normal_pdf(d1)
    if option_type == "call":
        price = discount * (forward * normal_cdf(d1) - strike * normal_cdf(d2))
        delta = discount * normal_cdf(d1)
    else:
        price = discount * (strike * normal_cdf(-d2) - forward * normal_cdf(-d1))
        delta = -discount * normal_cdf(-d1)
    gamma = discount * density / (forward * volatility * root_t)
    vega = discount * forward * density * root_t / 100.0
    return {"price": price, "delta": delta, "gamma": gamma, "vega": vega, "theta": 0.0}


def crr_american_price(
    spot: float,
    strike: float,
    maturity_years: float,
    rate: float,
    dividend: float,
    volatility: float,
    option_type: str,
    steps: int = 200,
) -> float:
    if maturity_years <= 0:
        return max(spot - strike, 0.0) if option_type == "call" else max(strike - spot, 0.0)
    dt = maturity_years / steps
    up = exp(volatility * sqrt(dt))
    down = 1.0 / up
    probability = (exp((rate - dividend) * dt) - down) / (up - down)
    probability = min(max(probability, 0.0), 1.0)
    discount = exp(-rate * dt)
    values = []
    for index in range(steps + 1):
        terminal = spot * up ** (steps - index) * down**index
        values.append(max(terminal - strike, 0.0) if option_type == "call" else max(strike - terminal, 0.0))
    for level in range(steps - 1, -1, -1):
        next_values = []
        for index in range(level + 1):
            node_spot = spot * up ** (level - index) * down**index
            continuation = discount * (
                probability * values[index] + (1.0 - probability) * values[index + 1]
            )
            exercise = max(node_spot - strike, 0.0) if option_type == "call" else max(strike - node_spot, 0.0)
            next_values.append(max(continuation, exercise))
        values = next_values
    return values[0]


def american_value_greeks(**inputs: float | str) -> dict:
    price_args = dict(inputs)
    spot = float(price_args["spot"])
    volatility = float(price_args["volatility"])
    price = crr_american_price(**price_args)
    spot_bump = max(spot * 0.005, 0.01)
    vol_bump = 0.01
    up = crr_american_price(**{**price_args, "spot": spot + spot_bump})
    down = crr_american_price(**{**price_args, "spot": max(spot - spot_bump, 1e-6)})
    vol_up = crr_american_price(**{**price_args, "volatility": volatility + vol_bump})
    day = 1.0 / 365.0
    shorter = crr_american_price(
        **{**price_args, "maturity_years": max(float(price_args["maturity_years"]) - day, 0.0)}
    )
    return {
        "price": price,
        "delta": (up - down) / (2 * spot_bump),
        "gamma": (up - 2 * price + down) / (spot_bump**2),
        "vega": vol_up - price,
        "theta": shorter - price,
        "bumps": {"spot": spot_bump, "volatility": vol_bump, "time_days": 1},
    }


def surface_volatility(surface: dict, expiry: str, strike: float) -> float:
    payload = surface["payload"]
    calibrations = sorted(payload["calibrations"], key=lambda row: row["maturity"])
    target_date = date.fromisoformat(expiry)
    first_date = date.fromisoformat(calibrations[0]["expiry"])
    last_date = date.fromisoformat(calibrations[-1]["expiry"])
    if target_date < first_date or target_date > last_date:
        raise ValueError(f"expiry {expiry} lies outside the published surface")

    exact = next((row for row in calibrations if row["expiry"] == expiry), None)
    if exact:
        target_maturity = float(exact["maturity"])
    else:
        short = max(
            (
                row
                for row in calibrations
                if date.fromisoformat(row["expiry"]) < target_date
            ),
            key=lambda row: date.fromisoformat(row["expiry"]),
        )
        long = min(
            (
                row
                for row in calibrations
                if date.fromisoformat(row["expiry"]) > target_date
            ),
            key=lambda row: date.fromisoformat(row["expiry"]),
        )
        weight = (target_date - date.fromisoformat(short["expiry"])).days / (
            date.fromisoformat(long["expiry"]) - date.fromisoformat(short["expiry"])
        ).days
        target_maturity = float(short["maturity"]) + weight * (
            float(long["maturity"]) - float(short["maturity"])
        )

    by_maturity: defaultdict[float, list[dict]] = defaultdict(list)
    for point in payload["surface"]:
        by_maturity[float(point["maturity"])].append(point)
    maturities = sorted(by_maturity)
    lower = max(value for value in maturities if value <= target_maturity)
    upper = min(value for value in maturities if value >= target_maturity)

    def total_variance(maturity_value: float) -> float:
        calibration = min(
            calibrations, key=lambda row: abs(float(row["maturity"]) - maturity_value)
        )
        moneyness = strike / float(calibration["forward"])
        rows = sorted(by_maturity[maturity_value], key=lambda row: row["moneyness"])
        if not float(rows[0]["moneyness"]) <= moneyness <= float(rows[-1]["moneyness"]):
            raise ValueError(f"strike {strike} lies outside the surface grid for {expiry}")
        right_index = next(
            index for index, row in enumerate(rows) if float(row["moneyness"]) >= moneyness
        )
        if right_index == 0:
            volatility = float(rows[0]["iv"])
        else:
            left_row, right_row = rows[right_index - 1], rows[right_index]
            width = float(right_row["moneyness"]) - float(left_row["moneyness"])
            weight = 0.0 if width == 0 else (
                moneyness - float(left_row["moneyness"])
            ) / width
            volatility = float(left_row["iv"]) + weight * (
                float(right_row["iv"]) - float(left_row["iv"])
            )
        return volatility**2 * maturity_value

    lower_variance = total_variance(lower)
    if lower == upper:
        return sqrt(lower_variance / target_maturity)
    upper_variance = total_variance(upper)
    weight = (target_maturity - lower) / (upper - lower)
    return sqrt((lower_variance + weight * (upper_variance - lower_variance)) / target_maturity)


def run_portfolio_risk(
    positions: list[dict],
    market: dict[str, dict],
    valuation_date: date,
    spot_shocks: list[float],
    vol_shocks: list[float],
    *,
    surface: dict | None = None,
    surfaces: dict[str, dict] | None = None,
    instruments: dict | None = None,
) -> dict:
    instrument_map = instruments or INSTRUMENTS
    surface_map = surfaces or (
        {surface["payload"]["underlying"]: surface} if surface is not None else {}
    )
    rows: list[dict] = []
    totals_by_currency: defaultdict[str, dict[str, float]] = defaultdict(
        lambda: {
            "market_value": 0.0,
            "pnl": 0.0,
            "delta": 0.0,
            "gamma": 0.0,
            "vega": 0.0,
            "theta": 0.0,
        }
    )
    for position in positions:
        spec = instrument_map[position["instrument_id"]]
        if spec.underlying not in market:
            raise ValueError(f"market snapshot does not cover {spec.underlying}")
        quote = market[spec.underlying]
        quantity_scale = position["quantity"] * spec.multiplier
        if spec.asset_class != "option":
            greeks = {"price": quote["spot"], "delta": 1.0, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
            model = "spot"
        else:
            years = maturity(spec.expiry, valuation_date)
            volatility = float(quote["volatility"])
            selected_surface = surface_map.get(spec.underlying)
            if selected_surface is not None:
                volatility = surface_volatility(
                    selected_surface,
                    str(spec.expiry),
                    float(spec.strike),
                )
            inputs = {
                "spot": quote["spot"],
                "strike": float(spec.strike),
                "maturity_years": years,
                "rate": quote["rate"],
                "dividend": quote["dividend"],
                "volatility": volatility,
                "option_type": str(spec.option_type),
            }
            if spec.underlying_type == "future":
                greeks = black76_value_greeks(
                    forward=quote.get("forward", quote["spot"]),
                    strike=float(spec.strike),
                    maturity_years=years,
                    rate=quote["rate"],
                    volatility=volatility,
                    option_type=str(spec.option_type),
                )
                model = "Black-76"
            elif spec.exercise_style == "american":
                greeks = american_value_greeks(**inputs)
                model = "CRR"
            else:
                greeks = bsm_value_greeks(**inputs)
                model = "BSM"
        market_value = greeks["price"] * quantity_scale
        row = {
            **position,
            "currency": spec.currency,
            "model": model,
            "price": greeks["price"],
            "market_value": market_value,
            "pnl": market_value - position["cost_price"] * quantity_scale,
            **{name: greeks[name] * quantity_scale for name in ("delta", "gamma", "vega", "theta")},
        }
        rows.append(row)
        for key in totals_by_currency[spec.currency]:
            totals_by_currency[spec.currency][key] += row[key]

    scenarios = []
    for spot_shock in spot_shocks:
        for vol_shock in vol_shocks:
            pnl_by_currency: defaultdict[str, float] = defaultdict(float)
            for row in rows:
                spec = instrument_map[row["instrument_id"]]
                spot_move = market[spec.underlying]["spot"] * spot_shock
                pnl_by_currency[spec.currency] += (
                    row["delta"] * spot_move
                    + 0.5 * row["gamma"] * spot_move**2
                    + row["vega"] * (vol_shock * 100.0)
                )
            scenarios.append(
                {
                    "spot_shock": spot_shock,
                    "vol_shock": vol_shock,
                    "pnl_by_currency": dict(pnl_by_currency),
                }
            )
    return {
        "positions": rows,
        "totals_by_currency": dict(totals_by_currency),
        "base_currency_total": None,
        "scenarios": scenarios,
        "method": "greek_approximation",
    }
