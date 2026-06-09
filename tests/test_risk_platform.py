from datetime import date
from pathlib import Path
from time import sleep

from fastapi.testclient import TestClient

from sabr_platform.api import RiskRunRequest, create_app, spreadsheet_safe
from sabr_platform.arbitrage import validate_surface
from sabr_platform.portfolio import (
    INSTRUMENTS,
    InstrumentRepository,
    InstrumentSpec,
    parse_positions_csv,
    validate_positions,
)
from sabr_platform.risk import bsm_value_greeks, run_portfolio_risk, surface_volatility
from sabr_platform.settings import Settings


def test_bsm_delta_matches_central_difference():
    inputs = dict(
        spot=100.0,
        strike=105.0,
        maturity_years=0.75,
        rate=0.03,
        dividend=0.01,
        volatility=0.24,
        option_type="call",
    )
    result = bsm_value_greeks(**inputs)
    bump = 0.01
    up = bsm_value_greeks(**{**inputs, "spot": inputs["spot"] + bump})["price"]
    down = bsm_value_greeks(**{**inputs, "spot": inputs["spot"] - bump})["price"]
    assert abs(result["delta"] - (up - down) / (2 * bump)) < 1e-5


def test_position_csv_rejects_unknown_and_duplicate_contracts():
    content = """portfolio,book,instrument_id,quantity,cost_price
Main,Options,SPY-20251219-C-600,2,12.5
Main,Options,SPY-20251219-C-600,1,12.0
Main,Options,UNKNOWN,3,1.0
""".replace("20251219", "20261218")
    positions, errors = parse_positions_csv(content)
    assert len(positions) == 1
    assert {row["error"] for row in errors} == {
        "duplicate portfolio/book/instrument row",
        "unknown instrument_id",
    }


def test_position_csv_rejects_non_finite_values():
    content = """portfolio,book,instrument_id,quantity,cost_price
Main,Cash,SPY,nan,575
"""
    positions, errors = parse_positions_csv(content)
    assert positions == []
    assert errors[0]["error"] == "quantity and cost_price must be finite"


def test_arbitrage_validator_detects_calendar_variance_drop():
    calibrations = [
        {"expiry": "2026-07-01", "maturity": 0.1, "forward": 100.0, "rate": 0.0},
        {"expiry": "2027-01-01", "maturity": 0.6, "forward": 100.0, "rate": 0.0},
    ]
    surface = []
    for expiry, maturity, volatility in [
        ("2026-07-01", 0.1, 0.80),
        ("2027-01-01", 0.6, 0.20),
    ]:
        for moneyness in [0.8, 0.9, 1.0, 1.1, 1.2]:
            surface.append(
                {
                    "expiry": expiry,
                    "maturity": maturity,
                    "moneyness": moneyness,
                    "strike": moneyness * 100.0,
                    "iv": volatility,
                }
            )
    result = validate_surface(surface, calibrations)
    assert result["status"] == "fail"
    assert result["checks"]["calendar"]["violation_count"] == 5


def test_arbitrage_validator_detects_call_slope_below_discount_bound():
    calibrations = [
        {"expiry": "2026-07-01", "maturity": 0.5, "forward": 100.0, "rate": 0.0},
    ]
    surface = [
        {
            "expiry": "2026-07-01",
            "maturity": 0.5,
            "moneyness": moneyness,
            "strike": moneyness * 100,
            "iv": volatility,
        }
        for moneyness, volatility in [(0.8, 3.0), (0.9, 0.05), (1.0, 0.05), (1.1, 0.05)]
    ]
    result = validate_surface(surface, calibrations)
    assert result["checks"]["monotonicity"]["status"] == "fail"


def test_risk_request_rejects_oversized_shock_arrays():
    try:
        RiskRunRequest(
            portfolio_version_id="PF",
            market_snapshot_id="MKT",
            surface_version_id="SURF",
            spot_shocks=[0.0] * 26,
            vol_shocks=[0.0],
        )
    except ValueError:
        pass
    else:
        raise AssertionError("oversized scenario arrays must be rejected")


def test_spreadsheet_text_is_neutralized():
    assert spreadsheet_safe("=HYPERLINK(\"https://example.test\")").startswith("'")
    assert spreadsheet_safe("Book A") == "Book A"


