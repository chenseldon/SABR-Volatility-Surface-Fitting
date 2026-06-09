from pathlib import Path
from time import sleep

from fastapi.testclient import TestClient

from sabr_platform.api import calibration_service, create_app
from sabr_platform.settings import Settings


def test_calibration_api_completes(tmp_path: Path):
    calibration_service.cache_clear()
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", demo_mode=True)
    app = create_app(settings)
    client = TestClient(app)
    response = client.post(
        "/api/calibrations",
        json={
            "underlying": "SPY",
            "market": "US",
            "source": "snapshot",
            "valuation_date": "2025-05-15",
            "beta": 0.5,
        },
    )
    assert response.status_code == 202
    job_id = response.json()["id"]

    job = None
    for _ in range(50):
        job = client.get(f"/api/calibrations/{job_id}").json()
        if job["status"] in {"completed", "failed"}:
            break
        sleep(0.05)
    assert job["status"] == "completed"
    assert job["result"]["summary"]["converged"]
    report = client.get(f"/api/calibrations/{job_id}/report")
    assert report.status_code == 200
    assert "Calibrated parameters" in report.text


def test_market_mismatch_is_rejected(tmp_path: Path):
    calibration_service.cache_clear()
    app = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", demo_mode=True)
    )
    client = TestClient(app)
    response = client.post(
        "/api/calibrations",
        json={"underlying": "SPY", "market": "CN", "source": "snapshot"},
    )
    assert response.status_code == 422


def test_auth_is_required_outside_demo_mode(tmp_path: Path):
    calibration_service.cache_clear()
    app = create_app(
        Settings(
            database_url=f"sqlite:///{tmp_path / 'secure.db'}",
            demo_mode=False,
            jwt_secret="test-secret-that-is-not-used",
        )
    )
    response = TestClient(app).get("/api/underlyings")
    assert response.status_code == 401


def test_service_home_and_favicon(tmp_path: Path):
    app = create_app(
        Settings(
            database_url=f"sqlite:///{tmp_path / 'home.db'}",
            alpaca_api_key="configured",
            alpaca_api_secret="configured",
        )
    )
    client = TestClient(app)
    home = client.get("/")
    assert home.status_code == 200
    assert "This port serves data, not the React dashboard" in home.text
    assert client.get("/favicon.ico").status_code == 204
    health = client.get("/api/health").json()
    assert health["deployment_mode"] == "local"
    assert health["multi_user_isolation"] is False
    assert health["market_data"]["providers"]["yahoo"]["configured"] is True
    assert health["market_data"]["providers"]["alpaca"]["configured"] is True
    assert health["market_data"]["providers"]["alpaca"]["feed"] == "indicative"


def test_underlying_search_and_portfolio_template(tmp_path: Path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'search.db'}"))
    client = TestClient(app)
    result = client.get("/api/underlyings/search?q=SPY&provider=snapshot")
    assert result.status_code == 200
    assert result.json()[0]["symbol"] == "SPY"
    assert result.json()[0]["provider"] == "snapshot"
    template = client.get("/api/templates/portfolio.csv")
    assert template.status_code == 200
    assert template.text.startswith("portfolio,book,instrument_id,quantity,cost_price")
    assert len(template.text.strip().splitlines()) == 7


def test_non_local_demo_mode_is_rejected(tmp_path: Path):
    try:
        create_app(
            Settings(
                database_url=f"sqlite:///{tmp_path / 'unsafe.db'}",
                environment="production",
                demo_mode=True,
            )
        )
    except RuntimeError as exc:
        assert "local" in str(exc)
    else:
        raise AssertionError("non-local demo mode must fail closed")


def test_local_development_cors(tmp_path: Path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'cors.db'}"))
    response = TestClient(app).options(
        "/api/health",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
