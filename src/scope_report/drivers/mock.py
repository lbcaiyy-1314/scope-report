"""Deterministic simulated oscilloscope used by the demo and tests."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..charts import scope_screen_svg
from ..config import ChannelConfig, SimulationConfig
from ..errors import DriverError
from ..metrics import analyze_waveform, format_metric
from ..models import CapturedChannel, InstrumentInfo, Screenshot, Waveform
from .base import ScopeDriver

_ALLOWED_PARAMS = {
    "dc_rail": {
        "mean_v",
        "ripple_mv",
        "ripple_freq_hz",
        "noise_mv",
        "phase_rad",
        "sample_rate_hz",
        "duration_s",
        "samples",
        "seed",
    },
    "square": {
        "low_v",
        "high_v",
        "frequency_hz",
        "duty_cycle",
        "rise_s",
        "fall_s",
        "noise_mv",
        "phase_cycles",
        "sample_rate_hz",
        "duration_s",
        "samples",
        "seed",
    },
    "sine": {
        "offset_v",
        "amplitude_v",
        "frequency_hz",
        "noise_mv",
        "phase_rad",
        "sample_rate_hz",
        "duration_s",
        "samples",
        "seed",
    },
}


def _number(
    params: dict[str, Any],
    key: str,
    where: str,
    *,
    default: float | None = None,
    required: bool = False,
) -> float:
    if key not in params:
        if required:
            raise DriverError(f"{where}.{key} 必填")
        if default is None:
            raise DriverError(f"{where}.{key} 必填")
        return float(default)
    value = params[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DriverError(f"{where}.{key} 必须是数字")
    number = float(value)
    if not math.isfinite(number):
        raise DriverError(f"{where}.{key} 必须是有限数字")
    return number


def _int(
    params: dict[str, Any],
    key: str,
    where: str,
    *,
    default: int,
) -> int:
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DriverError(f"{where}.{key} 必须是数字")
    number = int(value)
    if number != value:
        raise DriverError(f"{where}.{key} 必须是整数")
    return number


def _time_and_samples(params: dict[str, Any], where: str) -> tuple[np.ndarray, float, int]:
    sample_rate = _number(params, "sample_rate_hz", where, default=1_000_000.0)
    if sample_rate <= 0:
        raise DriverError(f"{where}.sample_rate_hz 必须大于 0")
    if "samples" in params and "duration_s" in params:
        raise DriverError(f"{where} 不能同时指定 samples 和 duration_s")
    if "samples" in params:
        samples = _int(params, "samples", where, default=1000)
        if samples < 2:
            raise DriverError(f"{where}.samples 至少为 2")
        duration = samples / sample_rate
    else:
        duration = _number(params, "duration_s", where, default=0.002)
        if duration <= 0:
            raise DriverError(f"{where}.duration_s 必须大于 0")
        samples = max(2, int(round(sample_rate * duration)))
    if samples > 4_000_000:
        raise DriverError(
            f"{where} 生成的采样点数过多 ({samples})，请降低 duration_s 或 sample_rate_hz"
        )
    time_s = (np.arange(samples, dtype=float) - samples / 2.0) / sample_rate
    return time_s, sample_rate, samples


def _noise(rng: np.random.Generator, params: dict[str, Any], where: str, count: int) -> np.ndarray:
    noise_mv = _number(params, "noise_mv", where, default=0.0)
    if noise_mv < 0:
        raise DriverError(f"{where}.noise_mv 不能小于 0")
    if noise_mv == 0:
        return np.zeros(count)
    return rng.normal(0.0, noise_mv / 1000.0, count)


def _generate_dc_rail(params: dict[str, Any], where: str, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, float]:
    time_s, sample_rate, samples = _time_and_samples(params, where)
    mean = _number(params, "mean_v", where, required=True)
    ripple_mv = _number(params, "ripple_mv", where, default=0.0)
    ripple_freq = _number(params, "ripple_freq_hz", where, default=100_000.0)
    phase = _number(params, "phase_rad", where, default=0.0)
    if ripple_mv < 0:
        raise DriverError(f"{where}.ripple_mv 不能小于 0")
    voltage = np.full(samples, mean, dtype=float)
    if ripple_mv > 0:
        voltage += (ripple_mv / 1000.0 / 2.0) * np.sin(
            2.0 * np.pi * ripple_freq * time_s + phase
        )
    voltage += _noise(rng, params, where, samples)
    return time_s, voltage, sample_rate


def _generate_square(params: dict[str, Any], where: str, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, float]:
    time_s, sample_rate, samples = _time_and_samples(params, where)
    low = _number(params, "low_v", where, default=0.0)
    high = _number(params, "high_v", where, default=3.3)
    frequency = _number(params, "frequency_hz", where, required=True)
    duty = _number(params, "duty_cycle", where, required=True)
    rise = _number(params, "rise_s", where, default=0.0)
    fall = _number(params, "fall_s", where, default=0.0)
    phase_cycles = _number(params, "phase_cycles", where, default=0.2)
    if high <= low:
        raise DriverError(f"{where}.high_v 必须大于 low_v")
    if frequency <= 0:
        raise DriverError(f"{where}.frequency_hz 必须大于 0")
    if not 0.0 < duty < 1.0:
        raise DriverError(f"{where}.duty_cycle 必须在 0 和 1 之间")
    if rise < 0 or fall < 0:
        raise DriverError(f"{where}.rise_s / fall_s 不能小于 0")
    period = 1.0 / frequency
    rise_frac = rise / period
    fall_frac = fall / period
    if rise_frac + fall_frac >= 1.0:
        raise DriverError(f"{where}: rise_s + fall_s 必须小于信号周期")
    fall_start = duty + (rise_frac - fall_frac) / 2.0
    fall_end = duty + (rise_frac + fall_frac) / 2.0
    if fall_start <= rise_frac or fall_end >= 1.0:
        raise DriverError(
            f"{where}: rise_s/fall_s 相对于周期过大，无法构成有效方波"
        )

    phase = np.mod(time_s / period + phase_cycles, 1.0)
    amplitude = high - low
    voltage = np.full(samples, low, dtype=float)
    if rise_frac > 0:
        rise_mask = phase < rise_frac
        voltage[rise_mask] = low + amplitude * (phase[rise_mask] / rise_frac)
    high_mask = (phase >= rise_frac) & (phase < fall_start)
    voltage[high_mask] = high
    if fall_frac > 0:
        fall_mask = (phase >= fall_start) & (phase < fall_end)
        voltage[fall_mask] = high - amplitude * (
            (phase[fall_mask] - fall_start) / fall_frac
        )
    voltage += _noise(rng, params, where, samples)
    return time_s, voltage, sample_rate


def _generate_sine(params: dict[str, Any], where: str, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray, float]:
    time_s, sample_rate, samples = _time_and_samples(params, where)
    offset = _number(params, "offset_v", where, default=0.0)
    amplitude = _number(params, "amplitude_v", where, required=True)
    frequency = _number(params, "frequency_hz", where, required=True)
    phase = _number(params, "phase_rad", where, default=0.0)
    if amplitude < 0:
        raise DriverError(f"{where}.amplitude_v 不能小于 0")
    if frequency <= 0:
        raise DriverError(f"{where}.frequency_hz 必须大于 0")
    voltage = offset + amplitude * np.sin(2.0 * np.pi * frequency * time_s + phase)
    voltage += _noise(rng, params, where, samples)
    return time_s, voltage, sample_rate


def generate_simulated_waveform(
    simulation: SimulationConfig,
    *,
    channel_number: int,
    where: str,
) -> Waveform:
    """Create a deterministic waveform from a ``simulation`` config block."""
    kind = simulation.kind
    allowed = _ALLOWED_PARAMS.get(kind)
    if allowed is None:
        raise DriverError(f"{where}: 不支持的模拟类型 {kind!r}")
    unknown = sorted(set(simulation.params) - allowed)
    if unknown:
        raise DriverError(
            f"{where}.simulation 包含未知字段: {', '.join(unknown)}"
        )
    seed = _int(simulation.params, "seed", f"{where}.simulation", default=1000 + channel_number)
    rng = np.random.default_rng(seed)
    if kind == "dc_rail":
        time_s, voltage, sample_rate = _generate_dc_rail(simulation.params, f"{where}.simulation", rng)
    elif kind == "square":
        time_s, voltage, sample_rate = _generate_square(simulation.params, f"{where}.simulation", rng)
    else:
        time_s, voltage, sample_rate = _generate_sine(simulation.params, f"{where}.simulation", rng)
    try:
        return Waveform(time_s, voltage, sample_rate_hz=sample_rate)
    except ValueError as exc:
        raise DriverError(f"{where}: 生成的波形无效: {exc}") from exc


class MockDriver(ScopeDriver):
    """Simulated scope with no hardware dependencies."""

    driver_name = "mock"

    def connect(self) -> InstrumentInfo:
        return InstrumentInfo(
            manufacturer="ScopeReport",
            model="MockScope 4CH",
            serial="SIM-0001",
            firmware="sim-0.1.0",
            resource="mock://local",
            driver="mock",
            idn="SCOPEREPORT,MOCKSCOPE 4CH,SIM-0001,sim-0.1.0",
            simulated=True,
        )

    def _settings(self, channel: ChannelConfig, waveform: Waveform, kind: str) -> dict[str, Any]:
        vpp = float(np.max(waveform.voltage_v) - np.min(waveform.voltage_v))
        timebase = (
            channel.timebase_s_per_div
            or self.config.acquisition.timebase_s_per_div
            or max(waveform.duration_s / 12.0, 1e-9)
        )
        return {
            "vertical_scale_v_per_div": channel.vertical_scale_v_per_div
            or max(vpp / 8.0, 0.01),
            "vertical_offset_v": channel.vertical_offset_v
            if channel.vertical_offset_v is not None
            else float(np.mean(waveform.voltage_v)),
            "coupling": channel.coupling or "DC",
            "probe_ratio": channel.probe_ratio if channel.probe_ratio is not None else 1.0,
            "bandwidth_limit": channel.bandwidth_limit
            if channel.bandwidth_limit is not None
            else False,
            "timebase_s_per_div": timebase,
            "source": f"mock:{kind}",
        }

    def capture_channel(self, channel: ChannelConfig) -> CapturedChannel:
        if channel.simulation is None:
            raise DriverError(
                f"CH{channel.number} 缺少 simulation 配置；mock 驱动每个通道都需要 "
                "simulation.kind（dc_rail / square / sine）"
            )
        where = f"CH{channel.number}"
        waveform = generate_simulated_waveform(
            channel.simulation, channel_number=channel.number, where=where
        )
        settings = self._settings(channel, waveform, channel.simulation.kind)
        screenshot = None
        if self.config.scope.screenshot:
            analysis = analyze_waveform(waveform, channel.signal_type)
            metrics = analysis.metrics
            readouts: list[tuple[str, str]] = [
                ("MEAN", format_metric("mean_v", metrics.get("mean_v"))),
                ("Vpp", format_metric("vpp_mv", metrics.get("vpp_mv"))),
            ]
            if "frequency_khz" in metrics:
                readouts.append(
                    ("FREQ", format_metric("frequency_khz", metrics.get("frequency_khz")))
                )
            if "duty_pct" in metrics:
                readouts.append(("DUTY", format_metric("duty_pct", metrics.get("duty_pct"))))
            elif "ac_rms_mv" in metrics and len(readouts) < 4:
                readouts.append(
                    ("AC RMS", format_metric("ac_rms_mv", metrics.get("ac_rms_mv")))
                )
            svg = scope_screen_svg(
                waveform,
                title=f"CH{channel.number}  {channel.name}",
                subtitle=channel.description or f"{channel.simulation.kind} · simulated",
                color=channel.color,
                readouts=readouts[:4],
                envelope=channel.simulation.kind == "dc_rail",
            )
            screenshot = Screenshot(
                data=svg.encode("utf-8"),
                mime="image/svg+xml",
                simulated=True,
            )
        return CapturedChannel(
            number=channel.number,
            name=channel.name,
            description=channel.description,
            color=channel.color,
            waveform=waveform,
            settings=settings,
            screenshot=screenshot,
        )
