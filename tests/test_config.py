from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from scope_report.config import (
    ConfigError,
    load_builtin_config,
    load_config,
    parse_config,
)


def _minimal(**scope: object) -> dict:
    return {
        "report": {"title": "Test"},
        "scope": {"driver": "mock", **scope},
        "channels": [
            {
                "number": 1,
                "name": "CH1",
                "checks": {"mean_v": {"min": 0, "max": 5}},
            }
        ],
    }


def test_builtin_demo_config_is_valid() -> None:
    config = load_builtin_config("demo")
    assert config.scope.driver == "mock"
    assert [channel.number for channel in config.channels] == [1, 2, 3, 4]
    assert sum(len(channel.checks) for channel in config.channels) == 16
    assert config.report.title == "Demo Board 上电状态巡检"
    assert all(channel.simulation is not None for channel in config.channels)
    assert config.warnings() == []


def test_builtin_example_config_is_valid() -> None:
    config = load_builtin_config("example")
    assert config.scope.driver == "auto"
    assert config.scope.resource == "TCPIP0::192.168.1.50::INSTR"
    assert [channel.number for channel in config.channels] == [1, 2, 3]
    assert config.channels[2].signal_type == "periodic"
    assert config.warnings() == []


def test_repo_config_copies_match_package_resources() -> None:
    project_root = Path(__file__).resolve().parent.parent
    for name in ("demo", "example"):
        packaged = (
            resources.files("scope_report")
            .joinpath(f"resources/{name}.yaml")
            .read_text(encoding="utf-8")
        )
        repo_copy = (project_root / "configs" / f"{name}.yaml").read_text(
            encoding="utf-8"
        )
        assert packaged == repo_copy, (
            f"configs/{name}.yaml 与包内资源不一致，请同步修改"
        )


def test_driver_aliases_are_canonicalized() -> None:
    assert parse_config(_minimal(driver="rigol_ds1000z")).scope.driver == "rigol"
    assert parse_config(_minimal(driver="keysight_infiniivision")).scope.driver == "keysight"
    assert parse_config(_minimal(driver="offline")).scope.driver == "csv"


def test_warning_for_missing_resource_and_simulation() -> None:
    config = parse_config(
        {
            "report": {"title": "Warnings"},
            "scope": {"driver": "auto"},
            "channels": [{"number": 1, "name": "CH1"}],
        }
    )
    assert any("scope.resource" in warning for warning in config.warnings())
    assert any("checks" in warning for warning in config.warnings())

    mock_config = parse_config(
        {
            "report": {"title": "Warnings"},
            "scope": {"driver": "mock"},
            "channels": [
                {
                    "number": 1,
                    "name": "CH1",
                    "checks": {"mean_v": {"min": 0}},
                }
            ],
        }
    )
    assert any("simulation" in warning for warning in mock_config.warnings())


@pytest.mark.parametrize(
    "rule",
    [
        {"min": 3.4, "max": 3.2},
        {"min": 3.2, "warn_min": 3.1},
        {"max": 3.4, "warn_max": 3.5},
        {"warn_min": 3.5, "warn_max": 3.4},
        {"min": 3.2, "max": 3.4, "warn_min": 3.5},
        {"min": 3.2, "max": 3.4, "warn_max": 3.1},
        {},
        {"label": "no bounds"},
        {"max": "not a number"},
    ],
)
def test_invalid_check_rules(rule: dict) -> None:
    raw = _minimal()
    raw["channels"][0]["checks"]["mean_v"] = rule
    with pytest.raises(ConfigError):
        parse_config(raw)


def test_unknown_metric_and_unknown_field() -> None:
    raw = _minimal()
    raw["channels"][0]["checks"]["no_such_metric"] = {"max": 1}
    with pytest.raises(ConfigError, match="未知指标"):
        parse_config(raw)

    raw = _minimal()
    raw["channels"][0]["unexpected"] = 1
    with pytest.raises(ConfigError, match="未知字段"):
        parse_config(raw)

    raw = _minimal()
    raw["unexpected_top_level"] = 1
    with pytest.raises(ConfigError, match="未知字段"):
        parse_config(raw)


def test_invalid_schema_version_and_channel_numbers() -> None:
    raw = _minimal()
    raw["schema_version"] = 99
    with pytest.raises(ConfigError):
        parse_config(raw)

    raw = _minimal()
    raw["channels"].append({"number": 1, "name": "duplicate"})
    with pytest.raises(ConfigError, match="重复"):
        parse_config(raw)

    raw = _minimal()
    raw["channels"][0]["number"] = 0
    with pytest.raises(ConfigError, match="大于等于 1"):
        parse_config(raw)


def test_invalid_scope_and_acquisition_values() -> None:
    raw = _minimal(driver="bogus")
    with pytest.raises(ConfigError, match="scope.driver"):
        parse_config(raw)
    raw = _minimal()
    raw["acquisition"] = {"max_points": 1}
    with pytest.raises(ConfigError, match="max_points"):
        parse_config(raw)
    raw = _minimal(timeout_ms=True)
    with pytest.raises(ConfigError, match="timeout_ms"):
        parse_config(raw)
    raw = _minimal()
    raw["acquisition"] = {"mode": "fast"}
    with pytest.raises(ConfigError, match="acquisition.mode"):
        parse_config(raw)


def test_invalid_yaml_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("channels: [\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        load_config(path)
    missing = tmp_path / "missing.yaml"
    with pytest.raises(ConfigError, match="无法读取"):
        load_config(missing)


def test_simulation_requires_kind() -> None:
    raw = _minimal()
    raw["channels"][0]["simulation"] = {"mean_v": 3.3}
    with pytest.raises(ConfigError, match="simulation.kind"):
        parse_config(raw)
