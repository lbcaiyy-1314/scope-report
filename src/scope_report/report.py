"""Render analysis results as self-contained HTML, Markdown and JSON."""

from __future__ import annotations

import base64
import html
import json
import re
from datetime import datetime
from functools import lru_cache
from importlib import resources
from pathlib import Path

from .charts import waveform_svg
from .images import sniff_image_mime
from .metrics import METRICS, format_metric
from .models import AnalysisReport, ChannelReport, CheckResult, Screenshot

STATUS_LABELS = {
    "pass": "通过",
    "warn": "警告",
    "fail": "失败",
    "skip": "跳过",
    "info": "未检查",
}
MD_ICONS = {"pass": "✅", "warn": "⚠️", "fail": "❌", "skip": "⏭️", "info": "ℹ️"}

_MIME_BY_EXTENSION = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/bmp": "bmp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
}
_ALLOWED_MIME = set(_MIME_BY_EXTENSION)


@lru_cache(maxsize=1)
def _css() -> str:
    return (
        resources.files("scope_report")
        .joinpath("resources/report.css")
        .read_text(encoding="utf-8")
    )


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _safe_color(value: str) -> str:
    return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value or "") else "#3b82f6"


def _safe_mime(screenshot: Screenshot) -> str | None:
    if screenshot.mime in _ALLOWED_MIME:
        return screenshot.mime
    guessed = sniff_image_mime(screenshot.data, "application/octet-stream")
    return guessed if guessed in _ALLOWED_MIME else None


def _format_datetime(value: str) -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d %H:%M:%S %z").strip()
    except ValueError:
        return value


def _format_seconds(value: float, *, per_div: bool = False) -> str:
    suffix = "/div" if per_div else ""
    if value >= 1.0:
        return f"{value:.4g} s{suffix}"
    if value >= 1e-3:
        return f"{value * 1e3:.4g} ms{suffix}"
    if value >= 1e-6:
        return f"{value * 1e6:.4g} µs{suffix}"
    return f"{value * 1e9:.4g} ns{suffix}"


def _format_sample_rate(value: float | None) -> str:
    if not value:
        return "—"
    if value >= 1e9:
        return f"{value / 1e9:.4g} GSa/s"
    if value >= 1e6:
        return f"{value / 1e6:.4g} MSa/s"
    if value >= 1e3:
        return f"{value / 1e3:.4g} kSa/s"
    return f"{value:.4g} Sa/s"


def _settings_items(settings: dict[str, object]) -> list[str]:
    items: list[str] = []
    scale = settings.get("vertical_scale_v_per_div")
    if isinstance(scale, (int, float)) and not isinstance(scale, bool):
        items.append(f"{scale:.4g} V/div")
    offset = settings.get("vertical_offset_v")
    if isinstance(offset, (int, float)) and not isinstance(offset, bool):
        items.append(f"偏移 {offset:.4g} V")
    coupling = settings.get("coupling")
    if coupling:
        items.append(f"{coupling} 耦合")
    probe = settings.get("probe_ratio")
    if isinstance(probe, (int, float)) and not isinstance(probe, bool):
        items.append(f"{probe:.4g}× 探头")
    bandwidth = settings.get("bandwidth_limit")
    if isinstance(bandwidth, bool):
        items.append("带宽限制 ON" if bandwidth else "带宽限制 OFF")
    timebase = settings.get("timebase_s_per_div")
    if isinstance(timebase, (int, float)) and not isinstance(timebase, bool):
        items.append(_format_seconds(float(timebase), per_div=True))
    return items


def _mode_text(channel: ChannelReport) -> str:
    mode = "直流 / 电源轨" if channel.analysis_mode == "dc" else "周期信号"
    if channel.analysis_mode == "periodic" and channel.shape == "square":
        mode += " · 方波"
    return mode


def _channel_checks(channel: ChannelReport) -> str:
    if not channel.checks:
        return "无检查项"
    return f"{len(channel.checks)} 项检查"


def _overall_summary(report: AnalysisReport) -> str:
    counts = report.counts()
    if report.overall == "fail":
        return f"{counts['fail']} 项失败，{counts['warn']} 项警告"
    if report.overall == "warn":
        return f"{counts['warn']} 项警告，{counts['pass']} 项通过"
    if report.overall == "pass":
        text = f"{counts['pass']} 项通过"
        if counts["skip"]:
            text += f"，{counts['skip']} 项跳过"
        return text
    if report.overall == "skip":
        return f"{counts['skip']} 项检查无法判定"
    return "未配置检查项"


