from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from scope_report.csv_io import read_waveform_csv, write_waveform_csv
from scope_report.errors import DataError
from scope_report.models import Waveform


def test_roundtrip_has_expected_shape(tmp_path: Path) -> None:
    time_s = np.arange(200, dtype=float) / 100_000
    voltage = 1.65 + 0.5 * np.sin(2 * np.pi * 1000 * time_s)
    waveform = Waveform(time_s, voltage, sample_rate_hz=100_000)
    path = tmp_path / "wave.csv"
    write_waveform_csv(waveform, path)
    header = path.read_text(encoding="utf-8").splitlines()[0]
    assert header == "time_s,voltage_v"
    loaded = read_waveform_csv(path)
    np.testing.assert_allclose(loaded.time_s, time_s, atol=1e-12)
    np.testing.assert_allclose(loaded.voltage_v, voltage, atol=1e-9)
    assert loaded.points == 200
    assert loaded.sample_rate_hz == pytest.approx(100_000, rel=1e-5)


def test_header_units_and_semicolon_delimiter(tmp_path: Path) -> None:
    path = tmp_path / "scope.csv"
    path.write_text(
        "Time (ms);Voltage (mV)\n0;1000\n1;1500\n2;2000\n",
        encoding="utf-8",
    )
    waveform = read_waveform_csv(path)
    np.testing.assert_allclose(waveform.time_s, [0.0, 0.001, 0.002])
    np.testing.assert_allclose(waveform.voltage_v, [1.0, 1.5, 2.0])
    assert waveform.sample_rate_hz == pytest.approx(1000)


def test_headerless_csv_and_comment_lines(tmp_path: Path) -> None:
    path = tmp_path / "raw.csv"
    path.write_text(
        "# exported by scope\n# time_s,voltage_v\n0,0.1\n1e-4,0.2\n2e-4,0.3\n",
        encoding="utf-8",
    )
    waveform = read_waveform_csv(path)
    np.testing.assert_allclose(waveform.time_s, [0.0, 1e-4, 2e-4])
    np.testing.assert_allclose(waveform.voltage_v, [0.1, 0.2, 0.3])


def test_descending_time_is_reversed(tmp_path: Path) -> None:
    path = tmp_path / "reverse.csv"
    path.write_text("time_s,voltage_v\n2,2\n1,1\n0,0\n", encoding="utf-8")
    waveform = read_waveform_csv(path)
    np.testing.assert_allclose(waveform.time_s, [0.0, 1.0, 2.0])
    np.testing.assert_allclose(waveform.voltage_v, [0.0, 1.0, 2.0])


def test_multicolumn_with_headers_selects_voltage_column(tmp_path: Path) -> None:
    path = tmp_path / "multi.csv"
    path.write_text(
        "Time (us),CH1 (V),CH2 (V)\n0,1.0,9.0\n1,1.1,9.1\n2,1.2,9.2\n",
        encoding="utf-8",
    )
    waveform = read_waveform_csv(path)
    np.testing.assert_allclose(waveform.time_s, [0.0, 1e-6, 2e-6])
    np.testing.assert_allclose(waveform.voltage_v, [1.0, 1.1, 1.2])


@pytest.mark.parametrize(
    "content",
    [
        "time_s,voltage_v\n0,1\n",
        "time_s,voltage_v\n0,1\n0,2\n",
        "time_s,voltage_v\n0,1\n1,oops\n",
        "time_s,voltage_v\n0,1\n1,NaN\n",
        "time_s,voltage_v\n0,1\n2,2\n1,3\n",
    ],
)
def test_invalid_csv_raises_data_error(tmp_path: Path, content: str) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(DataError):
        read_waveform_csv(path)


def test_missing_file_raises_data_error(tmp_path: Path) -> None:
    with pytest.raises(DataError, match="无法读取"):
        read_waveform_csv(tmp_path / "missing.csv")
