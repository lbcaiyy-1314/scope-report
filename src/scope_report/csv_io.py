"""Small, tolerant CSV waveform reader/writer.

The reader accepts two numeric columns (time and voltage).  A header row is
optional; when present, units in the header are honoured, for example
``Time (ms),Voltage (mV)``.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import numpy as np

from .errors import DataError
from .models import Waveform

_TIME_UNITS = (
    ("ns", 1e-9),
    ("us", 1e-6),
    ("µs", 1e-6),
    ("μs", 1e-6),
    ("ms", 1e-3),
    ("s", 1.0),
)
_VOLTAGE_UNITS = (
    ("kv", 1e3),
    ("mv", 1e-3),
    ("uv", 1e-6),
    ("µv", 1e-6),
    ("μv", 1e-6),
    ("v", 1.0),
)


def _detect_delimiter(line: str) -> str:
    counts = {delimiter: line.count(delimiter) for delimiter in (",", ";", "\t")}
    delimiter = max(counts, key=counts.get)
    if counts[delimiter] > 0:
        return delimiter
    if " " in line.strip():
        return " "
    return ","


def _unit_scale(header: str, units: tuple[tuple[str, float], ...]) -> float | None:
    text = header.strip().lower()
    for unit, scale in units:
        if re.search(rf"(?<![a-z]){re.escape(unit)}(?![a-z])", text):
            return scale
    return None


def _find_columns(header: list[str]) -> tuple[int, int]:
    normalized = [item.strip().lower() for item in header]
    time_index = None
    voltage_index = None
    for index, item in enumerate(normalized):
        if any(word in item for word in ("time", "时间", "時間")) or item in {"t", "x"}:
            time_index = index
            break
    for index, item in enumerate(normalized):
        if index == time_index:
            continue
        if any(word in item for word in ("volt", "电压", "電壓")):
            voltage_index = index
            break
    if time_index is None and voltage_index is None:
        if len(normalized) != 2:
            raise DataError(
                "CSV 需要两列（时间、电压），或表头包含 time / voltage 等列名"
            )
        return 0, 1
    if time_index is None:
        time_index = next(index for index in range(len(normalized)) if index != voltage_index)
    if voltage_index is None:
        voltage_index = next(index for index in range(len(normalized)) if index != time_index)
    return time_index, voltage_index


def read_waveform_csv(path: str | Path) -> Waveform:
    """Read a two-column waveform CSV file into a :class:`Waveform`.

    Header units such as ``ms`` and ``mV`` are converted to seconds and volts.
    Files without a header are assumed to be in seconds and volts.
    """
    csv_path = Path(path).expanduser()
    try:
        raw_text = csv_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        try:
            raw_text = csv_path.read_text(encoding="gb18030")
        except OSError as exc:
            raise DataError(f"无法读取 CSV {csv_path}: {exc}") from exc
        except UnicodeDecodeError as exc:
            raise DataError(f"CSV 编码无法识别: {csv_path}") from exc
    except OSError as exc:
        raise DataError(f"无法读取 CSV {csv_path}: {exc}") from exc

    lines = [
        line.strip()
        for line in raw_text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(lines) < 2:
        raise DataError(f"CSV 数据不足（至少需要两行）: {csv_path}")

    delimiter = _detect_delimiter(lines[0])
    rows = list(csv.reader(lines, delimiter=delimiter, skipinitialspace=True))
    if not rows:
        raise DataError(f"CSV 为空: {csv_path}")

    def is_numeric_row(row: list[str]) -> bool:
        if len(row) < 2:
            return False
        try:
            float(row[0])
            float(row[1])
        except ValueError:
            return False
        return True

    has_header = not is_numeric_row(rows[0])
    if has_header:
        header = [item.strip() for item in rows[0]]
        data_rows = rows[1:]
        if len(header) < 2:
            raise DataError(f"CSV 表头列数不足: {csv_path}")
        time_index, voltage_index = _find_columns(header)
        time_scale = _unit_scale(header[time_index], _TIME_UNITS) or 1.0
        voltage_scale = _unit_scale(header[voltage_index], _VOLTAGE_UNITS) or 1.0
    else:
        header = []
        data_rows = rows
        time_index, voltage_index = 0, 1
        time_scale, voltage_scale = 1.0, 1.0

    time_values: list[float] = []
    voltage_values: list[float] = []
    max_index = max(time_index, voltage_index)
    for row_number, row in enumerate(data_rows, start=2 if has_header else 1):
        if not row or all(not cell.strip() for cell in row):
            continue
        if len(row) <= max_index:
            raise DataError(
                f"CSV 第 {row_number} 行列数不足: {csv_path}"
            )
        try:
            t = float(row[time_index].strip())
            v = float(row[voltage_index].strip())
        except ValueError as exc:
            raise DataError(
                f"CSV 第 {row_number} 行不是数字: {csv_path}"
            ) from exc
        if not np.isfinite(t) or not np.isfinite(v):
            raise DataError(f"CSV 第 {row_number} 行包含 NaN/Inf: {csv_path}")
        time_values.append(t * time_scale)
        voltage_values.append(v * voltage_scale)

    if len(time_values) < 2:
        raise DataError(f"CSV 数据点不足（至少需要 2 个点）: {csv_path}")

    time_array = np.asarray(time_values, dtype=float)
    voltage_array = np.asarray(voltage_values, dtype=float)
    deltas = np.diff(time_array)
    if np.all(deltas < 0):
        time_array = time_array[::-1]
        voltage_array = voltage_array[::-1]
    elif not np.all(deltas > 0):
        raise DataError(f"CSV 时间列必须严格递增且不能重复: {csv_path}")
    try:
        return Waveform(time_array, voltage_array)
    except ValueError as exc:
        raise DataError(f"CSV 波形无效 {csv_path}: {exc}") from exc


def write_waveform_csv(waveform: Waveform, path: str | Path) -> None:
    """Write a waveform to a ``time_s,voltage_v`` CSV file."""
    csv_path = Path(path)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_s", "voltage_v"])
        for time_s, voltage_v in zip(waveform.time_s, waveform.voltage_v):
            writer.writerow([f"{time_s:.12g}", f"{voltage_v:.12g}"])