def _pill(status: str) -> str:
    label = STATUS_LABELS.get(status, status)
    return f'<span class="pill {_esc(status)}">{_esc(label)}</span>'


def _finding_items(report: AnalysisReport) -> list[tuple[ChannelReport, CheckResult]]:
    items: list[tuple[ChannelReport, CheckResult]] = []
    for channel in report.channels:
        for check in channel.checks:
            if check.status in {"fail", "warn"}:
                items.append((channel, check))
    return items


def _skipped_items(report: AnalysisReport) -> list[tuple[ChannelReport, CheckResult]]:
    return [
        (channel, check)
        for channel in report.channels
        for check in channel.checks
        if check.status == "skip"
    ]


def _render_findings_html(report: AnalysisReport) -> str:
    counts = report.counts()
    findings = _finding_items(report)
    skipped = _skipped_items(report)
    parts: list[str] = []

    if findings:
        parts.append('<div class="findings">')
        for channel, check in findings:
            requirement = f" · 判据 {_esc(check.requirement)}" if check.requirement else ""
            parts.append(
                f'<a class="finding {_esc(check.status)}" href="#ch{channel.number}">'
                f'{_pill(check.status)}'
                "<div>"
                f'<div class="finding-title">CH{channel.number} · {_esc(channel.name)}'
                f" / {_esc(check.label)}</div>"
                f'<div class="finding-detail">{_esc(check.message)}{requirement}</div>'
                "</div>"
                "</a>"
            )
        parts.append("</div>")
    else:
        if counts["total"] == 0:
            parts.append(
                '<div class="callout neutral"><span class="mark">i</span>'
                "<div>配置中未设置自动检查项，本报告只展示波形和测量值。</div></div>"
            )
        elif counts["skip"] and counts["pass"] == 0 and counts["fail"] == 0 and counts["warn"] == 0:
            parts.append(
                '<div class="callout warn"><span class="mark">!</span>'
                f"<div>所有 {counts['skip']} 项检查都无法判定，请检查 signal_type 和采集配置。</div></div>"
            )
        elif counts["skip"]:
            parts.append(
                '<div class="callout pass"><span class="mark">✓</span>'
                f"<div>没有超限项；{counts['pass']} 项通过，{counts['skip']} 项因指标不可用而跳过。</div></div>"
            )
        else:
            parts.append(
                '<div class="callout pass"><span class="mark">✓</span>'
                f"<div>全部 {counts['pass']} 项检查通过。</div></div>"
            )

    if skipped:
        parts.append('<details class="skipped"><summary>')
        parts.append(f"查看 {len(skipped)} 项跳过的检查</summary><ul>")
        for channel, check in skipped:
            parts.append(
                f"<li>CH{channel.number} · {_esc(channel.name)} / "
                f"{_esc(check.label)} — {_esc(check.message)}</li>"
            )
        parts.append("</ul></details>")
    return "".join(parts)


def _render_warnings_html(report: AnalysisReport) -> str:
    parts: list[str] = []
    if report.instrument.simulated:
        parts.append(
            '<div class="callout info"><span class="mark">i</span>'
            "<div><b>模拟数据：</b>本报告由 <code>mock</code> 驱动生成，"
            "波形与截屏均为仿真结果，不代表真实设备状态。</div></div>"
        )
    if report.warnings:
        items = "".join(f"<li>{_esc(item)}</li>" for item in report.warnings)
        parts.append(
            '<div class="callout warn"><span class="mark">!</span>'
            f"<div><b>采集提示：</b><ul style=\"margin:4px 0 0;padding-left:18px\">{items}</ul></div></div>"
        )
    return "".join(parts)


