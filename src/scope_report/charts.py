"""Small dependency-free SVG renderers for waveform charts and mock scope screens."""

from __future__ import annotations

import html
import math

import numpy as np

from .models import Waveform


def _nice_step(span: float, target_count: int = 5) -> float:
    if span <= 0 or not math.isfinite(span):
        return 1.0
    raw = span / max(1, target_count)
    magnitude = 10.0 ** math.floor(math.log10(raw))
    normalized = raw / magnitude
    if normalized <= 1.0:
        step = 1.0
    elif normalized <= 2.0:
        step = 2.0
    elif normalized <= 2.5:
        step = 2.5
    elif normalized <= 5.0:
        step = 5.0
    else:
        step = 10.0
    return step * magnitude


def _ticks(minimum: float, maximum: float, target_count: int = 5) -> tuple[list[float], float]:
    step = _nice_step(maximum - minimum, target_count)
    start = math.floor(minimum / step) * step
    stop = math.ceil(maximum / step) * step
    values: list[float] = []
    value = start
    # Guard against floating point accumulation turning this into an endless loop.
    for _ in range(1000):
        if value > stop + step * 0.5:
            break
        values.append(0.0 if abs(value) < step * 1e-9 else value)
        value += step
    return values, step


def _decimals_for_step(step: float) -> int:
    if step <= 0:
        return 0
    return max(0, int(math.ceil(-math.log10(step)))) if step < 1 else 0


def _time_unit(span_s: float) -> tuple[str, float]:
    if span_s < 1e-6:
        return "ns", 1e9
    if span_s < 1e-3:
        return "µs", 1e6
    if span_s < 1.0:
        return "ms", 1e3
    return "s", 1.0


def _voltage_unit(span_v: float) -> tuple[str, float]:
    if span_v < 0.2:
        return "mV", 1e3
    return "V", 1.0


