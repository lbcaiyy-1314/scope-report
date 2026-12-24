from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import scope_report.drivers.factory as factory_module
import scope_report.drivers.rigol as rigol_module
from scope_report.config import (
    SimulationConfig,
    load_builtin_config,
    parse_config,
)
from scope_report.csv_io import write_waveform_csv
from scope_report.drivers.base import read_binary_block
from scope_report.drivers.csv_driver import CsvDriver
from scope_report.drivers.factory import open_driver
from scope_report.drivers.keysight import KeysightInfiniiVisionDriver
from scope_report.drivers.mock import MockDriver, generate_simulated_waveform
from scope_report.drivers.rigol import RigolDS1000ZDriver
from scope_report.drivers.visa import normalize_resource
from scope_report.errors import DriverError
from scope_report.models import Waveform
from tests.fakes import BrokenBlockTransport, FakeScopeTransport, make_tiny_png


def _rigol_config(**scope_overrides: object) -> object:
    scope = {
        "driver": "rigol",
        "resource": "fake://scope",
        "apply_settings": True,
        "screenshot": True,
        "stop_before_read": True,
        "reacquire": False,
        "settle_s": 0,
        **scope_overrides,
    }
    return parse_config(
        {
            "report": {"title": "Rigol test"},
            "scope": scope,
            "acquisition": {
                "mode": "normal",
                "max_points": 0,
                "timebase_s_per_div": 0.001,
            },
            "channels": [
                {
                    "number": 1,
                    "name": "CH1",
                    "probe_ratio": 10,
                    "coupling": "DC",
                    "vertical_scale_v_per_div": 0.5,
                    "vertical_offset_v": 1.65,
                    "bandwidth_limit": True,
                }
            ],
        }
    )


def _keysight_config(**scope_overrides: object) -> object:
    scope = {
        "driver": "keysight",
        "resource": "fake://scope",
        "apply_settings": True,
        "screenshot": True,
        "stop_before_read": True,
        "reacquire": False,
        "settle_s": 0,
        **scope_overrides,
    }
    return parse_config(
        {
            "report": {"title": "Keysight test"},
            "scope": scope,
            "acquisition": {"mode": "normal", "max_points": 0},
            "channels": [
                {
                    "number": 1,
                    "name": "CH1",
                    "probe_ratio": 10,
                    "coupling": "DC",
                    "vertical_scale_v_per_div": 0.5,
                    "vertical_offset_v": 1.65,
                }
            ],
        }
    )


def test_block_parser_accepts_valid_block_and_rejects_broken_ones() -> None:
    transport = BrokenBlockTransport(b"#15hello\n")
    assert read_binary_block(transport) == b"hello"
    with pytest.raises(DriverError, match="数据块头"):
        read_binary_block(BrokenBlockTransport(b"!x"))
    with pytest.raises(DriverError, match="长度"):
        read_binary_block(BrokenBlockTransport(b"#3abc"))
    with pytest.raises(DriverError, match="不完整"):
        read_binary_block(BrokenBlockTransport(b"#15hel"))
    with pytest.raises(DriverError, match="不定长"):
        read_binary_block(BrokenBlockTransport(b"#0"))


def test_rigol_driver_capture_conversion_settings_and_screenshot() -> None:
    fake = FakeScopeTransport(style="rigol", points=10)
    config = _rigol_config()
    driver = RigolDS1000ZDriver(config, fake)
    with driver:
        capture = driver.capture()
        assert fake.closed is False
    assert fake.closed is True

    assert capture.instrument.manufacturer == "RIGOL TECHNOLOGIES"
    assert capture.instrument.model == "DS1054Z"
    assert capture.instrument.driver == "rigol"
    assert capture.mode == "normal"
    channel = capture.channels[0]
    expected_voltage = (
        np.asarray(fake.raw_values, dtype=float) - fake.y_origin - fake.y_reference
    ) * fake.y_increment
    np.testing.assert_allclose(channel.waveform.voltage_v, expected_voltage)
    expected_time = fake.x_origin + (
        np.arange(10, dtype=float) - fake.x_reference
    ) * fake.x_increment
    np.testing.assert_allclose(channel.waveform.time_s, expected_time)
    assert channel.waveform.sample_rate_hz == pytest.approx(1 / fake.x_increment)

    settings = channel.settings
    assert settings["vertical_scale_v_per_div"] == pytest.approx(0.5)
    assert settings["vertical_offset_v"] == pytest.approx(1.65)
    assert settings["probe_ratio"] == pytest.approx(10.0)
    assert settings["timebase_s_per_div"] == pytest.approx(0.001)
    assert settings["coupling"] == "DC"
    assert settings["bandwidth_limit"] is True
    assert settings["source"] == "rigol"
    assert any(":CHAN1:SCALe 0.5" == command for command in fake.commands)
    assert any(":CHAN1:BWLimit 20M" == command for command in fake.commands)
    assert any(":TIMebase:MAIN:SCALe 0.001" == command for command in fake.commands)

    assert channel.screenshot is not None
    assert channel.screenshot.mime == "image/png"
    assert channel.screenshot.data == make_tiny_png()
    assert channel.screenshot.simulated is False