def _render_instrument_html(report: AnalysisReport) -> str:
    instrument = report.instrument
    instrument_value = _esc(instrument.display_name)
    if instrument.simulated:
        instrument_value += ' <span class="sim-tag">模拟数据</span>'
    facts: list[tuple[str, str, bool]] = [
        ("设备", _esc(report.meta.device or "—"), False),
        ("操作员", _esc(report.meta.operator or "—"), False),
        ("仪器", instrument_value, False),
        ("序列号", _esc(instrument.serial or "—"), True),
        ("固件", _esc(instrument.firmware or "—"), True),
        ("驱动", _esc(instrument.driver or "—"), True),
        ("连接", _esc(instrument.resource or "—"), True),
        (
            "采集模式",
            _esc(
                {
                    "normal": "normal（屏幕采样）",
                    "raw": "raw（存储深度）",
                }.get(report.capture_mode, report.capture_mode)
            ),
            False,
        ),
        ("采集时间", _format_datetime(report.captured_at), False),
        ("报告生成", _format_datetime(report.generated_at), False),
    ]
    parts = ['<div class="facts">']
    for label, value, mono in facts:
        value_class = ' class="value mono"' if mono else ""
        parts.append(
            f"<div class=\"fact\"><dt>{label}</dt><dd{value_class}>{value}</dd></div>"
        )
    parts.append("</div>")
    if instrument.idn:
        parts.append(
            f'<div class="channel-footer"><span><b>IDN</b> · '
            f"<span class=\"value\">{_esc(instrument.idn)}</span></span></div>"
        )
    return "".join(parts)


def _render_channel_html(channel: ChannelReport) -> str:
    color = _safe_color(channel.color)
    anchor = f"ch{channel.number}"
    checks_metric_keys = {check.metric for check in channel.checks}
    other_metrics = [
        key
        for key in METRICS
        if key in channel.metrics and key not in checks_metric_keys
    ]
    chips = [
        _mode_text(channel),
        _channel_checks(channel),
        f"{channel.waveform.points:,} 点",
        _format_sample_rate(channel.waveform.sample_rate_hz),
        _format_seconds(channel.waveform.duration_s),
    ]
    use_envelope = channel.analysis_mode == "dc" and channel.waveform.points > 2000
    chart = waveform_svg(
        channel.waveform,
        title=f"CH{channel.number} {channel.name}",
        color=color,
        envelope=use_envelope,
    )

    parts = [
        f'<article class="channel card" id="{anchor}" style="--ch:{_esc(color)}">',
        f'<div class="channel-accent" style="background:{_esc(color)}"></div>',
        '<div class="channel-head">',
        "<div>",
        '<div class="channel-title-row">',
        f'<span class="ch-badge">CH{channel.number}</span>'
        f"<h2>{_esc(channel.name)}</h2>",
        "</div>",
    ]
    if channel.description:
        parts.append(f'<p class="channel-desc">{_esc(channel.description)}</p>')
    parts.append('<div class="chip-row">')
    parts.extend(f'<span class="chip">{_esc(chip)}</span>' for chip in chips)
    parts.append("</div></div>")
    parts.append(f'<div>{_pill(channel.verdict)}</div>')
    parts.append("</div>")
    parts.append(
        '<div class="chart-wrap"><div class="chart-inner">'
        + chart
        + "</div></div>"
    )
    if use_envelope:
        parts.append(
            '<div class="chart-caption">带状区域：每个时间切片的最小–最大值；'
            "实线：平均值。</div>"
        )

    if channel.checks:
        parts.append(
            '<div class="subhead">检查结果</div>'
            '<div class="table-wrap"><table class="check-table">'
            "<thead><tr><th>检查项</th><th>实测</th><th>判据</th><th>结果</th></tr></thead>"
            "<tbody>"
        )
        for check in channel.checks:
            formatted = format_metric(check.metric, check.value)
            parts.append(
                f'<tr class="check-row {_esc(check.status)}" title="{_esc(check.message)}">'
                "<td>"
                f'<span class="check-name">{_esc(check.label)}</span>'
                f'<code class="metric-key">{_esc(check.metric)}</code>'
                "</td>"
                f'<td class="value value-cell">{_esc(formatted)}</td>'
                f'<td class="requirement">{_esc(check.requirement)}</td>'
                f"<td>{_pill(check.status)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table></div>")

    if other_metrics:
        parts.append('<div class="subhead">其他测量</div><div class="metric-grid">')
        for key in other_metrics:
            parts.append(
                '<div class="metric-chip">'
                f'<div class="label">{_esc(METRICS[key].label)}</div>'
                f'<span class="value">{_esc(format_metric(key, channel.metrics[key]))}</span>'
                "</div>"
            )
        parts.append("</div>")

    if channel.screenshot is not None:
        mime = _safe_mime(channel.screenshot)
        if mime is not None:
            encoded = base64.b64encode(channel.screenshot.data).decode("ascii")
            simulated_tag = (
                '<span class="tag">模拟</span>' if channel.screenshot_simulated else ""
            )
            parts.append(
                '<details class="screenshot"><summary>示波器截屏'
                f"{simulated_tag}</summary>"
                f'<img src="data:{_esc(mime)};base64,{encoded}" '
                f'alt="CH{channel.number} {_esc(channel.name)} 示波器截屏" loading="lazy">'
                "</details>"
            )

    settings_items = _settings_items(channel.settings)
    raw_files: list[str] = []
    if channel.waveform_file:
        raw_files.append(
            f'<a href="{_esc(channel.waveform_file)}">原始波形 CSV</a>'
        )
    if channel.screenshot_file:
        raw_files.append(
            f'<a href="{_esc(channel.screenshot_file)}">截屏文件</a>'
        )

    if settings_items or raw_files or channel.analysis_mode:
        parts.append('<div class="channel-footer">')
        if settings_items:
            items = "".join(
                f'<span class="item">{_esc(item)}</span>' for item in settings_items
            )
            parts.append(
                f'<div class="settings-line"><span class="k">信号设置</span>{items}</div>'
            )
        else:
            parts.append("<span></span>")
        if raw_files:
            parts.append(
                '<div class="file-links">' + "".join(raw_files) + "</div>"
            )
        parts.append("</div>")

    parts.append("</article>")
    return "".join(parts)


