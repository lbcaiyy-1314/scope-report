"""Waveform measurements and human-readable metric formatting."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .models import Waveform


@dataclass(frozen=True, slots=True)
class MetricDef:
    key: str
    label: str
    unit: str
    digits: int


METRICS: dict[str, MetricDef] = {
    "mean_v": MetricDef("mean_v", "平均电压", "V", 3),
    "rms_v": MetricDef("rms_v", "有效值", "V", 3),
    "min_v": MetricDef("min_v", "最小值", "V", 3),
    "max_v": MetricDef("max_v", "最大值", "V", 3),
    "vpp_mv": MetricDef("vpp_mv", "纹波 / 峰峰值", "mV", 1),
    "ac_rms_mv": MetricDef("ac_rms_mv", "交流有效值", "mV", 1),
    "frequency_khz": MetricDef("frequency_khz", "频率", "kHz", 3),
    "period_us": MetricDef("period_us", "周期", "µs", 3),
    "vhigh_v": MetricDef("vhigh_v", "高电平台阶", "V", 3),
    "vlow_v": MetricDef("vlow_v", "低电平台阶", "V", 3),
    "amplitude_v": MetricDef("amplitude_v", "幅度", "V", 3),
    "duty_pct": MetricDef("duty_pct", "占空比", "%", 2),
    "rise_ns": MetricDef("rise_ns", "上升时间 (10–90%)", "ns", 2),
    "fall_ns": MetricDef("fall_ns", "下降时间 (90–10%)", "ns", 2),
    "overshoot_pct": MetricDef("overshoot_pct", "过冲", "%", 2),
    "undershoot_pct": MetricDef("undershoot_pct", "下冲", "%", 2),
}


def format_metric(key: str, value: float | None) -> str:
    """Format a metric value with the unit defined in :data:`METRICS`."""
    if value is None:
        return "—"
    metric = METRICS[key]
    return f"{value:.{metric.digits}f} {metric.unit}"


def format_number(key: str, value: float) -> str:
    """Format a threshold value without a unit."""
    metric = METRICS[key]
    return f"{value:.{metric.digits}f}"


@dataclass(slots=True)
class WaveformAnalysis:
    metrics: dict[str, float]
    analysis_mode: str
    shape: str | None


def _interpolate_crossing(
    time_s: np.ndarray, voltage_v: np.ndarray, index: int, level: float
) -> float:
    """Return the interpolated crossing time between samples ``index`` and ``index+1``."""
    v0 = voltage_v[index]
    v1 = voltage_v[index + 1]
    t0 = time_s[index]
    t1 = time_s[index + 1]
    if v1 == v0:
        return float(t0)
    fraction = (level - v0) / (v1 - v0)
    fraction = min(1.0, max(0.0, float(fraction)))
    return float(t0 + (t1 - t0) * fraction)


def _hysteresis_edges(
    time_s: np.ndarray,
    voltage_v: np.ndarray,
    threshold: float,
    hysteresis: float,
) -> tuple[list[float], list[float]]:
    """Detect rising/falling edges at ``threshold`` while ignoring small noise."""
    rise_times: list[float] = []
    fall_times: list[float] = []
    if voltage_v.size < 2:
        return rise_times, fall_times

    first = float(voltage_v[0])
    if first <= threshold - hysteresis:
        state = "low"
    elif first >= threshold + hysteresis:
        state = "high"
    else:
        state = "unknown"

    for index in range(1, voltage_v.size):
        value = float(voltage_v[index])
        if state == "unknown":
            if value <= threshold - hysteresis:
                state = "low"
            elif value >= threshold + hysteresis:
                state = "high"
            continue

        if state == "low" and value >= threshold + hysteresis:
            # Find the last sample on the low side of the threshold, then interpolate.
            scan = index - 1
            while scan >= 0 and voltage_v[scan] >= threshold:
                scan -= 1
            if scan >= 0:
                rise_times.append(
                    _interpolate_crossing(time_s, voltage_v, scan, threshold)
                )
            state = "high"
        elif state == "high" and value <= threshold - hysteresis:
            scan = index - 1
            while scan >= 0 and voltage_v[scan] <= threshold:
                scan -= 1
            if scan >= 0:
                fall_times.append(
                    _interpolate_crossing(time_s, voltage_v, scan, threshold)
                )
            state = "low"

    return rise_times, fall_times


def _threshold_crossings(
    time_s: np.ndarray,
    voltage_v: np.ndarray,
    level: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Return all interpolated rising and falling crossings of a threshold."""
    above = voltage_v >= level
    if above.size < 2:
        empty = np.empty(0, dtype=float)
        return empty, empty
    rising_indices = np.flatnonzero(~above[:-1] & above[1:])
    falling_indices = np.flatnonzero(above[:-1] & ~above[1:])
    rising = np.fromiter(
        (
            _interpolate_crossing(time_s, voltage_v, int(i), level)
            for i in rising_indices
        ),
        dtype=float,
        count=rising_indices.size,
    )
    falling = np.fromiter(
        (
            _interpolate_crossing(time_s, voltage_v, int(i), level)
            for i in falling_indices
        ),
        dtype=float,
        count=falling_indices.size,
    )
    return rising, falling


