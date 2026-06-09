from __future__ import annotations

from math import sqrt

import numpy as np
from scipy.optimize import least_squares

from .domain import SabrParameters


def hagan_lognormal_vol(
    forward: float,
    strike: float | np.ndarray,
    maturity: float,
    alpha: float,
    beta: float,
    rho: float,
    nu: float,
) -> np.ndarray:
    strikes = np.asarray(strike, dtype=float)
    if forward <= 0 or np.any(strikes <= 0):
        raise ValueError("forward and strikes must be positive")
    if alpha <= 0 or nu < 0 or not 0 <= beta <= 1 or not -1 < rho < 1:
        raise ValueError("invalid SABR parameters")

    one_minus_beta = 1.0 - beta
    log_fk = np.log(forward / strikes)
    fk_beta = (forward * strikes) ** (0.5 * one_minus_beta)
    z = (nu / alpha) * fk_beta * log_fk
    root = np.sqrt(np.maximum(1.0 - 2.0 * rho * z + z * z, 1e-16))
    x_z = np.log((root + z - rho) / (1.0 - rho))
    z_over_x = np.divide(z, x_z, out=np.ones_like(z), where=np.abs(x_z) > 1e-10)

    denominator = fk_beta * (
        1.0
        + (one_minus_beta**2 / 24.0) * log_fk**2
        + (one_minus_beta**4 / 1920.0) * log_fk**4
    )
    correction = (
        (one_minus_beta**2 / 24.0) * alpha**2 / (forward * strikes) ** one_minus_beta
        + 0.25 * rho * beta * nu * alpha / fk_beta
        + (2.0 - 3.0 * rho**2) * nu**2 / 24.0
    )
    result = alpha / denominator * z_over_x * (1.0 + correction * maturity)

    atm = np.abs(log_fk) < 1e-7
    if np.any(atm):
        f_beta = forward**one_minus_beta
        atm_correction = (
            one_minus_beta**2 * alpha**2 / (24.0 * f_beta**2)
            + rho * beta * nu * alpha / (4.0 * f_beta)
            + (2.0 - 3.0 * rho**2) * nu**2 / 24.0
        )
        result = np.where(
            atm, alpha / f_beta * (1.0 + atm_correction * maturity), result
        )
    return result


def calibrate_expiry(
    forward: float,
    strikes: np.ndarray,
    market_vols: np.ndarray,
    maturity: float,
    *,
    beta: float = 0.5,
    weights: np.ndarray | None = None,
    initial: np.ndarray | None = None,
) -> SabrParameters:
    strikes = np.asarray(strikes, dtype=float)
    market_vols = np.asarray(market_vols, dtype=float)
    valid = (
        np.isfinite(strikes)
        & np.isfinite(market_vols)
        & (strikes > 0)
        & (market_vols > 0)
    )
    strikes, market_vols = strikes[valid], market_vols[valid]
    if strikes.size < 5:
        raise ValueError("at least five valid strikes are required for calibration")

    if weights is None:
        weights = np.ones_like(market_vols)
    else:
        weights = np.asarray(weights, dtype=float)[valid]
    weights = weights / max(weights.mean(), 1e-12)

    atm_index = int(np.argmin(np.abs(strikes - forward)))
    initial_alpha = max(market_vols[atm_index] * forward ** (1.0 - beta), 1e-3)

    def residuals(theta: np.ndarray) -> np.ndarray:
        alpha, rho, nu = theta
        model = hagan_lognormal_vol(
            forward, strikes, maturity, alpha, beta, rho, nu
        )
        return (model - market_vols) * np.sqrt(weights)

    start = (
        np.asarray(initial, dtype=float)
        if initial is not None
        else np.array([initial_alpha, -0.25, 0.5])
    )
    lower_bounds = np.array([1e-5, -0.999, 1e-5])
    upper_bounds = np.array(
        [max(5.0, initial_alpha * 4.0, float(start[0]) * 2.0), 0.999, 5.0]
    )
    start = np.clip(start, lower_bounds + 1e-8, upper_bounds - 1e-8)
    result = least_squares(
        residuals,
        x0=start,
        bounds=(lower_bounds, upper_bounds),
        loss="soft_l1",
        f_scale=0.01,
        max_nfev=3000,
    )
    fitted = hagan_lognormal_vol(
        forward, strikes, maturity, result.x[0], beta, result.x[1], result.x[2]
    )
    rmse = sqrt(float(np.mean((fitted - market_vols) ** 2)))
    return SabrParameters(
        alpha=float(result.x[0]),
        beta=beta,
        rho=float(result.x[1]),
        nu=float(result.x[2]),
        rmse=rmse,
        success=bool(result.success),
        iterations=int(result.nfev),
    )