def render_html(report: AnalysisReport) -> str:
    """Render a complete, self-contained HTML report."""
    counts = report.counts()
    status = report.overall if report.overall in STATUS_LABELS else "info"
    status_label = STATUS_LABELS[status]
    summary = _overall_summary(report)
    generated = _format_datetime(report.generated_at)
    document_title = f"{report.meta.title} · Scope Report"

    meta_chips: list[str] = []
    if report.meta.device:
        meta_chips.append(
            f'<span class="meta-chip"><span class="k">设备</span>'
            f"{_esc(report.meta.device)}</span>"
        )
    if report.meta.operator:
        meta_chips.append(
            f'<span class="meta-chip"><span class="k">操作员</span>'
            f"{_esc(report.meta.operator)}</span>"
        )
    meta_chips.append(
        f'<span class="meta-chip"><span class="k">通道</span>{counts["channels"]}</span>'
    )
    if report.instrument.simulated:
        meta_chips.append('<span class="sim-tag">模拟数据</span>')

    nav_parts: list[str] = []
    for channel in report.channels:
        color = _safe_color(channel.color)
        nav_parts.append(
            f'<a class="channel-pill" href="#ch{channel.number}">'
            f'<span class="dot" style="background:{_esc(color)}"></span>'
            f"CH{channel.number}"
            f'<span class="name">{_esc(channel.name)}</span>'
            f'<span class="mini" style="color:{_status_color(channel.verdict)}">'
            f"{_esc(STATUS_LABELS.get(channel.verdict, channel.verdict))}</span></a>"
        )

    brand_svg = (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" '
        'aria-hidden="true"><rect x="2.5" y="4" width="19" height="15" rx="3"/>'
        '<path d="M4.5 14l3-4 2.5 6 3-9 2.5 7 2-3h3"/></svg>'
    )
    notes_html = (
        f'<p class="hero-note">{_esc(report.meta.notes)}</p>'
        if report.meta.notes
        else ""
    )
    counts_html = "".join(
        f'<div class="count"><b>{counts[key]}</b>'
        f"<span>{STATUS_LABELS[key]}</span></div>"
        for key in ("pass", "warn", "fail", "skip")
    )
    nav_html = (
        '<nav class="channel-nav" aria-label="通道导航">' + "".join(nav_parts) + "</nav>"
        if nav_parts
        else ""
    )
    footer_links = []
    for filename, label in (
        ("report.md", "Markdown"),
        ("report.json", "JSON"),
        ("capture.json", "采集原始数据"),
    ):
        footer_links.append(f'<a href="{filename}">{label}</a>')

    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="scope-report {_esc(report.tool_version)}">
