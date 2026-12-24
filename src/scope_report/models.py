"""Core data models shared by drivers, analysis and report rendering."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(slots=True)
class Waveform:
    """A uniformly or non-uniformly sampled voltage waveform."""

    time_s: np.ndarray
    voltage_v: np.ndarray
    sample_rate_hz: float | None = None

    def __post_init__(self) -> None:
        self.time_s = np.asarray(self.time_s, dtype=np.float64).reshape(-1)
        self.voltage_v = np.asarray(self.voltage_v, dtype=np.float64).reshape(-1)
        if self.time_s.size != self.voltage_v.size:
            raise ValueError("time_s and voltage_v must have the same length")
        if self.time_s.size < 2:
            raise ValueError("a waveform needs at least two samples")
        if not np.all(np.isfinite(self.time_s)):
            raise ValueError("time_s contains non-finite values")
        if not np.all(np.isfinite(self.voltage_v)):
            raise ValueError("voltage_v contains non-finite values")
        if np.any(np.diff(self.time_s) <= 0):
            raise ValueError("time_s must be strictly increasing")
        if self.sample_rate_hz is None:
            dt = float(np.median(np.diff(self.time_s)))
            self.sample_rate_hz = 1.0 / dt if dt > 0 else None

    @property
    def points(self) -> int:
        return int(self.time_s.size)

    @property
    def duration_s(self) -> float:
        return float(self.time_s[-1] - self.time_s[0])


@dataclass(slots=True)
class Screenshot:
    """A screen capture returned by an instrument (or by the mock driver)."""

    data: bytes
    mime: str
    simulated: bool = False

    @property
    def extension(self) -> str:
        return {
            "image/png": "png",
            "image/jpeg": "jpg",
            "image/bmp": "bmp",
            "image/gif": "gif",
            "image/svg+xml": "svg",
        }.get(self.mime, "bin")


@dataclass(slots=True)
class InstrumentInfo:
    """Identity and connection information for the acquisition instrument."""

    manufacturer: str = ""
    model: str = ""
    serial: str = ""
    firmware: str = ""
    resource: str = ""
    driver: str = ""
    idn: str = ""
    simulated: bool = False

    @classmethod
    def from_idn(
        cls,
        idn: str,
        *,
        resource: str = "",
        driver: str = "",
        simulated: bool = False,
    ) -> "InstrumentInfo":
        parts = [part.strip() for part in idn.strip().split(",")]
        parts += [""] * max(0, 4 - len(parts))
        return cls(
            manufacturer=parts[0],
            model=parts[1],
            serial=parts[2],
            firmware=parts[3],
            resource=resource,
            driver=driver,
            idn=idn.strip(),
            simulated=simulated,
        )

    @property
    def display_name(self) -> str:
        name = " ".join(part for part in (self.manufacturer, self.model) if part)
        return name or "Unknown instrument"

    def to_dict(self) -> dict[str, Any]:
        return {
            "manufacturer": self.manufacturer,
            "model": self.model,
            "serial": self.serial,
            "firmware": self.firmware,
            "resource": self.resource,
            "driver": self.driver,
            "idn": self.idn,
            "simulated": self.simulated,
        }


@dataclass(slots=True)
class ReportMeta:
    """User-authored report metadata (also used as the report config section)."""

    title: str = "Oscilloscope Status Report"
    device: str = ""
    operator: str = ""
    notes: str = ""


@dataclass(slots=True)
class CapturedChannel:
    """One channel captured from an instrument before analysis."""

    number: int
    name: str
    description: str
    color: str
    waveform: Waveform
    settings: dict[str, Any] = field(default_factory=dict)
    screenshot: Screenshot | None = None
    waveform_file: str | None = None
    screenshot_file: str | None = None


@dataclass(slots=True)
class CaptureResult:
    """Raw acquisition bundle."""

    instrument: InstrumentInfo
    channels: list[CapturedChannel]
    captured_at: str
    mode: str = "normal"
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CheckResult:
    """Result of one threshold check against one measured metric."""

    metric: str
    label: str
    value: float | None
    unit: str
    status: str
    requirement: str
    message: str
    rule: dict[str, float | None] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "label": self.label,
            "value": self.value,
            "unit": self.unit,
            "status": self.status,
            "requirement": self.requirement,
            "message": self.message,
            "rule": self.rule,
        }


@dataclass(slots=True)
class ChannelReport:
    """A captured channel together with its measured metrics and verdict."""

    number: int
    name: str
    description: str
    color: str
    waveform: Waveform
    screenshot: Screenshot | None
    settings: dict[str, Any]
    metrics: dict[str, float]
    analysis_mode: str
    shape: str | None
    checks: list[CheckResult]
    verdict: str
    waveform_file: str | None = None
    screenshot_file: str | None = None
    screenshot_simulated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "name": self.name,
            "description": self.description,
            "color": self.color,
            "verdict": self.verdict,
            "analysis_mode": self.analysis_mode,
            "shape": self.shape,
            "metrics": self.metrics,
            "checks": [check.to_dict() for check in self.checks],
            "waveform": {
                "points": self.waveform.points,
                "duration_s": self.waveform.duration_s,
                "sample_rate_hz": self.waveform.sample_rate_hz,
                "min_v": float(np.min(self.waveform.voltage_v)),
                "max_v": float(np.max(self.waveform.voltage_v)),
            },
            "settings": self.settings,
            "files": {
                "waveform": self.waveform_file,
                "screenshot": self.screenshot_file,
            },
            "screenshot_simulated": self.screenshot_simulated,
        }


@dataclass(slots=True)
class AnalysisReport:
    """Complete analysis result that can be rendered to HTML/Markdown/JSON."""

    meta: ReportMeta
    generated_at: str
    instrument: InstrumentInfo
    captured_at: str
    capture_mode: str
    channels: list[ChannelReport]
    overall: str
    warnings: list[str]
    tool_version: str

    def counts(self) -> dict[str, int]:
        counts = {"pass": 0, "warn": 0, "fail": 0, "skip": 0}
        for channel in self.channels:
            for check in channel.checks:
                if check.status in counts:
                    counts[check.status] += 1
        counts["total"] = sum(counts.values())
        counts["channels"] = len(self.channels)
        return counts

    def to_dict(self) -> dict[str, Any]:
        counts = self.counts()
        return {
            "schema_version": 1,
            "generated_at": self.generated_at,
            "tool": {"name": "scope-report", "version": self.tool_version},
            "report": {
                "title": self.meta.title,
                "device": self.meta.device,
                "operator": self.meta.operator,
                "notes": self.meta.notes,
            },
            "instrument": self.instrument.to_dict(),
            "capture": {
                "captured_at": self.captured_at,
                "mode": self.capture_mode,
            },
            "overall": self.overall,
            "summary": {
                "channels": counts["channels"],
                "checks": counts["total"],
                "pass": counts["pass"],
                "warn": counts["warn"],
                "fail": counts["fail"],
                "skip": counts["skip"],
            },
            "warnings": self.warnings,
            "channels": [channel.to_dict() for channel in self.channels],
        }
