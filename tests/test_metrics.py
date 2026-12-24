from __future__ import annotations

import numpy as np
import pytest

from scope_report.config import SimulationConfig
from scope_report.drivers.mock import generate_simulated_waveform
from scope_report.metrics import METRICS, analyze_waveform, format_metric, format_number
from scope_report.models import Waveform


def _waveform(simulation: SimulationConfig, channel: int = 1) -> Waveform:
    return generate_simulated_waveform(
        simulation, channel_number=channel, where=f"CH{channel}"
    )


def test_dc_rail_auto_is_dc_and_measures_ripple() -> None:
    simulation = SimulationConfig(
        "dc_rail",
        {
            "mean_v": 3.3,
            "ripple_mv": 50,
            "ripple_freq_hz": 100_000,
            "noise_mv": 0,
            "sample_rate_hz": 1_000_000,
            "duration_s": 0.005,
            "seed": 1,
        },
    )
    analysis = analyze_waveform(_waveform(simulation), "auto")
    assert analysis.analysis_mode == "dc"
    assert analysis.shape is None
    assert analysis.metrics["mean_v"] == pytest.approx(3.3, abs=1e-6)
    # The discrete sample grid may miss the exact sine peaks by a few percent.
    assert analysis.metrics["vpp_mv"] == pytest.approx(50.0, abs=3.0)
    assert analysis.metrics["ac_rms_mv"] == pytest.approx(17.68, abs=0.15)
    assert "frequency_khz" not in analysis.metrics
    assert "duty_pct" not in analysis.metrics


def test_square_clock_measurements() -> None:
    simulation = SimulationConfig(
        "square",
        {
            "low_v": 0.02,
            "high_v": 3.3,
            "frequency_hz": 1_000_000,
            "duty_cycle": 0.5,
            "rise_s": 5e-9,
            "fall_s": 5e-9,
            "noise_mv": 0,
            "sample_rate_hz": 500_000_000,
            "duration_s": 12e-6,
            "seed": 7,
        },
    )
    analysis = analyze_waveform(_waveform(simulation), "auto")
    assert analysis.analysis_mode == "periodic"
    assert analysis.shape == "square"
    metrics = analysis.metrics
    assert metrics["frequency_khz"] == pytest.approx(1000.0, rel=0.002)
    assert metrics["period_us"] == pytest.approx(1.0, rel=0.002)
    assert metrics["duty_pct"] == pytest.approx(50.0, abs=0.1)
    assert metrics["vhigh_v"] == pytest.approx(3.3, abs=0.01)
    assert metrics["vlow_v"] == pytest.approx(0.02, abs=0.01)
    # 10–90% of a linear 5 ns edge is nominally 4 ns.
    # Rise/fall timing is limited by the 500 MSa/s sample grid.
    assert metrics["rise_ns"] == pytest.approx(4.0, rel=0.15)
    assert metrics["fall_ns"] == pytest.approx(4.0, rel=0.15)
    assert metrics["overshoot_pct"] == pytest.approx(0.0, abs=0.2)


def test_pwm_duty_cycle_measurement() -> None:
    simulation = SimulationConfig(
        "square",
        {
            "low_v": 0.08,
            "high_v": 3.3,
            "frequency_hz": 25_000,
            "duty_cycle": 0.62,
            "rise_s": 200e-9,
            "fall_s": 150e-9,
            "noise_mv": 0,
            "sample_rate_hz": 20_000_000,
            "duration_s": 0.0012,
            "seed": 9,
        },
    )
    analysis = analyze_waveform(_waveform(simulation), "periodic")
    assert analysis.shape == "square"
    assert analysis.metrics["frequency_khz"] == pytest.approx(25.0, rel=0.005)
    assert analysis.metrics["duty_pct"] == pytest.approx(62.0, abs=0.2)
    assert analysis.metrics["rise_ns"] == pytest.approx(160.0, rel=0.15)
    assert analysis.metrics["fall_ns"] == pytest.approx(120.0, abs=30.0)


def test_sine_is_periodic_but_not_square() -> None:
    simulation = SimulationConfig(
        "sine",
        {
            "offset_v": 0.0,
            "amplitude_v": 1.0,
            "frequency_hz": 10_000,
            "noise_mv": 0,
            "sample_rate_hz": 1_000_000,
            "duration_s": 0.002,
            "seed": 11,
        },
    )
    analysis = analyze_waveform(_waveform(simulation), "auto")
    assert analysis.analysis_mode == "periodic"
    assert analysis.shape == "other"
    assert analysis.metrics["frequency_khz"] == pytest.approx(10.0, rel=0.01)
    assert analysis.metrics["vpp_mv"] == pytest.approx(2000.0, abs=1.0)


def test_constant_waveform_has_no_timing_metrics() -> None:
    time_s = np.linspace(0.0, 1e-3, 100)
    waveform = Waveform(time_s, np.full(100, 1.8))
    dc = analyze_waveform(waveform, "auto")
    assert dc.analysis_mode == "dc"
    assert "frequency_khz" not in dc.metrics
    forced = analyze_waveform(waveform, "periodic")
    assert forced.analysis_mode == "periodic"
    assert "frequency_khz" not in forced.metrics
    assert forced.shape is None


def test_explicit_dc_suppresses_timing_checks() -> None:
    simulation = SimulationConfig(
        "square",
        {
            "low_v": 0.0,
            "high_v": 3.3,
            "frequency_hz": 100_000,
            "duty_cycle": 0.5,
            "noise_mv": 0,
            "sample_rate_hz": 10_000_000,
            "duration_s": 0.0005,
            "seed": 3,
        },
    )
    analysis = analyze_waveform(_waveform(simulation), "dc")
    assert analysis.analysis_mode == "dc"
    assert "frequency_khz" not in analysis.metrics
    assert analysis.metrics["mean_v"] == pytest.approx(1.65, abs=0.05)


def test_metric_formatting() -> None:
    assert format_metric("mean_v", 3.3) == "3.300 V"
    assert format_metric("vpp_mv", 66.547) == "66.5 mV"
    assert format_metric("frequency_khz", 1000.0014) == "1000.001 kHz"
    assert format_metric("mean_v", None) == "—"
    assert format_number("vpp_mv", 120) == "120.0"
    assert set(METRICS) >= {
        "mean_v",
        "vpp_mv",
        "frequency_khz",
        "duty_pct",
        "rise_ns",
        "fall_ns",
    }