def test_portfolio_surface_risk_api_flow(tmp_path: Path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'risk.db'}"))
    client = TestClient(app)
    portfolio = client.post(
        "/api/portfolios/import",
        content=(
            "portfolio,book,instrument_id,quantity,cost_price\n"
            "Main,Options,SPY-20261218-C-600,2,12.5\n"
            "Main,Cash,SPY,50,575\n"
        ),
        headers={"Content-Type": "text/csv"},
    )
    assert portfolio.status_code == 201
    assert portfolio.json()["position_count"] == 2

    calibration = client.post(
        "/api/calibrations",
        json={
            "underlying": "SPY",
            "market": "US",
            "source": "snapshot",
            "valuation_date": "2026-06-09",
            "beta": 0.5,
        },
    ).json()
    job = None
    for _ in range(80):
        job = client.get(f"/api/calibrations/{calibration['id']}").json()
        if job["status"] in {"completed", "failed"}:
            break
        sleep(0.05)
    assert job and job["status"] == "completed"
    assert job["result"]["validation"]["status"] == "pass"

    surface = client.post(f"/api/surfaces/{calibration['id']}/publish")
    assert surface.status_code == 201
    published = surface.json()
    duplicate_publish = client.post(f"/api/surfaces/{calibration['id']}/publish")
    assert duplicate_publish.status_code == 201
    assert duplicate_publish.json()["id"] == published["id"]
    risk = client.post(
        "/api/risk-runs",
        json={
            "portfolio_version_id": portfolio.json()["id"],
            "market_snapshot_id": published["market_snapshot_id"],
            "surface_version_id": published["id"],
            "valuation_date": "2026-06-09",
        },
    )
    assert risk.status_code == 202
    risk_id = risk.json()["id"]
    completed = None
    for _ in range(80):
        completed = client.get(f"/api/risk-runs/{risk_id}").json()
        if completed["status"] in {"completed", "failed"}:
            break
        sleep(0.05)
    assert completed and completed["status"] == "completed"
    assert len(completed["scenarios"]) == 35
    assert set(completed["totals_by_currency"]) == {"USD"}
    assert completed["base_currency_total"] is None
    assert client.get(f"/api/risk-runs/{risk_id}/export.csv").status_code == 200
    xlsx = client.get(f"/api/risk-runs/{risk_id}/export.xlsx")
    assert xlsx.status_code == 200
    assert xlsx.content.startswith(b"PK")


def test_surface_interpolation_and_currency_totals():
    surface = {
        "payload": {
            "underlying": "SPY",
            "calibrations": [
                {"expiry": "2026-12-18", "maturity": 0.5, "forward": 600.0},
            ],
            "surface": [
                {
                    "expiry": "2026-12-18",
                    "maturity": 0.5,
                    "moneyness": moneyness,
                    "strike": moneyness * 600,
                    "iv": volatility,
                }
                for moneyness, volatility in [(0.9, 0.30), (1.0, 0.20), (1.1, 0.25)]
            ],
        }
    }
    assert 0.20 < surface_volatility(surface, "2026-12-18", 570.0) < 0.30
    result = run_portfolio_risk(
        [
            {"portfolio": "Main", "book": "US", "instrument_id": "SPY", "quantity": 1, "cost_price": 500},
            {"portfolio": "Main", "book": "CN", "instrument_id": "510300", "quantity": 1, "cost_price": 4},
        ],
        {
            "SPY": {"spot": 600.0, "rate": 0.03, "dividend": 0.01, "volatility": 0.2},
            "510300": {"spot": 4.0, "rate": 0.02, "dividend": 0.02, "volatility": 0.2},
        },
        date(2026, 6, 9),
        [0.0],
        [0.0],
    )
    assert set(result["totals_by_currency"]) == {"USD", "CNY"}
    assert result["base_currency_total"] is None


def test_portfolio_json_positions_use_dynamic_instrument_repository(tmp_path: Path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'manual.db'}"))
    client = TestClient(app)
    instrument = InstrumentSpec(
        "AAPL-20261218-C-250",
        "option",
        "AAPL",
        "CBOE",
        "USD",
        100,
        "american",
        "physical",
        "call",
        250,
        "2026-12-18",
    )

    forged = client.post(
        "/api/portfolios",
        json={
            "positions": [
                {
                    "portfolio": "Main",
                    "book": "Options",
                    "instrument_id": instrument.instrument_id,
                    "quantity": 2,
                    "cost_price": 8.5,
                }
            ],
            "instruments": [instrument.to_dict()],
        },
    )

    assert forged.status_code == 422
    assert "verified instrument search" in forged.json()["detail"]


