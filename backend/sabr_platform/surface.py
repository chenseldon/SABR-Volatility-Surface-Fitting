from __future__ import annotations

from collections import defaultdict

import numpy as np

from .domain import OptionQuote
from .arbitrage import validate_surface
from .sabr import calibrate_expiry, hagan_lognormal_vol


def calibrate_surface(
    quotes: list[OptionQuote],
    *,
    beta: float = 0.5,
    moneyness_grid: np.ndarray | None = None,
) -> dict:
    if not quotes:
        raise ValueError("no quotes supplied")
    moneyness_grid = (
        np.asarray(moneyness_grid, dtype=float)
        if moneyness_grid is not None
        else np.linspace(0.7, 1.3, 31)
    )
    grouped: defaultdict[object, list[OptionQuote]] = defaultdict(list)
    for quote in quotes:
        grouped[quote.expiry].append(quote)

    calibrations: list[dict] = []
    smiles: list[dict] = []
    surface_rows: list[dict] = []
    residuals: list[dict] = []
    previous_parameters: np.ndarray | None = None

    for expiry in sorted(grouped):
        expiry_quotes = sorted(grouped[expiry], key=lambda quote: quote.strike)
        forward = float(np.median([quote.forward for quote in expiry_quotes]))
        maturity = float(np.median([quote.maturity for quote in expiry_quotes]))
        strikes = np.array([quote.strike for quote in expiry_quotes])
        market_vols = np.array([quote.implied_volatility for quote in expiry_quotes])
        liquidity = np.sqrt(
            np.array(
                [
                    max((quote.volume or 0) + (quote.open_interest or 0), 1)
                    for quote in expiry_quotes
                ],
                dtype=float,
            )
        )
        relative_spread = np.array(
            [(quote.ask - quote.bid) / max(quote.mid, 1e-8) for quote in expiry_quotes]
        )
        weights = liquidity / np.clip(relative_spread, 0.01, 0.5)
        params = calibrate_expiry(
            forward,
            strikes,
            market_vols,
            maturity,
            beta=beta,
            weights=weights,
            initial=previous_parameters,
        )
        previous_parameters = np.array([params.alpha, params.rho, params.nu])
        fitted = hagan_lognormal_vol(
            forward,
            strikes,
            maturity,
            params.alpha,
            params.beta,
            params.rho,
            params.nu,
        )
        expiry_key = expiry.isoformat()
        calibrations.append(
            {
                "expiry": expiry_key,
                "maturity": maturity,
                "forward": forward,
                "rate": float(np.median([quote.rate for quote in expiry_quotes])),
                **params.to_dict(),
            }
        )
        for quote, fit in zip(expiry_quotes, fitted):
            row = {
                "expiry": expiry_key,
                "maturity": maturity,
                "moneyness": quote.moneyness,
                "strike": quote.strike,
                "market_iv": quote.implied_volatility,
                "model_iv": float(fit),
            }
            smiles.append(row)
            residuals.append({**row, "residual": float(fit - quote.implied_volatility)})

        grid_strikes = moneyness_grid * forward
        grid_vols = hagan_lognormal_vol(
            forward,
            grid_strikes,
            maturity,
            params.alpha,
            params.beta,
            params.rho,
            params.nu,
        )
        for moneyness, volatility in zip(moneyness_grid, grid_vols):
            surface_rows.append(
                {
                    "expiry": expiry_key,
                    "maturity": maturity,
                    "moneyness": float(moneyness),
                    "strike": float(moneyness * forward),
                    "iv": float(volatility),
                }
            )

    all_residuals = np.array([row["residual"] for row in residuals])
    validation = validate_surface(surface_rows, calibrations)
    converged = all(row["success"] for row in calibrations)
    publishable = converged and validation["status"] == "pass"
    return {
        "calibrations": calibrations,
        "smiles": smiles,
        "surface": surface_rows,
        "residuals": residuals,
        "summary": {
            "expiries": len(calibrations),
            "observations": len(smiles),
            "rmse": float(np.sqrt(np.mean(all_residuals**2))),
            "max_abs_error": float(np.max(np.abs(all_residuals))),
            "converged": converged,
        },
        "validation": validation,
        "publication": {
            "status": "publishable" if publishable else "blocked",
            "projection_applied": False,
            "max_adjustment": 0.0,
        },
    }
