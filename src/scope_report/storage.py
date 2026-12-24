"""Save and load acquisition bundles (JSON metadata + CSV waveforms + screenshots)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from . import __version__
from .csv_io import read_waveform_csv, write_waveform_csv
from .errors import DataError
from .images import sniff_image_mime
from .models import (
    CapturedChannel,
    CaptureResult,
    InstrumentInfo,
    Screenshot,
)

CAPTURE_FILENAME = "capture.json"


def _safe_relative(base: Path, relative: str, *, what: str) -> Path:
    path = Path(relative)
    if path.is_absolute():
        raise DataError(f"{what} 路径必须是相对路径: {relative!r}")
    candidate = (base / path).resolve()
    base_resolved = base.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise DataError(f"{what} 路径越出采集目录: {relative!r}") from exc
    return candidate


def save_capture_bundle(capture: CaptureResult, out_dir: str | Path) -> Path:
    """Write raw captures under ``out_dir`` and return the capture.json path."""
    out = Path(out_dir)
    waveforms_dir = out / "waveforms"
    screenshots_dir = out / "screenshots"
    waveforms_dir.mkdir(parents=True, exist_ok=True)
    screenshots_dir.mkdir(parents=True, exist_ok=True)

    channels_payload: list[dict[str, Any]] = []
    for channel in capture.channels:
        waveform_rel = f"waveforms/ch{channel.number}.csv"
        write_waveform_csv(channel.waveform, out / waveform_rel)
        channel.waveform_file = waveform_rel

        screenshot_payload: dict[str, Any] = {}
        if channel.screenshot is not None:
            ext = channel.screenshot.extension
            screenshot_rel = f"screenshots/ch{channel.number}.{ext}"
            (out / screenshot_rel).write_bytes(channel.screenshot.data)
            channel.screenshot_file = screenshot_rel
            screenshot_payload = {
                "path": screenshot_rel,
                "mime": channel.screenshot.mime,
                "simulated": channel.screenshot.simulated,
            }
        else:
            channel.screenshot_file = None

        channels_payload.append(
            {
                "number": channel.number,
                "name": channel.name,
                "description": channel.description,
                "color": channel.color,
                "settings": channel.settings,
                "waveform_path": waveform_rel,
                "waveform_points": channel.waveform.points,
                "duration_s": channel.waveform.duration_s,
                "sample_rate_hz": channel.waveform.sample_rate_hz,
                "screenshot": screenshot_payload or None,
            }
        )

    payload = {
        "schema_version": 1,
        "tool": {"name": "scope-report", "version": __version__},
        "captured_at": capture.captured_at,
        "mode": capture.mode,
        "instrument": capture.instrument.to_dict(),
        "warnings": list(capture.warnings),
        "channels": channels_payload,
    }
    capture_path = out / CAPTURE_FILENAME
    capture_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return capture_path


def _instrument_from_dict(data: Any) -> InstrumentInfo:
    if not isinstance(data, dict):
        raise DataError("capture.json 缺少 instrument 对象")
    try:
        return InstrumentInfo(
            manufacturer=str(data.get("manufacturer", "")),
            model=str(data.get("model", "")),
            serial=str(data.get("serial", "")),
            firmware=str(data.get("firmware", "")),
            resource=str(data.get("resource", "")),
            driver=str(data.get("driver", "")),
            idn=str(data.get("idn", "")),
            simulated=bool(data.get("simulated", False)),
        )
    except (TypeError, ValueError) as exc:
        raise DataError(f"capture.json 中 instrument 无效: {exc}") from exc


def load_capture_dir(path: str | Path) -> CaptureResult:
    """Load a capture bundle previously written by :func:`save_capture_bundle`."""
    base = Path(path).expanduser().resolve()
    capture_path = base / CAPTURE_FILENAME
    if not capture_path.is_file():
        raise DataError(f"找不到采集文件: {capture_path}")
    try:
        payload = json.loads(capture_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError(f"无法读取采集文件 {capture_path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise DataError(f"采集文件格式无效: {capture_path}")
    if payload.get("schema_version") != 1:
        raise DataError(
            f"不支持的 capture schema_version: {payload.get('schema_version')!r}"
        )
    channels_payload = payload.get("channels")
    if not isinstance(channels_payload, list) or not channels_payload:
        raise DataError("capture.json 中没有 channels")

    captured_at = payload.get("captured_at")
    if not isinstance(captured_at, str):
        raise DataError("capture.json 缺少 captured_at")
    mode = str(payload.get("mode", "normal"))
    warnings = [str(item) for item in payload.get("warnings", [])]

    channels: list[CapturedChannel] = []
    for index, channel_data in enumerate(channels_payload):
        if not isinstance(channel_data, dict):
            raise DataError(f"capture.json channels[{index}] 格式无效")
        try:
            number = int(channel_data["number"])
            name = str(channel_data.get("name", f"CH{number}"))
            description = str(channel_data.get("description", ""))
            color = str(channel_data.get("color", "#3b82f6"))
            waveform_rel = str(channel_data["waveform_path"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DataError(f"capture.json channels[{index}] 缺少字段: {exc}") from exc

        waveform_path = _safe_relative(base, waveform_rel, what="waveform")
        if not waveform_path.is_file():
            raise DataError(f"找不到波形文件: {waveform_path}")
        waveform = read_waveform_csv(waveform_path)

        screenshot = None
        screenshot_file = None
        screenshot_data = channel_data.get("screenshot")
        if screenshot_data:
            if not isinstance(screenshot_data, dict) or "path" not in screenshot_data:
                raise DataError(f"capture.json CH{number} 的 screenshot 格式无效")
            screenshot_rel = str(screenshot_data["path"])
            screenshot_path = _safe_relative(base, screenshot_rel, what="screenshot")
            if not screenshot_path.is_file():
                raise DataError(f"找不到截屏文件: {screenshot_path}")
            image_bytes = screenshot_path.read_bytes()
            mime = str(
                screenshot_data.get("mime")
                or sniff_image_mime(image_bytes, "application/octet-stream")
            )
            screenshot = Screenshot(
                data=image_bytes,
                mime=mime,
                simulated=bool(screenshot_data.get("simulated", False)),
            )
            screenshot_file = screenshot_rel

        settings = channel_data.get("settings")
        if not isinstance(settings, dict):
            settings = {}
        channels.append(
            CapturedChannel(
                number=number,
                name=name,
                description=description,
                color=color,
                waveform=waveform,
                settings=settings,
                screenshot=screenshot,
                waveform_file=waveform_rel,
                screenshot_file=screenshot_file,
            )
        )
    channels.sort(key=lambda channel: channel.number)
    return CaptureResult(
        instrument=_instrument_from_dict(payload.get("instrument")),
        channels=channels,
        captured_at=captured_at,
        mode=mode,
        warnings=warnings,
    )


def copy_capture_bundle(input_dir: str | Path, output_dir: str | Path) -> None:
    """Copy the raw capture files (not reports) to another directory."""
    source_base = Path(input_dir).expanduser().resolve()
    target_base = Path(output_dir).expanduser().resolve()
    if source_base == target_base:
        return
    capture_path = source_base / CAPTURE_FILENAME
    if not capture_path.is_file():
        raise DataError(f"找不到采集文件: {capture_path}")
    try:
        payload = json.loads(capture_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError(f"无法读取采集文件 {capture_path}: {exc}") from exc

    target_base.mkdir(parents=True, exist_ok=True)
    shutil.copy2(capture_path, target_base / CAPTURE_FILENAME)
    for channel_data in payload.get("channels", []):
        if not isinstance(channel_data, dict):
            continue
        relative_paths = [channel_data.get("waveform_path")]
        screenshot = channel_data.get("screenshot")
        if isinstance(screenshot, dict):
            relative_paths.append(screenshot.get("path"))
        for relative in relative_paths:
            if not isinstance(relative, str) or not relative:
                continue
            source = _safe_relative(source_base, relative, what="capture")
            if not source.is_file():
                raise DataError(f"找不到采集文件: {source}")
            target = _safe_relative(
                target_base, relative, what="capture"
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