def test_rigol_driver_chunks_raw_transfer(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeScopeTransport(style="rigol", points=10)
    config = _rigol_config(
        apply_settings=False,
        screenshot=False,
        reacquire=False,
        stop_before_read=True,
    )
    monkeypatch.setattr(rigol_module, "_MAX_CHUNK_POINTS", 4)
    driver = RigolDS1000ZDriver(config, fake)
    with driver:
        capture = driver.capture()
    channel = capture.channels[0]
    assert channel.waveform.points == 10
    expected_voltage = (
        np.asarray(fake.raw_values, dtype=float) - fake.y_origin - fake.y_reference
    ) * fake.y_increment
    np.testing.assert_allclose(channel.waveform.voltage_v, expected_voltage)
    assert ":WAV:STAR 1" in fake.commands
    assert ":WAV:STOP 4" in fake.commands
    assert ":WAV:STAR 5" in fake.commands
    assert ":WAV:STOP 8" in fake.commands
    assert ":WAV:STAR 9" in fake.commands
    assert ":WAV:STOP 10" in fake.commands
    assert channel.screenshot is None


def test_rigol_driver_honours_max_points_window() -> None:
    fake = FakeScopeTransport(style="rigol", points=10, x_reference=5.0)
    config = _rigol_config(apply_settings=False, screenshot=False)
    config.acquisition.max_points = 4
    driver = RigolDS1000ZDriver(config, fake)
    with driver:
        capture = driver.capture()
    channel = capture.channels[0]
    assert channel.waveform.points == 4
    # Window is centered around XREFerence=5 → points 3..6 (0-based indices 2..5).
    expected_voltage = (
        np.asarray(fake.raw_values[2:6], dtype=float)
        - fake.y_origin
        - fake.y_reference
    ) * fake.y_increment
    np.testing.assert_allclose(channel.waveform.voltage_v, expected_voltage)
    assert any(":WAV:STAR 3" == command for command in fake.commands)
    assert any(":WAV:STOP 6" == command for command in fake.commands)


def test_rigol_driver_rejects_unsupported_models() -> None:
    fake = FakeScopeTransport(
        style="rigol",
        idn="RIGOL TECHNOLOGIES,MSO5000,FAKE,1.0",
    )
    driver = RigolDS1000ZDriver(_rigol_config(), fake)
    with pytest.raises(DriverError, match="DS1000Z"):
        driver.capture()
    assert fake.closed is True

    fake = FakeScopeTransport(
        style="rigol",
        idn="KEYSIGHT TECHNOLOGIES,DSOX1204G,FAKE,1.0",
    )
    driver = RigolDS1000ZDriver(_rigol_config(), fake)
    with pytest.raises(DriverError, match="不是 Rigol"):
        driver.capture()
    assert fake.closed is True


def test_keysight_driver_capture_conversion_and_screenshot() -> None:
    fake = FakeScopeTransport(style="keysight", points=10)
    config = _keysight_config()
    driver = KeysightInfiniiVisionDriver(config, fake)
    with driver:
        capture = driver.capture()
    channel = capture.channels[0]
    expected_voltage = (
        np.asarray(fake.raw_values, dtype=float) - fake.y_reference
    ) * fake.y_increment + fake.y_origin
    np.testing.assert_allclose(channel.waveform.voltage_v, expected_voltage)
    expected_time = fake.x_origin + (
        np.arange(10, dtype=float) - fake.x_reference
    ) * fake.x_increment
    np.testing.assert_allclose(channel.waveform.time_s, expected_time)
    assert channel.settings["source"] == "keysight"
    assert channel.settings["vertical_scale_v_per_div"] == pytest.approx(0.5)
    assert channel.settings["probe_ratio"] == pytest.approx(10.0)
    assert channel.screenshot is not None
    assert channel.screenshot.mime == "image/png"
    assert any(":WAVeform:UNSigned ON" == command for command in fake.commands)


def test_keysight_unknown_model_only_warns() -> None:
    fake = FakeScopeTransport(
        style="keysight",
        idn="KEYSIGHT TECHNOLOGIES,DSO9404A,MY00000001,1.0",
    )
    driver = KeysightInfiniiVisionDriver(_keysight_config(), fake)
    with driver:
        capture = driver.capture()
    assert any("InfiniiVision X" in warning for warning in capture.warnings)


def test_auto_driver_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _rigol_config(driver="auto")
    rigol_fake = FakeScopeTransport(style="rigol")
    monkeypatch.setattr(
        factory_module,
        "VisaTransport",
        lambda resource, timeout_ms=5000: rigol_fake,
    )
    driver = open_driver(config)
    try:
        assert isinstance(driver, RigolDS1000ZDriver)
    finally:
        driver.close()

    config = _keysight_config(driver="auto")
    keysight_fake = FakeScopeTransport(style="keysight")
    monkeypatch.setattr(
        factory_module,
        "VisaTransport",
        lambda resource, timeout_ms=5000: keysight_fake,
    )
    driver = open_driver(config)
    try:
        assert isinstance(driver, KeysightInfiniiVisionDriver)
    finally:
        driver.close()


def test_auto_driver_rejects_unsupported_or_unknown_instruments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _rigol_config(driver="auto")
    unsupported = FakeScopeTransport(
        style="rigol",
        idn="RIGOL TECHNOLOGIES,MSO5000,FAKE,1.0",
    )
    monkeypatch.setattr(
        factory_module,
        "VisaTransport",
        lambda resource, timeout_ms=5000: unsupported,
    )
    with pytest.raises(DriverError, match="自动识别到 Rigol"):
        open_driver(config)
    assert unsupported.closed is True

    old_keysight = FakeScopeTransport(
        style="keysight",
        idn="KEYSIGHT TECHNOLOGIES,DSO9404A,MY00000001,1.0",
    )
    monkeypatch.setattr(
        factory_module,
        "VisaTransport",
        lambda resource, timeout_ms=5000: old_keysight,
    )
    with pytest.raises(DriverError, match="自动识别到 Keysight"):
        open_driver(config)

    unknown = FakeScopeTransport(
        style="rigol",
        idn="TEKTRONIX,MDO3024,FAKE,1.0",
    )
    monkeypatch.setattr(
        factory_module,
        "VisaTransport",
        lambda resource, timeout_ms=5000: unknown,
    )
    with pytest.raises(DriverError, match="无法自动识别"):
        open_driver(config)


def test_auto_driver_requires_resource() -> None:
    config = _rigol_config(driver="auto", resource="")
    with pytest.raises(DriverError, match="resource"):
        open_driver(config)


def test_mock_driver_capture_uses_demo_config() -> None:
    config = load_builtin_config("demo")
    driver = MockDriver(config)
    with driver:
        capture = driver.capture()
    assert capture.instrument.simulated is True
    assert capture.instrument.driver == "mock"
    assert len(capture.channels) == 4
    for channel in capture.channels:
        assert channel.waveform.points > 100
        assert channel.screenshot is not None
        assert channel.screenshot.mime == "image/svg+xml"
        assert channel.screenshot.simulated is True
        assert channel.screenshot.data.startswith(b"<svg")


def test_mock_driver_requires_simulation() -> None:
    config = parse_config(
        {
            "report": {"title": "Missing simulation"},
            "scope": {"driver": "mock"},
            "channels": [{"number": 1, "name": "CH1"}],
        }
    )
    driver = MockDriver(config)
    with pytest.raises(DriverError, match="simulation"):
        driver.capture()


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"mean_v": 3.3, "unexpected": 1}, "未知字段"),
        (
            {
                "low_v": 0,
                "high_v": 3.3,
                "frequency_hz": 1000,
                "duty_cycle": 1.5,
            },
            "duty_cycle",
        ),
        (
            {
                "low_v": 0,
                "high_v": 3.3,
                "frequency_hz": 1000,
                "duty_cycle": 0.3,
                "rise_s": 0.0004,
                "fall_s": 0.0004,
            },
            "过大",
        ),
    ],
)
def test_mock_simulation_validation(params: dict, message: str) -> None:
    kind = "dc_rail" if "mean_v" in params else "square"
    with pytest.raises(DriverError, match=message):
        generate_simulated_waveform(
            SimulationConfig(kind, params),
            channel_number=1,
            where="CH1",
        )


