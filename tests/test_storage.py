from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from scope_report.errors import DataError
from scope_report.models import (
    CapturedChannel,
    CaptureResult,
    InstrumentInfo,
    Screenshot,
    Waveform,
)
from scope_report.storage import (
    copy_capture_bundle,
    load_capture_dir,
    save_capture_bundle,
)
from tests.fakes import make_tiny_png


def _capture() -> CaptureResult:
    time_s = np.arange(20, dtype=float) * 1e-6
    voltage = 1.65 + 0.25 * np.sin(2 * np.pi * 1000 * time_s)
    waveform = Waveform(time_s, voltage, sample_rate_hz=1_000_000)
    channel = CapturedChannel(
        number=1,
        name="CH1",
        description="test channel",
        color="#3b82f6",
        waveform=waveform,
        settings={"vertical_scale_v_per_div": 1.0, "source": "test"},
        screenshot=Screenshot(make_tiny_png(), "image/png", simulated=True),
    )
    return CaptureResult(
        instrument=InstrumentInfo(
            manufacturer="Test",
            model="FakeScope",
            serial="123",
            firmware="1.0",
            resource="fake://scope",
            driver="mock",
            idn="TEST,FAKE,123,1.0",
            simulated=True,
        ),
        channels=[channel],
        captured_at="2026-01-01T12:00:00+08:00",
        mode="normal",
        warnings=["watch out"],
    )


def test_save_and_load_capture_roundtrip(tmp_path: Path) -> None:
    capture = _capture()
    capture_dir = tmp_path / "capture"
    capture_path = save_capture_bundle(capture, capture_dir)
    assert capture_path == capture_dir / "capture.json"
    assert (capture_dir / "waveforms" / "ch1.csv").is_file()
    assert (capture_dir / "screenshots" / "ch1.png").is_file()
    payload = json.loads(capture_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["channels"][0]["waveform_path"] == "waveforms/ch1.csv"
    assert payload["channels"][0]["screenshot"]["simulated"] is True

    loaded = load_capture_dir(capture_dir)
    assert loaded.instrument.manufacturer == "Test"
    assert loaded.instrument.serial == "123"
    assert loaded.mode == "normal"
    assert loaded.warnings == ["watch out"]
    assert len(loaded.channels) == 1
    channel = loaded.channels[0]
    np.testing.assert_allclose(
        channel.waveform.time_s, capture.channels[0].waveform.time_s, atol=1e-15
    )
    np.testing.assert_allclose(
        channel.waveform.voltage_v,
        capture.channels[0].waveform.voltage_v,
        atol=1e-10,
    )
    assert channel.screenshot is not None
    assert channel.screenshot.data == make_tiny_png()
    assert channel.screenshot.simulated is True
    assert channel.waveform_file == "waveforms/ch1.csv"
    assert channel.screenshot_file == "screenshots/ch1.png"


def test_load_rejects_path_traversal(tmp_path: Path) -> None:
    capture_dir = tmp_path / "capture"
    save_capture_bundle(_capture(), capture_dir)
    (tmp_path / "outside.csv").write_text(
        "time_s,voltage_v\n0,0\n1,1\n", encoding="utf-8"
    )
    payload_path = capture_dir / "capture.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["channels"][0]["waveform_path"] = "../outside.csv"
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DataError, match="越出采集目录"):
        load_capture_dir(capture_dir)


def test_load_rejects_absolute_paths(tmp_path: Path) -> None:
    capture_dir = tmp_path / "capture"
    save_capture_bundle(_capture(), capture_dir)
    payload_path = capture_dir / "capture.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["channels"][0]["waveform_path"] = str(tmp_path / "outside.csv")
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DataError, match="相对路径"):
        load_capture_dir(capture_dir)


def test_load_detects_missing_files_and_bad_schema(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="capture.json"):
        load_capture_dir(tmp_path)
    capture_dir = tmp_path / "capture"
    save_capture_bundle(_capture(), capture_dir)
    (capture_dir / "waveforms" / "ch1.csv").unlink()
    with pytest.raises(DataError, match="波形文件"):
        load_capture_dir(capture_dir)

    capture_dir2 = tmp_path / "capture2"
    save_capture_bundle(_capture(), capture_dir2)
    payload_path = capture_dir2 / "capture.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["schema_version"] = 2
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(DataError, match="schema_version"):
        load_capture_dir(capture_dir2)


def test_copy_capture_bundle(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    save_capture_bundle(_capture(), source)
    copy_capture_bundle(source, target)
    assert (target / "capture.json").is_file()
    assert (target / "waveforms" / "ch1.csv").is_file()
    assert (target / "screenshots" / "ch1.png").is_file()
    loaded = load_capture_dir(target)
    assert loaded.channels[0].screenshot_file == "screenshots/ch1.png"
    copy_capture_bundle(source, source)