def _downsample_minmax(
    time_s: np.ndarray,
    voltage_v: np.ndarray,
    max_points: int = 1600,
) -> tuple[np.ndarray, np.ndarray]:
    """Downsample while preserving narrow spikes via per-bucket min/max."""
    count = int(time_s.size)
    if count <= max_points:
        return time_s, voltage_v
    pair_count = max(2, max_points // 2)
    edges = np.linspace(0, count, pair_count + 1).astype(int)
    out_time: list[float] = []
    out_voltage: list[float] = []
    for start, stop in zip(edges[:-1], edges[1:]):
        if stop <= start:
            continue
        segment = voltage_v[start:stop]
        index_min = start + int(np.argmin(segment))
        index_max = start + int(np.argmax(segment))
        for index in sorted({index_min, index_max}):
            out_time.append(float(time_s[index]))
            out_voltage.append(float(voltage_v[index]))
    return np.asarray(out_time, dtype=float), np.asarray(out_voltage, dtype=float)


def _envelope_series(
    time_s: np.ndarray,
    voltage_v: np.ndarray,
    max_buckets: int = 500,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build time/mean/min/max buckets for dense DC-rail waveforms."""
    count = int(time_s.size)
    bucket_count = min(max_buckets, max(2, count // 2))
    edges = np.linspace(0, count, bucket_count + 1).astype(int)
    times: list[float] = []
    lows: list[float] = []
    highs: list[float] = []
    means: list[float] = []
    for start, stop in zip(edges[:-1], edges[1:]):
        if stop <= start:
            continue
        segment = voltage_v[start:stop]
        times.append(float((time_s[start] + time_s[stop - 1]) / 2.0))
        lows.append(float(np.min(segment)))
        highs.append(float(np.max(segment)))
        means.append(float(np.mean(segment)))
    return (
        np.asarray(times, dtype=float),
        np.asarray(lows, dtype=float),
        np.asarray(highs, dtype=float),
        np.asarray(means, dtype=float),
    )


def _xy_path(x: np.ndarray, y: np.ndarray) -> str:
    parts = [f"M{x[0]:.1f} {y[0]:.1f}"]
    for x_value, y_value in zip(x[1:], y[1:]):
        parts.append(f"L{x_value:.1f} {y_value:.1f}")
    return " ".join(parts)


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _plot_geometry(time_s: np.ndarray, voltage_v: np.ndarray) -> dict[str, float]:
    t_min = float(time_s[0])
    t_max = float(time_s[-1])
    v_min = float(np.min(voltage_v))
    v_max = float(np.max(voltage_v))
    v_span = v_max - v_min
    if v_span <= 0:
        v_span = max(1.0, abs(v_max) * 0.1)
        v_min -= v_span / 2.0
        v_max += v_span / 2.0
    else:
        padding = v_span * 0.08
        v_min -= padding
        v_max += padding
    return {
        "t_min": t_min,
        "t_max": t_max,
        "v_min": v_min,
        "v_max": v_max,
    }


def _path_data(
    time_s: np.ndarray,
    voltage_v: np.ndarray,
    *,
    left: float,
    top: float,
    plot_width: float,
    plot_height: float,
    t_min: float,
    t_max: float,
    v_min: float,
    v_max: float,
) -> str:
    display_time, display_voltage = _downsample_minmax(time_s, voltage_v)
    x = left + (display_time - t_min) / (t_max - t_min) * plot_width
    y = top + (v_max - display_voltage) / (v_max - v_min) * plot_height
    parts = [f"M{x[0]:.1f} {y[0]:.1f}"]
    for x_value, y_value in zip(x[1:], y[1:]):
        parts.append(f"L{x_value:.1f} {y_value:.1f}")
    return " ".join(parts)


def _grid_and_axes(
    *,
    width: int,
    height: int,
    left: float,
    top: float,
    plot_width: float,
    plot_height: float,
    t_min: float,
    t_max: float,
    v_min: float,
    v_max: float,
    theme: str,
) -> tuple[list[str], str, str]:
    if theme == "dark":
        grid_color = "#182944"
        axis_color = "#3a4d6d"
        label_color = "#8ca3c4"
        font_family = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    else:
        grid_color = "#e6edf5"
        axis_color = "#cbd5e1"
        label_color = "#64748b"
        font_family = "system-ui, -apple-system, 'Segoe UI', sans-serif"

    time_unit, time_scale = _time_unit(t_max - t_min)
    voltage_unit, voltage_scale = _voltage_unit(v_max - v_min)
    elements: list[str] = []

    x_ticks_display, x_step = _ticks(t_min * time_scale, t_max * time_scale, 6)
    y_ticks_display, y_step = _ticks(v_min * voltage_scale, v_max * voltage_scale, 5)
    x_decimals = _decimals_for_step(x_step)
    y_decimals = _decimals_for_step(y_step)

    for tick in x_ticks_display:
        px = left + (tick / time_scale - t_min) / (t_max - t_min) * plot_width
        if left - 0.1 <= px <= left + plot_width + 0.1:
            elements.append(
                f'<line x1="{px:.1f}" y1="{top:.1f}" x2="{px:.1f}" '
                f'y2="{top + plot_height:.1f}" stroke="{grid_color}" stroke-width="1"/>'
            )
            elements.append(
                f'<text x="{px:.1f}" y="{top + plot_height + 16:.1f}" '
                f'fill="{label_color}" font-size="11" font-family="{font_family}" '
                f'text-anchor="middle">{tick:.{x_decimals}f}</text>'
            )

    for tick in y_ticks_display:
        py = top + (v_max - tick / voltage_scale) / (v_max - v_min) * plot_height
        if top - 0.1 <= py <= top + plot_height + 0.1:
            elements.append(
                f'<line x1="{left:.1f}" y1="{py:.1f}" x2="{left + plot_width:.1f}" '
                f'y2="{py:.1f}" stroke="{grid_color}" stroke-width="1"/>'
            )
            elements.append(
                f'<text x="{left - 8:.1f}" y="{py + 4:.1f}" fill="{label_color}" '
                f'font-size="11" font-family="{font_family}" text-anchor="end">'
                f"{tick:.{y_decimals}f}</text>"
            )

    elements.append(
        f'<rect x="{left:.1f}" y="{top:.1f}" width="{plot_width:.1f}" '
        f'height="{plot_height:.1f}" fill="none" stroke="{axis_color}" stroke-width="1"/>'
    )
    elements.append(
        f'<text x="{left + plot_width / 2:.1f}" y="{height - 8:.1f}" '
        f'fill="{label_color}" font-size="12" font-family="{font_family}" '
        f'text-anchor="middle">时间 ({time_unit})</text>'
    )
    elements.append(
        f'<text x="14" y="{top + plot_height / 2:.1f}" fill="{label_color}" '
        f'font-size="12" font-family="{font_family}" text-anchor="middle" '
        f'transform="rotate(-90 14 {top + plot_height / 2:.1f})">电压 ({voltage_unit})</text>'
    )
    return elements, time_unit, voltage_unit


def waveform_svg(
    waveform: Waveform,
    title: str,
    color: str,
    *,
    width: int = 760,
    height: int = 300,
    envelope: bool = False,
) -> str:
    """Render a self-contained inline SVG plot of a waveform."""
    left, right, top, bottom = 66.0, 18.0, 18.0, 44.0
    plot_width = width - left - right
    plot_height = height - top - bottom
    geometry = _plot_geometry(waveform.time_s, waveform.voltage_v)
    grid, _, _ = _grid_and_axes(
        width=width,
        height=height,
        left=left,
        top=top,
        plot_width=plot_width,
        plot_height=plot_height,
        theme="light",
        **geometry,
    )
    safe_color = _esc(color)
    sequence = ""
    if envelope and waveform.time_s.size > 2000:
        bucket_t, bucket_low, bucket_high, bucket_mean = _envelope_series(
            waveform.time_s, waveform.voltage_v
        )
        x = left + (bucket_t - geometry["t_min"]) / (
            geometry["t_max"] - geometry["t_min"]
        ) * plot_width
        y_high = top + (geometry["v_max"] - bucket_high) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        y_low = top + (geometry["v_max"] - bucket_low) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        y_mean = top + (geometry["v_max"] - bucket_mean) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        upper = _xy_path(x, y_high)
        lower = _xy_path(x[::-1], y_low[::-1]).replace("M", "L", 1)
        mean_path = _xy_path(x, y_mean)
        sequence = (
            f'<path d="{upper} {lower} Z" fill="{safe_color}" fill-opacity="0.16" '
            'stroke="none"/>'
            f'<path d="{mean_path}" fill="none" stroke="{safe_color}" '
            'stroke-width="1.6" stroke-linejoin="round"/>'
        )
    else:
        path = _path_data(
            waveform.time_s,
            waveform.voltage_v,
            left=left,
            top=top,
            plot_width=plot_width,
            plot_height=plot_height,
            **geometry,
        )
        sequence = (
            f'<path d="{path}" fill="none" stroke="{safe_color}" stroke-width="1.6" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
        )

    trigger = ""
    if geometry["t_min"] < 0 < geometry["t_max"]:
        px = left + (0 - geometry["t_min"]) / (
            geometry["t_max"] - geometry["t_min"]
        ) * plot_width
        trigger = (
            f'<line x1="{px:.1f}" y1="{top:.1f}" x2="{px:.1f}" '
            f'y2="{top + plot_height:.1f}" stroke="#cbd5e1" '
            'stroke-width="1" stroke-dasharray="4 4"/>'
        )

    safe_title = _esc(title)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{safe_title}" preserveAspectRatio="xMidYMid meet">'
        f"<title>{safe_title}</title>"
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>'
        + "".join(grid)
        + trigger
        + sequence
        + "</svg>"
    )


def scope_screen_svg(
    waveform: Waveform,
    *,
    title: str,
    subtitle: str,
    color: str,
    readouts: list[tuple[str, str]] | None = None,
    width: int = 800,
    height: int = 480,
    envelope: bool = False,
) -> str:
    """Render a mock oscilloscope screen used by the simulator driver."""
    left, right, top, bottom = 62.0, 24.0, 66.0, 94.0
    plot_width = width - left - right
    plot_height = height - top - bottom
    geometry = _plot_geometry(waveform.time_s, waveform.voltage_v)
    grid, _, _ = _grid_and_axes(
        width=width,
        height=height,
        left=left,
        top=top,
        plot_width=plot_width,
        plot_height=plot_height,
        theme="dark",
        **geometry,
    )
    trace = ""
    if envelope and waveform.time_s.size > 2000:
        bucket_t, bucket_low, bucket_high, bucket_mean = _envelope_series(
            waveform.time_s, waveform.voltage_v
        )
        x = left + (bucket_t - geometry["t_min"]) / (
            geometry["t_max"] - geometry["t_min"]
        ) * plot_width
        y_high = top + (geometry["v_max"] - bucket_high) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        y_low = top + (geometry["v_max"] - bucket_low) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        y_mean = top + (geometry["v_max"] - bucket_mean) / (
            geometry["v_max"] - geometry["v_min"]
        ) * plot_height
        upper = _xy_path(x, y_high)
        lower = _xy_path(x[::-1], y_low[::-1]).replace("M", "L", 1)
        trace = (
            f'<path d="{upper} {lower} Z" fill="{_esc(color)}" fill-opacity="0.24" '
            'stroke="none"/>'
            f'<path d="{_xy_path(x, y_mean)}" fill="none" stroke="{_esc(color)}" '
            'stroke-width="2" stroke-linejoin="round"/>'
        )
    else:
        path = _path_data(
            waveform.time_s,
            waveform.voltage_v,
            left=left,
            top=top,
            plot_width=plot_width,
            plot_height=plot_height,
            **geometry,
        )
        trace = (
            f'<path d="{path}" fill="none" stroke="{_esc(color)}" stroke-width="2.2" '
            'stroke-linejoin="round" stroke-linecap="round" opacity="0.98"/>'
        )
    font = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{_esc(title)}" preserveAspectRatio="xMidYMid meet">',
        f"<title>{_esc(title)}</title>",
        '<defs>'
        '<linearGradient id="scope-bg" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#07101f"/>'
        '<stop offset="1" stop-color="#030811"/>'
        "</linearGradient>"
        "</defs>",
        f'<rect width="{width}" height="{height}" rx="18" fill="url(#scope-bg)"/>',
        f'<rect x="{left:.1f}" y="{top:.1f}" width="{plot_width:.1f}" '
        f'height="{plot_height:.1f}" fill="#050d1a" opacity="0.85"/>',
        "".join(grid),
        # Major division grid lines.
    ]
    for index in range(1, 10):
        px = left + plot_width * index / 10
        parts.append(
            f'<line x1="{px:.1f}" y1="{top:.1f}" x2="{px:.1f}" '
            f'y2="{top + plot_height:.1f}" stroke="#13243d" stroke-width="1"/>'
        )
    for index in range(1, 8):
        py = top + plot_height * index / 8
        parts.append(
            f'<line x1="{left:.1f}" y1="{py:.1f}" x2="{left + plot_width:.1f}" '
            f'y2="{py:.1f}" stroke="#13243d" stroke-width="1"/>'
        )
    parts.extend(
        [
            trace,
            f'<text x="{left:.1f}" y="30" fill="#dbeafe" font-size="17" '
            f'font-family="{font}" font-weight="600">{_esc(title)}</text>',
            f'<text x="{left:.1f}" y="50" fill="#7f96b8" font-size="12" '
            f'font-family="{font}">{_esc(subtitle)}</text>',
            f'<text x="{width - right:.1f}" y="30" fill="#4f6b91" font-size="11" '
            f'font-family="{font}" text-anchor="end">SIMULATED</text>',
        ]
    )
    readouts = readouts or []
    box_width = min(170.0, max(104.0, (width - 2 * left) / max(1, len(readouts))))
    x = left
    y = height - bottom + 18
    for label, value in readouts:
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{box_width - 8:.1f}" height="42" '
            'rx="7" fill="#0c1a2e" stroke="#1c3352" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x + 10:.1f}" y="{y + 15:.1f}" fill="#7892b5" font-size="9" '
            f'font-family="{font}">{_esc(label)}</text>'
        )
        parts.append(
            f'<text x="{x + 10:.1f}" y="{y + 32:.1f}" fill="#dbeafe" font-size="13" '
            f'font-family="{font}">{_esc(value)}</text>'
        )
        x += box_width
    parts.append("</svg>")
    return "".join(parts)