def _period_from_edges(
    rise_times: list[float], fall_times: list[float]
) -> float | None:
    """Estimate the period, preferring rising edges when available."""
    for times in (rise_times, fall_times):
        if len(times) >= 2:
                diffs = np.diff(np.asarray(times, dtype=float))
                diffs = diffs[diffs > 0]
                if diffs.size:
                    return float(np.median(diffs))
    return None


def _median_transition_time(
    main_times: np.ndarray,
    helper_times: np.ndarray,
    *,
    kind: str,
    max_dt: float | None,
) -> float | None:
    """Measure 10–90% rise or 90–10% fall times from threshold crossings."""
    if main_times.size == 0 or helper_times.size == 0:
        return None
    if kind == "rise":
        # main_times are high-threshold rising crossings, helper_times are low-threshold rises.
        candidates: list[float] = []
        for t_high in main_times:
            idx = int(np.searchsorted(helper_times, t_high, side="left")) - 1
            if idx < 0:
                continue
            dt = float(t_high - helper_times[idx])
            if dt > 0 and (max_dt is None or dt < max_dt):
                candidates.append(dt)
    else:
        # main_times are low-threshold falling crossings, helper_times are high-threshold falls.
        candidates = []
        for t_low in main_times:
            idx = int(np.searchsorted(helper_times, t_low, side="left")) - 1
            if idx < 0:
                continue
            dt = float(t_low - helper_times[idx])
            if dt > 0 and (max_dt is None or dt < max_dt):
                candidates.append(dt)
    if not candidates:
        return None
    return float(np.median(candidates))


