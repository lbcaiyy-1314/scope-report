from __future__ import annotations

import pytest

from scope_report.analysis import (
    analyze_capture,
    evaluate_check,
    verdict_from_statuses,
)
from scope_report.config import (
    CheckRule,
    SimulationConfig,
    parse_config,
)
from scope_report.drivers.mock import generate_simulated_waveform
from scope_report.models import CapturedChannel, CaptureResult, InstrumentInfo


def _check(rule: CheckRule, value: float | None = 3.3):
    return evaluate_check({"mean_v": value} if value is not None else {}, rule)


def test_check_pass_fail_warn_and_bounds() -> None:
    rule = CheckRule(metric="mean_v", min=3.2, max=3.4, label="3.3 V rail")
    passed = _check(rule, 3.3)
    assert passed.status == "pass"
    assert passed.label == "3.3 V rail"
    assert passed.value == pytest.approx(3.3)
    assert passed.unit == "V"
    assert passed.requirement == "3.200 – 3.400 V"
    assert "符合判据" in passed.message

    assert _check(rule, 3.2).status == "pass"
    assert _check(rule, 3.4).status == "pass"

    low_fail = _check(rule, 3.1)
    assert low_fail.status == "fail"
    assert "低于下限" in low_fail.message
    high_fail = _check(rule, 3.5)
    assert high_fail.status == "fail"
    assert "高于上限" in high_fail.message


def test_warning_thresholds_and_requirement_text() -> None:
    rule = CheckRule(metric="vpp_mv", max=200, warn_max=150)
    warning = evaluate_check({"vpp_mv": 175}, rule)
    assert warning.status == "warn"
    assert warning.requirement == "≤ 200.0 mV（建议 ≤ 150.0 mV）"
    assert "高于建议上限" in warning.message
    assert evaluate_check({"vpp_mv": 150}, rule).status == "pass"
    assert evaluate_check({"vpp_mv": 201}, rule).status == "fail"

    lower_warn = evaluate_check(
        {"mean_v": 3.25},
        CheckRule(metric="mean_v", min=3.2, max=3.4, warn_min=3.3),
    )
    assert lower_warn.status == "warn"
    assert "低于建议下限" in lower_warn.message

    only_warn = evaluate_check(
        {"vpp_mv": 160},
        CheckRule(metric="vpp_mv", warn_max=150),
    )
    assert only_warn.status == "warn"
    assert only_warn.requirement == "建议 ≤ 150.0 mV"


def test_missing_metric_is_skipped() -> None:
    rule = CheckRule(metric="frequency_khz", min=980, max=1020)
    skipped = evaluate_check({}, rule)
    assert skipped.status == "skip"
    assert skipped.value is None
    assert "无法判定" in skipped.message
    assert skipped.unit == "kHz"
    assert skipped.requirement == "980.000 – 1020.000 kHz"


def test_verdict_priority() -> None:
    assert verdict_from_statuses(["skip", "pass"]) == "pass"
    assert verdict_from_statuses(["pass", "warn"]) == "warn"
    assert verdict_from_statuses(["warn", "fail", "pass"]) == "fail"
    assert verdict_from_statuses(["skip"]) == "skip"
    assert verdict_from_statuses([]) == "info"


def _dc_channel(signal_type: str = "dc") -> CapturedChannel:
    simulation = SimulationConfig(
        "dc_rail",
        {
            "mean_v": 3.3,
            "ripple_mv": 20,
            "noise_mv": 0,
            "sample_rate_hz": 100_000,
            "duration_s": 0.01,
            "seed": 1,
        },
    )
    waveform = generate_simulated_waveform(
        simulation, channel_number=1, where="CH1"
    )
    return CapturedChannel(
        number=1,
        name="3V3",
        description="rail",
        color="#3b82f6",
        waveform=waveform,
        settings={"source": "test"},
    )


def test_analyze_capture_builds_report_and_warns_for_missing_channels() -> None:
    config = parse_config(
        {
            "report": {"title": "Test Report", "device": "Board"},
            "scope": {"driver": "mock"},
            "acquisition": {"mode": "normal"},
            "channels": [
                {
                    "number": 1,
                    "name": "3V3",
                    "signal_type": "dc",
                    "checks": {
                        "mean_v": {"min": 3.2, "max": 3.4},
                        "vpp_mv": {"max": 60},
                    },
                },
                {
                    "number": 2,
                    "name": "NotCaptured",
                    "checks": {"mean_v": {"min": 0}},
                },
            ],
        }
    )
    capture = CaptureResult(
        instrument=InstrumentInfo(manufacturer="Test", model="Fake", driver="mock"),
        channels=[_dc_channel()],
        captured_at="2026-01-01T00:00:00+00:00",
        mode="normal",
        warnings=["a capture warning"],
    )
    report = analyze_capture(capture, config)
    assert report.overall == "pass"
    assert report.meta.title == "Test Report"
    assert report.channels[0].verdict == "pass"
    assert report.channels[0].analysis_mode == "dc"
    assert len(report.channels[0].checks) == 2
    assert any("CH2" in warning for warning in report.warnings)
    assert any("a capture warning" in warning for warning in report.warnings)
    assert report.counts()["pass"] == 2
    data = report.to_dict()
    assert data["overall"] == "pass"
    assert data["summary"]["checks"] == 2


def test_analyze_capture_all_skipped() -> None:
    config = parse_config(
        {
            "report": {"title": "Skipped"},
            "scope": {"driver": "mock"},
            "channels": [
                {
                    "number": 1,
                    "name": "3V3",
                    "signal_type": "dc",
                    "checks": {"frequency_khz": {"min": 1}},
                }
            ],
        }
    )
    report = analyze_capture(
        CaptureResult(
            instrument=InstrumentInfo(),
            channels=[_dc_channel()],
            captured_at="2026-01-01T00:00:00+00:00",
        ),
        config,
    )
    assert report.overall == "skip"
    assert report.counts()["skip"] == 1