def test_csv_driver_and_input_dir(tmp_path: Path) -> None:
    for number, amplitude in ((1, 1.0), (2, 2.0)):
        time_s = np.linspace(0, 1e-3, 50)
        waveform = Waveform(time_s, amplitude * np.sin(2 * np.pi * 1000 * time_s))
        write_waveform_csv(waveform, tmp_path / f"ch{number}.csv")
    config = parse_config(
        {
            "report": {"title": "CSV"},
            "scope": {"driver": "csv"},
            "channels": [
                {"number": 1, "name": "A"},
                {"number": 2, "name": "B"},
            ],
        }
    )
    driver = open_driver(config, input_dir=tmp_path)
    assert isinstance(driver, CsvDriver)
    with driver:
        capture = driver.capture()
    assert capture.instrument.driver == "csv"
    assert [channel.number for channel in capture.channels] == [1, 2]
    assert all(channel.waveform.points == 50 for channel in capture.channels)
    assert capture.channels[0].name == "A"
    assert capture.channels[0].screenshot is None
    assert all(Path(channel.settings["source"].split(":", 1)[1]).is_absolute() for channel in capture.channels)


def test_normalize_resource_helpers() -> None:
    assert normalize_resource("tcp://192.168.1.50:5555") == "TCPIP0::192.168.1.50::5555::SOCKET"
    assert normalize_resource("TCPIP0::10.0.0.2::INSTR") == "TCPIP0::10.0.0.2::INSTR"
