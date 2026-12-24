"""Turn raw captures into checks and an analysis report."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from . import __version__
from .config import AppConfig, ChannelConfig, CheckRule
from .metrics import METRICS, analyze_waveform, format_metric, format_number
from .models import (
    AnalysisReport,
    CaptureResult,
    ChannelReport,
    CheckResult,
)


def _range_phrase(
    metric: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    prefix: str = "",
) -> str | None:
    unit = METRICS[metric].unit
    if minimum is not None and maximum is not None:
        body = f"{format_number(metric, minimum)} – {format_number(metric, maximum)} {unit}"
    elif minimum is not None:
        body = f"≥ {format_number(metric, minimum)} {unit}"
    elif maximum is not None:
        body = f"≤ {format_number(metric, maximum)} {unit}"
    else:
        return None
    return f"{prefix}{body}".strip()


def _requirement_text(rule: CheckRule) -> str:
    hard = _range_phrase(
        rule.metric, minimum=rule.min, maximum=rule.max
    )
    warning = _range_phrase(
        rule.metric,
        minimum=rule.warn_min,
        maximum=rule.warn_max,
        prefix="建议 ",
    )
    if hard and warning:
        return f"{hard}（{warning}）"
    if hard:
        return hard
    if warning:
        return warning
    return "—"


def evaluate_check(metrics: dict[str, float], rule: CheckRule) -> CheckResult:
    """Evaluate one threshold rule against measured metrics."""
    definition = METRICS[rule.metric]
    label = rule.label or definition.label
    unit = definition.unit
    value = metrics.get(rule.metric)
    requirement = _requirement_text(rule)

    if value is None:
        return CheckResult(
            metric=rule.metric,
            label=label,
            value=None,
            unit=unit,
            status="skip",
            requirement=requirement,
            message="未计算出该指标，无法判定（请检查 signal_type 或采集时长）",
            rule=rule.bounds(),
        )

    value = float(value)
    formatted = format_metric(rule.metric, value)
    status = "pass"
    message = f"实测 {formatted}，符合判据"

    if rule.min is not None and value < rule.min:
        status = "fail"
        message = (
            f"实测 {formatted}，低于下限 {format_metric(rule.metric, rule.min)}"
        )
    elif rule.max is not None and value > rule.max:
        status = "fail"
        message = (
            f"实测 {formatted}，高于上限 {format_metric(rule.metric, rule.max)}"
        )
    else:
        if rule.warn_min is not None and value < rule.warn_min:
            status = "warn"
            message = (
                f"实测 {formatted}，低于建议下限 "
                f"{format_metric(rule.metric, rule.warn_min)}"
            )
        elif rule.warn_max is not None and value > rule.warn_max:
            status = "warn"
            message = (
                f"实测 {formatted}，高于建议上限 "
                f"{format_metric(rule.metric, rule.warn_max)}"
            )

    return CheckResult(
        metric=rule.metric,
        label=label,
        value=value,
        unit=unit,
        status=status,
        requirement=requirement,
        message=message,
        rule=rule.bounds(),
    )


def verdict_from_statuses(statuses: Iterable[str]) -> str:
    present = set(statuses)
    for status in ("fail", "warn", "pass", "skip"):
        if status in present:
            return status
    return "info"


def analyze_capture(capture: CaptureResult, config: AppConfig) -> AnalysisReport:
    """Analyze every captured channel using thresholds from ``config``."""
    if not capture.channels:
        raise ValueError("capture contains no channels")

    channel_configs = config.channel_by_number()
    captured_numbers = {channel.number for channel in capture.channels}
    warnings = list(capture.warnings)
    for channel_cfg in config.channels:
        if channel_cfg.number not in captured_numbers:
            warnings.append(
                f"配置中的 CH{channel_cfg.number} 未出现在采集数据中，已跳过"
            )

    channel_reports: list[ChannelReport] = []
    for channel in sorted(capture.channels, key=lambda item: item.number):
        channel_cfg: ChannelConfig | None = channel_configs.get(channel.number)
        if channel_cfg is None:
            name = channel.name
            description = channel.description
            color = channel.color
            signal_type = "auto"
            rules: list[CheckRule] = []
        else:
            name = channel_cfg.name
            description = channel_cfg.description
            color = channel_cfg.color
            signal_type = channel_cfg.signal_type
            rules = list(channel_cfg.checks.values())

        analysis = analyze_waveform(channel.waveform, signal_type)
        checks = [evaluate_check(analysis.metrics, rule) for rule in rules]
        verdict = verdict_from_statuses(check.status for check in checks)
        screenshot = channel.screenshot
        channel_reports.append(
            ChannelReport(
                number=channel.number,
                name=name,
                description=description,
                color=color,
                waveform=channel.waveform,
                screenshot=screenshot,
                settings=dict(channel.settings),
                metrics=analysis.metrics,
                analysis_mode=analysis.analysis_mode,
                shape=analysis.shape,
                checks=checks,
                verdict=verdict,
                waveform_file=channel.waveform_file,
                screenshot_file=channel.screenshot_file,
                screenshot_simulated=bool(screenshot.simulated) if screenshot else False,
            )
        )

    all_statuses = [
        check.status
        for channel in channel_reports
        for check in channel.checks
    ]
    overall = verdict_from_statuses(all_statuses)
    return AnalysisReport(
        meta=config.report,
        generated_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        instrument=capture.instrument,
        captured_at=capture.captured_at,
        capture_mode=capture.mode,
        channels=channel_reports,
        overall=overall,
        warnings=warnings,
        tool_version=__version__,
    )
