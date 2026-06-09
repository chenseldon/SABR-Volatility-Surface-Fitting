from dataclasses import replace
from datetime import date

from sabr_platform.cleaning import clean_quotes
from sabr_platform.providers import SnapshotProvider
from sabr_platform.surface import calibrate_surface


def test_snapshot_pipeline_produces_surface():
    raw = SnapshotProvider().option_chain("SPY", date(2025, 5, 15))
    cleaned, reasons = clean_quotes(raw)
    result = calibrate_surface(cleaned)
    assert len(raw) > len(cleaned) > 50
    assert reasons.get("non_otm", 0) == 0  # Snapshot already emits OTM contracts.
    assert result["summary"]["expiries"] == 5
    assert result["summary"]["converged"]
    assert result["summary"]["rmse"] < 0.01


def test_surface_calibration_accepts_unknown_liquidity():
    raw = SnapshotProvider().option_chain("SPY", date(2025, 5, 15)).quotes
    unknown_liquidity = [
        replace(quote, volume=None, open_interest=None)
        for quote in raw
    ]
    cleaned, _ = clean_quotes(unknown_liquidity)

    result = calibrate_surface(cleaned)

    assert result["summary"]["converged"]
