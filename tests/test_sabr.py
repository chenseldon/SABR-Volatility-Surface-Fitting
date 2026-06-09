import numpy as np

from sabr_platform.sabr import calibrate_expiry, hagan_lognormal_vol


def test_atm_hagan_is_finite():
    result = hagan_lognormal_vol(100.0, np.array([100.0]), 1.0, 0.25, 0.5, -0.2, 0.6)
    assert np.isfinite(result[0])
    assert result[0] > 0


def test_calibration_recovers_synthetic_parameters():
    forward = 100.0
    strikes = np.linspace(70.0, 130.0, 25)
    market = hagan_lognormal_vol(forward, strikes, 0.75, 0.3, 0.5, -0.35, 0.7)
    fit = calibrate_expiry(forward, strikes, market, 0.75, beta=0.5)
    assert fit.success
    assert fit.rmse < 1e-5
    assert abs(fit.alpha - 0.3) < 0.01
    assert abs(fit.rho + 0.35) < 0.02
    assert abs(fit.nu - 0.7) < 0.02


def test_calibration_clips_high_price_atm_initial_guess_to_bounds():
    forward = 1_000.0
    strikes = np.linspace(800.0, 1_200.0, 21)
    market = hagan_lognormal_vol(
        forward,
        strikes,
        0.25,
        8.0,
        0.5,
        -0.25,
        0.7,
    )

    fit = calibrate_expiry(forward, strikes, market, 0.25, beta=0.5)

    assert fit.success
    assert fit.alpha > 5.0
