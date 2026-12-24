"""YAML configuration loading and validation."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError
from .metrics import METRICS
from .models import ReportMeta

SCHEMA_VERSION = 1

DRIVER_ALIASES = {
    "rigol_ds1000z": "rigol",
    "rigol-ds1000z": "rigol",
    "rigol_ds1000z_e": "rigol",
    "keysight_infiniivision": "keysight",
    "keysight-infiniivision": "keysight",
    "offline": "csv",
}
DRIVER_CHOICES = ("auto", "mock", "csv", "rigol", "keysight")
SIGNAL_TYPES = ("auto", "dc", "periodic")
ACQUISITION_MODES = ("normal", "raw")
COUPLING_CHOICES = ("DC", "AC", "GND")
SIMULATION_KINDS = ("dc_rail", "square", "sine")

DEFAULT_CHANNEL_COLORS = (
    "#3b82f6",
    "#f59e0b",
    "#10b981",
    "#a855f7",
    "#ef4444",
    "#06b6d4",
)


def _expect_mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where} 必须是 YAML 映射（键: 值）")
    return value


def _reject_unknown(mapping: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ConfigError(f"{where} 包含未知字段: {', '.join(unknown)}")


def _as_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where} 必须是 true 或 false")
    return value


def _as_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} 必须是数字")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"{where} 必须是有限数字")
    return number


def _as_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} 必须是整数")
    return value


def _as_text(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where} 必须是字符串")
    return value.strip()


def _canonical_driver(value: Any) -> str:
    driver = _as_text(value, "scope.driver").lower()
    driver = DRIVER_ALIASES.get(driver, driver)
    if driver not in DRIVER_CHOICES:
        raise ConfigError(
            "scope.driver 必须是 "
            + " / ".join(DRIVER_CHOICES)
            + f"，当前为 {value!r}"
        )
    return driver


def canonical_driver_name(value: Any) -> str:
    """Normalize a driver name or alias (public wrapper for CLI overrides)."""
    return _canonical_driver(value)


@dataclass(slots=True)
class CheckRule:
    metric: str
    min: float | None = None
    max: float | None = None
    warn_min: float | None = None
    warn_max: float | None = None
    label: str | None = None

    def bounds(self) -> dict[str, float | None]:
        return {
            "min": self.min,
            "max": self.max,
            "warn_min": self.warn_min,
            "warn_max": self.warn_max,
        }

    def has_any_bound(self) -> bool:
        return any(
            value is not None
            for value in (self.min, self.max, self.warn_min, self.warn_max)
        )


@dataclass(slots=True)
class SimulationConfig:
    kind: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChannelConfig:
    number: int
    name: str
    description: str = ""
    color: str = DEFAULT_CHANNEL_COLORS[0]
    signal_type: str = "auto"
    probe_ratio: float | None = None
    coupling: str | None = None
    bandwidth_limit: bool | None = None
    vertical_scale_v_per_div: float | None = None
    vertical_offset_v: float | None = None
    timebase_s_per_div: float | None = None
    checks: dict[str, CheckRule] = field(default_factory=dict)
    simulation: SimulationConfig | None = None
    csv_file: str | None = None


@dataclass(slots=True)
class ScopeConfig:
    driver: str = "auto"
    resource: str = ""
    timeout_ms: int = 5000
    screenshot: bool = True
    apply_settings: bool = False
    stop_before_read: bool = True
    reacquire: bool = True
    settle_s: float = 0.2
    resume_after_capture: bool = False


@dataclass(slots=True)
class AcquisitionConfig:
    mode: str = "normal"
    max_points: int = 120_000
    timebase_s_per_div: float | None = None


@dataclass(slots=True)
class AppConfig:
    report: ReportMeta = field(default_factory=ReportMeta)
    scope: ScopeConfig = field(default_factory=ScopeConfig)
    acquisition: AcquisitionConfig = field(default_factory=AcquisitionConfig)
    channels: list[ChannelConfig] = field(default_factory=list)
    schema_version: int = SCHEMA_VERSION
    source_path: str | None = None

    def channel_by_number(self) -> dict[int, ChannelConfig]:
        return {channel.number: channel for channel in self.channels}

    def warnings(self) -> list[str]:
        warnings: list[str] = []
        if self.scope.driver in {"auto", "rigol", "keysight"} and not self.scope.resource:
            warnings.append("scope.resource 为空；运行时请通过配置或 --resource 提供仪器地址")
        if self.scope.driver == "mock":
            missing = [ch.number for ch in self.channels if ch.simulation is None]
            if missing:
                warnings.append(
                    "mock 驱动缺少 simulation 配置: "
                    + ", ".join(f"CH{number}" for number in missing)
                )
        if not any(ch.checks for ch in self.channels):
            warnings.append("所有通道都未配置 checks，报告只包含波形和测量值")
        return warnings


def _parse_check_rule(metric: str, raw_rule: Any, where: str) -> CheckRule:
    if metric not in METRICS:
        known = ", ".join(sorted(METRICS))
        raise ConfigError(f"{where}: 未知指标 {metric!r}。可用指标: {known}")
    rule = _expect_mapping(raw_rule, where)
    _reject_unknown(
        rule,
        {"min", "max", "warn_min", "warn_max", "label"},
        where,
    )

    bounds: dict[str, float | None] = {}
    for key in ("min", "max", "warn_min", "warn_max"):
        if key in rule and rule[key] is not None:
            bounds[key] = _as_number(rule[key], f"{where}.{key}")
        else:
            bounds[key] = None

    label = None
    if "label" in rule and rule["label"] is not None:
        label = _as_text(rule["label"], f"{where}.label")
        if not label:
            raise ConfigError(f"{where}.label 不能为空")

    check = CheckRule(metric=metric, label=label, **bounds)
    if not check.has_any_bound():
        raise ConfigError(f"{where}: 至少需要 min / max / warn_min / warn_max 之一")
    if check.min is not None and check.max is not None and check.min > check.max:
        raise ConfigError(f"{where}: min 不能大于 max")
    if check.warn_min is not None and check.warn_max is not None:
        if check.warn_min > check.warn_max:
            raise ConfigError(f"{where}: warn_min 不能大于 warn_max")
    if check.min is not None and check.warn_min is not None and check.warn_min < check.min:
        raise ConfigError(f"{where}: warn_min 不能小于 min")
    if check.max is not None and check.warn_max is not None and check.warn_max > check.max:
        raise ConfigError(f"{where}: warn_max 不能大于 max")
    if check.min is not None and check.warn_max is not None and check.warn_max < check.min:
        raise ConfigError(f"{where}: warn_max 不能小于 min")
    if check.max is not None and check.warn_min is not None and check.warn_min > check.max:
        raise ConfigError(f"{where}: warn_min 不能大于 max")
    return check


def _parse_channels(raw_channels: Any) -> list[ChannelConfig]:
    if not isinstance(raw_channels, list) or not raw_channels:
        raise ConfigError("channels 必须是非空列表")

    channels: list[ChannelConfig] = []
    seen_numbers: set[int] = set()
    for index, raw_channel in enumerate(raw_channels):
        where = f"channels[{index}]"
        data = _expect_mapping(raw_channel, where)
        _reject_unknown(
            data,
            {
                "number",
                "name",
                "description",
                "color",
                "signal_type",
                "probe_ratio",
                "coupling",
                "bandwidth_limit",
                "vertical_scale_v_per_div",
                "vertical_offset_v",
                "timebase_s_per_div",
                "checks",
                "simulation",
                "csv_file",
            },
            where,
        )
        if "number" not in data:
            raise ConfigError(f"{where}.number 必填")
        number = _as_int(data["number"], f"{where}.number")
        if number < 1:
            raise ConfigError(f"{where}.number 必须大于等于 1")
        if number in seen_numbers:
            raise ConfigError(f"通道号 {number} 重复")
        seen_numbers.add(number)
        where = f"channels[{index}] (CH{number})"

        name = (
            _as_text(data["name"], f"{where}.name")
            if "name" in data
            else f"CH{number}"
        )
        if not name:
            raise ConfigError(f"{where}.name 不能为空")

        color = (
            _as_text(data["color"], f"{where}.color")
            if "color" in data
            else DEFAULT_CHANNEL_COLORS[(number - 1) % len(DEFAULT_CHANNEL_COLORS)]
        )
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ConfigError(f"{where}.color 必须是 #RRGGBB 格式")

        signal_type = (
            _as_text(data["signal_type"], f"{where}.signal_type").lower()
            if "signal_type" in data
            else "auto"
        )
        if signal_type not in SIGNAL_TYPES:
            raise ConfigError(f"{where}.signal_type 必须是 {' / '.join(SIGNAL_TYPES)}")

        probe_ratio = None
        if data.get("probe_ratio") is not None:
            probe_ratio = _as_number(data["probe_ratio"], f"{where}.probe_ratio")
            if probe_ratio <= 0:
                raise ConfigError(f"{where}.probe_ratio 必须大于 0")

        coupling = None
        if data.get("coupling") is not None:
            coupling = _as_text(data["coupling"], f"{where}.coupling").upper()
            if coupling not in COUPLING_CHOICES:
                raise ConfigError(f"{where}.coupling 必须是 {' / '.join(COUPLING_CHOICES)}")

        bandwidth_limit = None
        if data.get("bandwidth_limit") is not None:
            bandwidth_limit = _as_bool(
                data["bandwidth_limit"], f"{where}.bandwidth_limit"
            )

        vertical_scale = None
        if data.get("vertical_scale_v_per_div") is not None:
            vertical_scale = _as_number(
                data["vertical_scale_v_per_div"],
                f"{where}.vertical_scale_v_per_div",
            )
            if vertical_scale <= 0:
                raise ConfigError(f"{where}.vertical_scale_v_per_div 必须大于 0")

        vertical_offset = None
        if data.get("vertical_offset_v") is not None:
            vertical_offset = _as_number(
                data["vertical_offset_v"], f"{where}.vertical_offset_v"
            )

        timebase = None
        if data.get("timebase_s_per_div") is not None:
            timebase = _as_number(
                data["timebase_s_per_div"], f"{where}.timebase_s_per_div"
            )
            if timebase <= 0:
                raise ConfigError(f"{where}.timebase_s_per_div 必须大于 0")

        raw_checks = _expect_mapping(data.get("checks"), f"{where}.checks")
        checks = {
            metric: _parse_check_rule(metric, rule, f"{where}.checks.{metric}")
            for metric, rule in raw_checks.items()
        }

        simulation = None
        if data.get("simulation") is not None:
            sim_data = dict(_expect_mapping(data["simulation"], f"{where}.simulation"))
            if "kind" not in sim_data:
                raise ConfigError(f"{where}.simulation.kind 必填")
            kind = _as_text(sim_data.pop("kind"), f"{where}.simulation.kind")
            if kind not in SIMULATION_KINDS:
                raise ConfigError(
                    f"{where}.simulation.kind 必须是 {' / '.join(SIMULATION_KINDS)}"
                )
            simulation = SimulationConfig(kind=kind, params=sim_data)

        csv_file = None
        if data.get("csv_file") is not None:
            csv_file = _as_text(data["csv_file"], f"{where}.csv_file")
            if not csv_file:
                raise ConfigError(f"{where}.csv_file 不能为空")

        description = (
            _as_text(data["description"], f"{where}.description")
            if "description" in data
            else ""
        )

        channels.append(
            ChannelConfig(
                number=number,
                name=name,
                description=description,
                color=color,
                signal_type=signal_type,
                probe_ratio=probe_ratio,
                coupling=coupling,
                bandwidth_limit=bandwidth_limit,
                vertical_scale_v_per_div=vertical_scale,
                vertical_offset_v=vertical_offset,
                timebase_s_per_div=timebase,
                checks=checks,
                simulation=simulation,
                csv_file=csv_file,
            )
        )
    return sorted(channels, key=lambda channel: channel.number)


def parse_config(raw: Any, *, source_path: str | None = None) -> AppConfig:
    """Parse an already-loaded YAML object into an :class:`AppConfig`."""
    data = _expect_mapping(raw, "配置文件")
    _reject_unknown(
        data,
        {"schema_version", "report", "scope", "acquisition", "channels"},
        "配置文件",
    )

    schema_version = data.get("schema_version", SCHEMA_VERSION)
    if schema_version != SCHEMA_VERSION:
        raise ConfigError(
            f"schema_version 仅支持 {SCHEMA_VERSION}，当前为 {schema_version!r}"
        )

    report_data = _expect_mapping(data.get("report"), "report")
    _reject_unknown(
        report_data, {"title", "device", "operator", "notes"}, "report"
    )
    report = ReportMeta(
        title=(
            _as_text(report_data["title"], "report.title")
            if "title" in report_data
            else "Oscilloscope Status Report"
        ),
        device=_as_text(report_data.get("device", ""), "report.device"),
        operator=_as_text(report_data.get("operator", ""), "report.operator"),
        notes=_as_text(report_data.get("notes", ""), "report.notes"),
    )
    if not report.title:
        raise ConfigError("report.title 不能为空")

    scope_data = _expect_mapping(data.get("scope"), "scope")
    _reject_unknown(
        scope_data,
        {
            "driver",
            "resource",
            "timeout_ms",
            "screenshot",
            "apply_settings",
            "stop_before_read",
            "reacquire",
            "settle_s",
            "resume_after_capture",
        },
        "scope",
    )
    scope = ScopeConfig(
        driver=_canonical_driver(scope_data.get("driver", "auto")),
        resource=_as_text(scope_data.get("resource", ""), "scope.resource"),
        timeout_ms=_as_int(scope_data.get("timeout_ms", 5000), "scope.timeout_ms"),
        screenshot=_as_bool(scope_data.get("screenshot", True), "scope.screenshot"),
        apply_settings=_as_bool(
            scope_data.get("apply_settings", False), "scope.apply_settings"
        ),
        stop_before_read=_as_bool(
            scope_data.get("stop_before_read", True), "scope.stop_before_read"
        ),
        reacquire=_as_bool(scope_data.get("reacquire", True), "scope.reacquire"),
        settle_s=_as_number(scope_data.get("settle_s", 0.2), "scope.settle_s"),
        resume_after_capture=_as_bool(
            scope_data.get("resume_after_capture", False),
            "scope.resume_after_capture",
        ),
    )
    if scope.timeout_ms <= 0:
        raise ConfigError("scope.timeout_ms 必须大于 0")
    if scope.settle_s < 0:
        raise ConfigError("scope.settle_s 不能小于 0")

    acquisition_data = _expect_mapping(data.get("acquisition"), "acquisition")
    _reject_unknown(
        acquisition_data,
        {"mode", "max_points", "timebase_s_per_div"},
        "acquisition",
    )
    acquisition = AcquisitionConfig(
        mode=_as_text(acquisition_data.get("mode", "normal"), "acquisition.mode").lower(),
        max_points=_as_int(
            acquisition_data.get("max_points", 120_000), "acquisition.max_points"
        ),
        timebase_s_per_div=(
            _as_number(
                acquisition_data["timebase_s_per_div"],
                "acquisition.timebase_s_per_div",
            )
            if acquisition_data.get("timebase_s_per_div") is not None
            else None
        ),
    )
    if acquisition.mode not in ACQUISITION_MODES:
        raise ConfigError(
            "acquisition.mode 必须是 " + " / ".join(ACQUISITION_MODES)
        )
    if acquisition.max_points < 0:
        raise ConfigError("acquisition.max_points 不能小于 0")
    if acquisition.max_points == 1:
        raise ConfigError("acquisition.max_points 必须为 0（不限）或至少 2")
    if (
        acquisition.timebase_s_per_div is not None
        and acquisition.timebase_s_per_div <= 0
    ):
        raise ConfigError("acquisition.timebase_s_per_div 必须大于 0")

    channels = _parse_channels(data.get("channels"))
    return AppConfig(
        report=report,
        scope=scope,
        acquisition=acquisition,
        channels=channels,
        schema_version=SCHEMA_VERSION,
        source_path=source_path,
    )


def load_config(path: str | Path) -> AppConfig:
    """Load and validate a YAML configuration file."""
    config_path = Path(path).expanduser()
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {config_path}: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 解析失败 {config_path}: {exc}") from exc
    if raw is None:
        raise ConfigError(f"配置文件为空: {config_path}")
    return parse_config(raw, source_path=str(config_path.resolve()))


def load_builtin_config(name: str) -> AppConfig:
    """Load one of the YAML files bundled with the package."""
    resource = Path(__file__).parent / "resources" / f"{name}.yaml"
    return load_config(resource)
