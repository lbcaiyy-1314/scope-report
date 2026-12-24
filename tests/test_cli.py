from __future__ import annotations

from importlib import resources
from pathlib import Path

import numpy as np

from scope_report.cli import main
from scope_report.csv_io import write_waveform_csv
from scope_report.models import Waveform


def _resource_text(name: str) -> str:
    return (
        resources.files("scope_report")
        .joinpath(f"resources/{name}.yaml")
        .read_text(encoding="utf-8")
    )


def test_cli_demo_and_gate(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "demo"
    assert main(["demo", "--out", str(out_dir)]) == 0
    captured = capsys.readouterr()
    assert "总体    : FAIL" in captured.out
    assert "HTML" in captured.out
    assert (out_dir / "report.html").is_file()
    assert (out_dir / "report.md").is_file()
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "capture.json").is_file()
    assert (out_dir / "waveforms" / "ch4.csv").is_file()
    assert (out_dir / "screenshots" / "ch4.svg").is_file()

    assert (
        main(
            [
                "demo",
                "--out",
                str(tmp_path / "demo-gate"),
                "--fail-on",
                "fail",
            ]
        )
        == 2
    )
    assert "质量门禁未通过" in capsys.readouterr().err


def test_cli_validate_and_init_config(tmp_path: Path, capsys) -> None:
    config_path = tmp_path / "example.yaml"
    config_path.write_text(_resource_text("example"), encoding="utf-8")
    assert main(["validate-config", str(config_path)]) == 0
    captured = capsys.readouterr()
    assert "配置有效" in captured.out
    assert "检查项" in captured.out

    generated = tmp_path / "generated.yaml"
    assert main(["init-config", "--out", str(generated)]) == 0
    assert generated.read_text(encoding="utf-8") == _resource_text("example")
    assert "已写入示例配置" in capsys.readouterr().out

    assert main(["init-config", "--out", str(generated)]) == 1
    assert "已存在" in capsys.readouterr().err
    assert main(["init-config", "--out", str(generated), "--force"]) == 0


def test_cli_analyze_reuses_capture_and_new_thresholds(
    tmp_path: Path, capsys
) -> None:
    capture_dir = tmp_path / "capture"
    assert main(["demo", "--out", str(capture_dir)]) == 0
    capsys.readouterr()

    original = _resource_text("demo")
    relaxed = original.replace("warn_max: 150", "warn_max: 190").replace(
        "        min: 40\n        max: 60", "        min: 0\n        max: 100"
    )
    assert relaxed != original
    config_path = tmp_path / "relaxed.yaml"
    config_path.write_text(relaxed, encoding="utf-8")
    assert main(["analyze", "--config", str(config_path), "--input", str(capture_dir)]) == 0
    captured = capsys.readouterr()
    assert "总体    : PASS" in captured.out

    target_dir = tmp_path / "copy"
    assert (
        main(
            [
                "analyze",
                "--config",
                str(config_path),
                "--input",
                str(capture_dir),
                "--out",
                str(target_dir),
            ]
        )
        == 0
    )
    assert (target_dir / "capture.json").is_file()
    assert (target_dir / "waveforms" / "ch1.csv").is_file()
    assert (target_dir / "screenshots" / "ch1.svg").is_file()
    assert (target_dir / "report.html").is_file()


def test_cli_capture_from_csv(tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    time_s = np.linspace(0, 1e-3, 100)
    write_waveform_csv(
        Waveform(time_s, 1.2 + 0.01 * np.sin(2 * np.pi * 1000 * time_s)),
        data_dir / "ch1.csv",
    )
    config_path = tmp_path / "csv.yaml"
    config_path.write_text(
        """
report:
  title: "Offline CSV"
scope:
  driver: mock
channels:
  - number: 1
    name: "RAIL"
    signal_type: dc
    checks:
      mean_v: {min: 1.1, max: 1.3}
""",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    assert (
        main(
            [
                "capture",
                "--config",
                str(config_path),
                "--driver",
                "csv",
                "--input-dir",
                str(data_dir),
                "--out",
                str(out_dir),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert "总体    : PASS" in captured.out
    assert (out_dir / "report.html").is_file()


def test_cli_errors_return_one(tmp_path: Path, capsys) -> None:
    bad_config = tmp_path / "bad.yaml"
    bad_config.write_text("report: [", encoding="utf-8")
    assert main(["capture", "--config", str(bad_config)]) == 1
    assert "错误" in capsys.readouterr().err

    assert main(["version"]) == 0
    assert "scope-report" in capsys.readouterr().out
    assert main([]) == 0
    assert "usage" in capsys.readouterr().out.lower()