<title>{_esc(document_title)}</title>
<style>{_css()}</style>
</head>
<body>
<div class="page">
  <header class="hero">
    <div class="hero-grid">
      <div>
        <div class="eyebrow">
          <span class="brand-mark">{brand_svg}</span>
          <span>Scope Report</span>
          <span>·</span>
          <span>{_esc(generated)}</span>
        </div>
        <h1>{_esc(report.meta.title)}</h1>
        <div class="meta-row">{''.join(meta_chips)}</div>
        {notes_html}
      </div>
      <aside class="verdict-card {status}">
        <div class="verdict-label">总体结论</div>
        <div class="verdict-value">{_esc(status_label)}</div>
        <div class="verdict-sub">{_esc(summary)} · 共 {counts['total']} 项检查</div>
        <div class="counts">{counts_html}</div>
      </aside>
    </div>
    {nav_html}
  </header>

  {_render_warnings_html(report)}

  <section class="section" id="findings">
    <div class="section-head">
      <div>
        <div class="section-kicker">Findings</div>
        <h2 class="section-title">关键发现</h2>
      </div>
      <div class="section-sub">按通道和配置顺序列出警告、失败与跳过项</div>
    </div>
    {_render_findings_html(report)}
  </section>

  <section class="section" id="instrument">
    <div class="section-head">
      <div>
        <div class="section-kicker">Instrument</div>
        <h2 class="section-title">采集信息</h2>
      </div>
    </div>
    <div class="card panel">{_render_instrument_html(report)}</div>
  </section>

  <section class="section" id="channels">
    <div class="section-head">
      <div>
        <div class="section-kicker">Channels</div>
        <h2 class="section-title">通道分析</h2>
      </div>
      <div class="section-sub">波形、测量值与阈值判定</div>
    </div>
    {''.join(_render_channel_html(channel) for channel in report.channels)}
  </section>

  <footer>
    <div>由 scope-report {_esc(report.tool_version)} 生成 · 自动测量基于波形数据计算，判据来自配置文件。</div>
    <div class="footer-links">{''.join(footer_links)}</div>
  </footer>
