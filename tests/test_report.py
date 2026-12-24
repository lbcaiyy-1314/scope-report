from __future__ import annotations

import json
import re
from pathlib import Path

from scope_report.analysis import analyze_capture
from scope_report.config import load_builtin_config
from scope_report.drivers.mock import MockDriver
from scope_report.report import (
    render_html,
    render_json,
    render_markdown,
    write_report_files,
)
from scope_report.storage import save_capture_bundle


def _demo_report(tmp_path: Path, mutate=None):
    config = load_builtin_config("demo")
    if mutate is not None:
        mutate(config)
    with MockDriver(config) as driver:
        capture = driver.capture()
    save_capture_bundle(capture, tmp_path)
    return config, capture, analyze_capture(capture, config)


def test_html_is_self_contained_and_contains_expected_sections(tmp_path: Path) -> None:
    _, _, report = _demo_report(tmp_path)
    html_text = render_html(report)
    assert html_text.startswith("<!doctype html>")
    assert 'lang="zh-CN"' in html_text
    assert "Demo Board 上电状态巡检" in html_text
    assert "关键发现" in html_text
    assert "采集信息" in html_text
    assert "通道分析" in html_text
    assert "总体结论" in html_text
    assert "失败" in html_text
    assert "5V0_RAIL" in html_text
    assert "FAN_PWM" in html_text
    assert "data:image/svg+xml;base64," in html_text
    assert "report.css" not in html_text  # CSS is embedded, not linked externally
    assert "<script" not in html_text.lower()
    assert "<link" not in html_text.lower()
    assert not re.search(r'src="https?://', html_text)
    assert "href=\"waveforms/ch4.csv\"" in html_text
    assert "href=\"report.json\"" in html_text
    assert "aria-label=" in html_text


def test_markdown_contains_summary_tables_and_links(tmp_path: Path) -> None:
    _, _, report = _demo_report(tmp_path)
    markdown = render_markdown(report)
    assert markdown.startswith("# Demo Board 上电状态巡检")
    assert "**总体结论：** ❌ 失败" in markdown
    assert "## 关键发现" in markdown
    assert "| 状态 | 检查项 | 实测 | 判据 |" in markdown
    assert "### CH1 · 3V3\\_RAIL — ✅ 通过" in markdown
    assert "### CH4 · FAN\\_PWM — ❌ 失败" in markdown
    assert "（模拟数据）" in markdown
    assert "[原始波形 CSV](waveforms/ch1.csv)" in markdown
    assert "[report.html](report.html)" in markdown
    assert "模拟数据" in markdown


def test_json_schema_and_values(tmp_path: Path) -> None:
    _, _, report = _demo_report(tmp_path)
    payload = json.loads(render_json(report))
    assert payload["schema_version"] == 1
    assert payload["overall"] == "fail"
    assert payload["summary"] == {
        "channels": 4,
        "checks": 16,
        "pass": 14,
        "warn": 1,
        "fail": 1,
        "skip": 0,
    }
    assert payload["instrument"]["simulated"] is True
    assert payload["report"]["title"] == "Demo Board 上电状态巡检"
    assert len(payload["channels"]) == 4
    channel = payload["channels"][0]
    assert channel["files"]["waveform"] == "waveforms/ch1.csv"
    assert channel["checks"][0]["metric"] == "mean_v"
    assert "waveform" in channel and "metrics" in channel
    # Raw sample arrays are deliberately not embedded in report.json.
    assert "voltage_v" not in json.dumps(payload)


def test_write_report_files(tmp_path: Path) -> None:
    _, _, report = _demo_report(tmp_path)
    files = write_report_files(report, tmp_path)
    assert files["html"].name == "report.html"
    assert files["markdown"].name == "report.md"
    assert files["json"].name == "report.json"
    for path in files.values():
        assert path.is_file()
        assert path.read_text(encoding="utf-8")


def test_html_and_markdown_escape_user_text(tmp_path: Path) -> None:
    def mutate(config) -> None:
        config.report.title = "<script>alert('title')</script>"
        config.report.device = "<img src=x onerror=alert(1)>"
        config.channels[0].name = "<b>evil</b>"
        config.channels[0].description = "\"><script>alert(2)</script>"

    _, _, report = _demo_report(tmp_path, mutate)
    html_text = render_html(report)
    assert "<script>alert('title')</script>" not in html_text
    assert "&lt;script&gt;alert(&#x27;title&#x27;)&lt;/script&gt;" in html_text
    assert "<img src=x onerror=alert(1)>" not in html_text
    assert "&lt;b&gt;evil&lt;/b&gt;" in html_text
    assert "<script" not in html_text.lower()
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html_text

    markdown = render_markdown(report)
    assert "<script>" not in markdown
    assert "&lt;script&gt;" in markdown
    assert "<img src=x" not in markdown


def test_report_without_checks_is_info(tmp_path: Path) -> None:
    def mutate(config) -> None:
        for channel in config.channels:
            channel.checks = {}

    _, _, report = _demo_report(tmp_path, mutate)
    assert report.overall == "info"
    html_text = render_html(report)
    assert "未配置检查项" in html_text
    assert "未检查" in html_text
    markdown = render_markdown(report)
    assert "配置中未设置自动检查项" in markdown