def test_risk_request_rejects_invalid_provider_mapping():
    try:
        RiskRunRequest(
            portfolio_version_id="PF",
            provider_by_underlying={"SPY": "untrusted-provider"},
        )
    except ValueError:
        pass
    else:
        raise AssertionError("risk providers must be restricted to configured providers")


def test_validate_positions_rejects_duplicate_dynamic_contracts(tmp_path: Path):
    from sabr_platform.store import JobStore

    repository = InstrumentRepository(JobStore(f"sqlite:///{tmp_path / 'repo.db'}"))
    positions, errors = validate_positions(
        [
            {
                "portfolio": "Main",
                "book": "Options",
                "instrument_id": "SPY",
                "quantity": 1,
                "cost_price": 500,
            },
            {
                "portfolio": "Main",
                "book": "Options",
                "instrument_id": "SPY",
                "quantity": 2,
                "cost_price": 510,
            },
        ],
        repository,
    )

    assert len(positions) == 1
    assert errors[0]["error"] == "duplicate portfolio/book/instrument row"


def test_multi_surface_risk_uses_surface_for_each_underlying():
    cn_option = InstrumentSpec(
        "510300-20261223-C-4.10",
        "option",
        "510300",
        "SSE",
        "CNY",
        10000,
        "european",
        "physical",
        "call",
        4.10,
        "2026-12-23",
    )
    instruments = {**INSTRUMENTS, cn_option.instrument_id: cn_option}

    def surface(symbol: str, expiry: str, forward: float, volatility: float):
        maturity_value = (date.fromisoformat(expiry) - date(2026, 6, 9)).days / 365
        return {
            "payload": {
                "underlying": symbol,
                "calibrations": [
                    {
                        "expiry": expiry,
                        "maturity": maturity_value,
                        "forward": forward,
                    }
                ],
                "surface": [
                    {
                        "expiry": expiry,
                        "maturity": maturity_value,
                        "moneyness": moneyness,
                        "strike": moneyness * forward,
                        "iv": volatility,
                    }
                    for moneyness in (0.7, 1.0, 1.3)
                ],
            }
        }

    result = run_portfolio_risk(
        [
            {
                "portfolio": "Main",
                "book": "US",
                "instrument_id": "SPY-20261218-C-600",
                "quantity": 1,
                "cost_price": 10,
            },
            {
                "portfolio": "Main",
                "book": "CN",
                "instrument_id": cn_option.instrument_id,
                "quantity": 1,
                "cost_price": 0.1,
            },
        ],
        {
            "SPY": {"spot": 600.0, "rate": 0.03, "dividend": 0.01, "volatility": 0.2},
            "510300": {"spot": 4.1, "rate": 0.02, "dividend": 0.02, "volatility": 0.2},
        },
        date(2026, 6, 9),
        [0.0],
        [0.0],
        surfaces={
            "SPY": surface("SPY", "2026-12-18", 600.0, 0.22),
            "510300": surface("510300", "2026-12-23", 4.1, 0.25),
        },
        instruments=instruments,
    )

    assert set(result["totals_by_currency"]) == {"USD", "CNY"}


def test_auto_expand_risk_prepares_surfaces_for_each_underlying(tmp_path: Path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'auto-risk.db'}"))
    client = TestClient(app)
    portfolio = client.post(
        "/api/portfolios/import",
        content=(
            "portfolio,book,instrument_id,quantity,cost_price\n"
            "Main,US,SPY-20261218-C-600,1,12.5\n"
            "Main,CN,510300-20261223-C-4.10,1,0.18\n"
        ),
        headers={"Content-Type": "text/csv"},
    ).json()

    created = client.post(
        "/api/risk-runs",
        json={
            "portfolio_version_id": portfolio["id"],
            "valuation_date": "2026-06-09",
            "surface_policy": "auto_expand",
        },
    )

    assert created.status_code == 202
    result = None
    for _ in range(160):
        result = client.get(f"/api/risk-runs/{created.json()['id']}").json()
        if result["status"] in {"completed", "failed"}:
            break
        sleep(0.05)
    assert result and result["status"] == "completed", result
    assert set(result["surface_references"]) == {"SPY", "510300"}
    assert set(result["totals_by_currency"]) == {"USD", "CNY"}