def analyze_waveform(waveform: Waveform, signal_type: str = "auto") -> WaveformAnalysis:
    """Measure voltage and timing metrics for one waveform.

    ``signal_type`` can be ``auto``, ``dc`` or ``periodic``.  ``auto`` classifies
    signals whose peak-to-peak swing is at least 20% of the absolute mean (and at
    least 50 mV) as periodic.  That keeps DC power rails from producing spurious
    frequency measurements while still detecting normal logic and clock signals.
    """
    time_s = waveform.time_s
    voltage = waveform.voltage_v
    vmin = float(np.min(voltage))
    vmax = float(np.max(voltage))
    mean = float(np.mean(voltage))
    rms = float(np.sqrt(np.mean(voltage * voltage)))
    vpp = vmax - vmin
    ac_rms_mv = float(np.std(voltage) * 1000.0)

    metrics: dict[str, float] = {
        "mean_v": mean,
        "rms_v": rms,
        "min_v": vmin,
        "max_v": vmax,
        "vpp_mv": vpp * 1000.0,
        "ac_rms_mv": ac_rms_mv,
    }

    wanted = (signal_type or "auto").lower()
    if wanted not in {"auto", "dc", "periodic"}:
        wanted = "auto"

    if wanted == "dc":
        return WaveformAnalysis(metrics=metrics, analysis_mode="dc", shape=None)

    explicitly_periodic = wanted == "periodic"
    candidate = vpp > max(0.05, 0.2 * abs(mean))
    if not explicitly_periodic and not candidate:
        return WaveformAnalysis(metrics=metrics, analysis_mode="dc", shape=None)

    # Robust plateau levels: percentiles ignore rare overshoot/noise spikes.
    level_low, level_high = np.percentile(voltage, [2.0, 98.0])
    amplitude = float(level_high - level_low)
    if amplitude <= 1e-12:
        if explicitly_periodic:
            return WaveformAnalysis(metrics=metrics, analysis_mode="periodic", shape=None)
        return WaveformAnalysis(metrics=metrics, analysis_mode="dc", shape=None)

    threshold = float((level_high + level_low) / 2.0)
    rise_times, fall_times = _hysteresis_edges(
        time_s, voltage, threshold=threshold, hysteresis=0.25 * amplitude
    )

    if not explicitly_periodic and (len(rise_times) + len(fall_times) < 2):
        return WaveformAnalysis(metrics=metrics, analysis_mode="dc", shape=None)

    period = _period_from_edges(rise_times, fall_times)
    duration = waveform.duration_s

    # Estimate how square-like the waveform is.  A sine has a much smaller
    # fraction of samples near its two plateaus than a clock or PWM signal.
    near_plateau = (voltage <= level_low + 0.10 * amplitude) | (
        voltage >= level_high - 0.10 * amplitude
    )
    plateau_fraction = float(np.mean(near_plateau))
    shape = "square" if plateau_fraction >= 0.60 else "other"

    metrics["vhigh_v"] = float(level_high)
    metrics["vlow_v"] = float(level_low)
    metrics["amplitude_v"] = amplitude

    if period is not None and period > 0:
        metrics["frequency_khz"] = 1.0 / period / 1000.0
        metrics["period_us"] = period * 1e6

    # Duty cycle from rising-to-rising cycles.
    rise_array = np.asarray(rise_times, dtype=float)
    fall_array = np.asarray(fall_times, dtype=float)
    duties: list[float] = []
    if rise_array.size >= 2 and fall_array.size:
        for current, following in zip(rise_array[:-1], rise_array[1:]):
            cycle = following - current
            if cycle <= 0:
                continue
            fall_idx = int(np.searchsorted(fall_array, current, side="right"))
            if fall_idx < fall_array.size and fall_array[fall_idx] < following:
                duty = float((fall_array[fall_idx] - current) / cycle)
                if 0.0 < duty <= 1.0:
                    duties.append(duty)
    if duties:
        metrics["duty_pct"] = float(np.median(duties) * 100.0)

    # Transition times between the 10% and 90% levels.
    low_level = level_low + 0.10 * amplitude
    high_level = level_low + 0.90 * amplitude
    low_rise, low_fall = _threshold_crossings(time_s, voltage, low_level)
    high_rise, high_fall = _threshold_crossings(time_s, voltage, high_level)
    max_transition = 0.8 * period if period is not None and period > 0 else 0.8 * duration
    rise_s = _median_transition_time(
        high_rise,
        low_rise,
        kind="rise",
        max_dt=max_transition,
    )
    fall_s = _median_transition_time(
        low_fall,
        high_fall,
        kind="fall",
        max_dt=max_transition,
    )
    if rise_s is not None:
        metrics["rise_ns"] = rise_s * 1e9
    if fall_s is not None:
        metrics["fall_ns"] = fall_s * 1e9

    metrics["overshoot_pct"] = float(max(0.0, (vmax - level_high) / amplitude * 100.0))
    metrics["undershoot_pct"] = float(max(0.0, (level_low - vmin) / amplitude * 100.0))

    return WaveformAnalysis(metrics=metrics, analysis_mode="periodic", shape=shape)