</div>
</body>
</html>
"""
    return document


def _status_color(status: str) -> str:
    return {
        "pass": "#34d399",
        "warn": "#fbbf24",
        "fail": "#f87171",
        "skip": "#94a3b8",
        "info": "#94a3b8",
    }.get(status, "#94a3b8")


def _md_escape(value: object) -> str:
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ")
    text = text.replace("\\", "\\\\")
    for char in ("|", "*", "_", "`", "[", "]"):
        text = text.replace(char, "\\" + char)
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    return text


def _render_channel_markdown(channel: ChannelReport) -> str:
    lines: list[str] = []
    status_label = STATUS_LABELS.get(channel.verdict, channel.verdict)
    lines.append(
        f"### CH{channel.number} · {_md_escape(channel.name)} — "
        f"{MD_ICONS.get(channel.verdict, 'ℹ️')} {status_label}"
    )
    if channel.description:
        lines.append("")
        lines.append(f"_{_md_escape(channel.description)}_")
    lines.append("")
    meta = [
        _mode_text(channel),
        f"{channel.waveform.points:,} 点",
        _format_sample_rate(channel.waveform.sample_rate_hz),
        _format_seconds(channel.waveform.duration_s),
    ]
    lines.append(" · ".join(meta))
    if channel.checks:
        lines.append("")
        lines.append("| 状态 | 检查项 | 实测 | 判据 |")
        lines.append("| --- | --- | --- | --- |")
        for check in channel.checks:
            lines.append(
                f"| {MD_ICONS.get(check.status, 'ℹ️')} {STATUS_LABELS.get(check.status, check.status)} "
                f"| {_md_escape(check.label)} (`{check.metric}`) "
                f"| {_md_escape(format_metric(check.metric, check.value))} "
                f"| {_md_escape(check.requirement)} |"
            )
    checked = {check.metric for check in channel.checks}
    others = [
        key
        for key in METRICS
        if key in channel.metrics and key not in checked
    ]
    if others:
        lines.append("")
        lines.append("**其他测量**")
        lines.append("")
        lines.extend(
            f"- {METRICS[key].label}: {format_metric(key, channel.metrics[key])}"
            for key in others
        )
    links: list[str] = []
    if channel.waveform_file:
        links.append(f"[原始波形 CSV]({channel.waveform_file})")
    if channel.screenshot_file:
        note = "（模拟）" if channel.screenshot_simulated else ""
        links.append(f"[示波器截屏{note}]({channel.screenshot_file})")
    if links:
        lines.append("")
        lines.append(" · ".join(links))
    settings_items = _settings_items(channel.settings)
    if settings_items:
        lines.append("")
        lines.append(f"信号设置：{_md_escape(' · '.join(settings_items))}")
    return "\n".join(lines)


def render_markdown(report: AnalysisReport) -> str:
    """Render a compact Markdown report suitable for PRs and issue comments."""
    counts = report.counts()
    status_label = STATUS_LABELS.get(report.overall, report.overall)
    status_icon = MD_ICONS.get(report.overall, "ℹ️")
    lines: list[str] = [
        f"# {_md_escape(report.meta.title)}",
        "",
        f"**总体结论：** {status_icon} {status_label} — {_md_escape(_overall_summary(report))}"
        f"（共 {counts['total']} 项检查）",
        "",
        f"- **设备**：{_md_escape(report.meta.device or '—')}",
        f"- **操作员**：{_md_escape(report.meta.operator or '—')}",
        f"- **仪器**：{_md_escape(report.instrument.display_name)}"
        + ("（模拟数据）" if report.instrument.simulated else ""),
        f"- **采集时间**：{_format_datetime(report.captured_at)}",
        f"- **报告生成**：{_format_datetime(report.generated_at)}",
        "- **HTML 报告**：[report.html](report.html)",
    ]
    if report.meta.notes:
        lines.extend(["", f"> {_md_escape(report.meta.notes)}"])
    if report.instrument.simulated:
        lines.extend(
            [
                "",
                "> **模拟数据：** 本报告由 mock 驱动生成，波形和截屏均为仿真结果，不代表真实设备状态。",
            ]
        )
    if report.warnings:
        lines.extend(["", "**采集提示：**"])
        lines.extend(f"- {_md_escape(item)}" for item in report.warnings)

    findings = _finding_items(report)
    lines.extend(["", "## 关键发现", ""])
    if findings:
        for channel, check in findings:
            lines.append(
                f"- {MD_ICONS.get(check.status, 'ℹ️')} **CH{channel.number} "
                f"{_md_escape(channel.name)} · {_md_escape(check.label)}** — "
                f"{_md_escape(check.message)}（判据：{_md_escape(check.requirement)}）"
            )
    elif counts["total"] == 0:
        lines.append("- 配置中未设置自动检查项。")
    elif counts["pass"]:
        lines.append(f"- ✅ 全部 {counts['pass']} 项检查通过。")
    elif counts["skip"]:
        lines.append(f"- ⏭️ {counts['skip']} 项检查无法判定。")
    else:
        lines.append("- 未产生检查结果。")
    skipped = _skipped_items(report)
    if skipped:
        lines.append("")
        lines.append(f"**跳过的检查（{len(skipped)}）**")
        lines.extend(
            f"- CH{channel.number} · {_md_escape(channel.name)} / "
            f"{_md_escape(check.label)} — {_md_escape(check.message)}"
            for channel, check in skipped
        )

    lines.extend(
        [
            "",
            "## 采集信息",
            "",
            "| 项目 | 值 |",
            "| --- | --- |",
            f"| 设备 | {_md_escape(report.meta.device or '—')} |",
            f"| 操作员 | {_md_escape(report.meta.operator or '—')} |",
            f"| 仪器 | {_md_escape(report.instrument.display_name)} |",
            f"| 序列号 | {_md_escape(report.instrument.serial or '—')} |",
            f"| 固件 | {_md_escape(report.instrument.firmware or '—')} |",
            f"| 驱动 | {_md_escape(report.instrument.driver or '—')} |",
            f"| 连接 | {_md_escape(report.instrument.resource or '—')} |",
            f"| 采集模式 | {_md_escape(report.capture_mode)} |",
            f"| 采集时间 | {_format_datetime(report.captured_at)} |",
        ]
    )
    lines.extend(["", "## 通道分析"])
    for channel in report.channels:
        lines.extend(["", _render_channel_markdown(channel)])
    lines.extend(
        [
            "",
            "---",
            "",
            f"由 scope-report {report.tool_version} 生成。自动测量基于波形数据计算，"
            "判据来自配置文件。",
        ]
    )
    return "\n".join(lines) + "\n"


def render_json(report: AnalysisReport) -> str:
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"


def write_report_files(
    report: AnalysisReport, out_dir: str | Path
) -> dict[str, Path]:
    """Write ``report.html``, ``report.md`` and ``report.json`` into ``out_dir``."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "html": out / "report.html",
        "markdown": out / "report.md",
        "json": out / "report.json",
    }
    files["html"].write_text(render_html(report), encoding="utf-8")
    files["markdown"].write_text(render_markdown(report), encoding="utf-8")
    files["json"].write_text(render_json(report), encoding="utf-8")
    return files
