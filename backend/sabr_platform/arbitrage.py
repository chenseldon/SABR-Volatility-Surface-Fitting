from __future__ import annotations

from collections import defaultdict
from math import exp
import numpy as np

from .pricing import black76_price


def validate_surface(surface: list[dict], calibrations: list[dict]) -> dict:
    """Run discrete static-arbitrage checks on the published surface grid."""
    calibration_by_expiry = {row["expiry"]: row for row in calibrations}
    grouped: defaultdict[str, list[dict]] = defaultdict(list)
    for point in surface:
        grouped[point["expiry"]].append(point)

    monotonic_violations: list[dict] = []
    butterfly_violations: list[dict] = []
    density_violations: list[dict] = []
    total_variance: defaultdict[float, list[tuple[float, float, str]]] = defaultdict(list)

    for expiry, points in grouped.items():
        calibration = calibration_by_expiry[expiry]
        forward = float(calibration["forward"])
        maturity = float(calibration["maturity"])
        rate = float(calibration.get("rate", 0.0))
        ordered = sorted(points, key=lambda row: row["moneyness"])
        strikes = np.array([row.get("strike", row["moneyness"] * forward) for row in ordered])
        calls = np.array(
            [
                black76_price(forward, strike, maturity, rate, row["iv"], "call")
                for strike, row in zip(strikes, ordered)
            ]
        )

        first = np.diff(calls) / np.diff(strikes)
        minimum_slope = -exp(-rate * maturity)
        for index, slope in enumerate(first):
            if slope > 1e-8 or slope < minimum_slope - 1e-8:
                monotonic_violations.append(
                    {
                        "expiry": expiry,
                        "strike": float(strikes[index]),
                        "slope": float(slope),
                        "minimum_slope": float(minimum_slope),
                    }
                )

        second = np.diff(first) / ((strikes[2:] - strikes[:-2]) / 2.0)
        for index, curvature in enumerate(second, start=1):
            if curvature < -1e-8:
                violation = {
                    "expiry": expiry,
                    "strike": float(strikes[index]),
                    "curvature": float(curvature),
                }
                butterfly_violations.append(violation)
                density_violations.append(violation)

        for row in ordered:
            total_variance[round(float(row["moneyness"]), 8)].append(
                (maturity, float(row["iv"]) ** 2 * maturity, expiry)
            )

    calendar_violations: list[dict] = []
    for moneyness, rows in total_variance.items():
        rows.sort()
        for previous, current in zip(rows, rows[1:]):
            if current[1] + 1e-8 < previous[1]:
                calendar_violations.append(
                    {
                        "moneyness": moneyness,
                        "short_expiry": previous[2],
                        "long_expiry": current[2],
                        "variance_drop": float(previous[1] - current[1]),
                    }
                )

    def result(name: str, violations: list[dict]) -> dict:
        return {
            "name": name,
            "status": "pass" if not violations else "fail",
            "violation_count": len(violations),
            "violations": violations[:25],
        }

    checks = {
        "monotonicity": result("Call monotonicity", monotonic_violations),
        "butterfly": result("Strike convexity", butterfly_violations),
        "calendar": result("Calendar total variance", calendar_violations),
        "density": result("Risk-neutral density", density_violations),
    }
    return {
        "status": "pass" if all(row["status"] == "pass" for row in checks.values()) else "fail",
        "checks": checks,
        "method": "discrete call-price monotonicity/convexity and total-variance calendar checks",
    }
