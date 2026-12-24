"""Command-line interface for scope-report."""

from __future__ import annotations

import argparse
import importlib.util
import platform
import re
import sys
from datetime import datetime
from importlib import metadata, resources
from pathlib import Path

from . import __version__
from .analysis import analyze_capture
from .config import (
    AppConfig,
    canonical_driver_name,
    load_builtin_config,
    load_config,
)
from .drivers.factory import open_driver
from .drivers.visa import list_visa_resources
from .errors import ConfigError, ScopeReportError
from .models import AnalysisReport
from .report import write_report_files
from .storage import (
    copy_capture_bundle,
    load_capture_dir,
    save_capture_bundle,
)

STATUS_CLI = {
    "pass": "PASS",
    "warn": "WARN",
    "fail": "FAIL",
    "skip": "SKIP",
    "info": "INFO",
}


def _default_run_dir(config: AppConfig) -> Path:
    label = config.report.device or config.report.title or "scope"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-.-").lower()
    if not slug:
        slug = "scope"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("reports") / f"{slug}-{stamp}"


def _print_config_warnings(config: AppConfig, *, capture_intent: bool = True) -> None:
    for warning in config.warnings():
        if capture_intent or "scope.resource" not in warning:
            print(f"提示: {warning}", file=sys.stderr)


def _apply_capture_overrides(config: AppConfig, args: argparse.Namespace) -> None:
    if args.driver:
        config.scope.driver = canonical_driver_name(args.driver)
    if args.resource is not None:
        config.scope.resource = args.resource.strip()
    if args.no_screenshot:
        config.scope.screenshot = False
    if args.input_dir is not None and config.scope.driver != "csv":
        raise ConfigError("--input-dir 只适用于 csv 驱动")


def _validate_capture_config(config: AppConfig) -> None:
    driver = config.scope.driver
    if driver in {"auto", "rigol", "keysight"} and not config.scope.resource:
        raise ConfigError(
            f"driver={driver} 需要 scope.resource（或 --resource）来连接仪器"
        )
    if driver == "mock":
        missing = [ch.number for ch in config.channels if ch.simulation is None]
        if missing:
            raise ConfigError(
                "mock 驱动要求每个通道都有 simulation 配置；缺少: "
                + ", ".join(f"CH{number}" for number in missing)
            )


def _print_report_summary(
    report: AnalysisReport,
    files: dict[str, Path],
    capture_path: Path | None,
) -> None:
    counts = report.counts()
    print("")
    print("采集结果")
    instrument_line = report.instrument.display_name
    if report.instrument.simulated:
        instrument_line += "（模拟数据）"
    print(f"  仪器    : {instrument_line}")
    for channel in report.channels:
        passed = sum(1 for check in channel.checks if check.status == "pass")
        total = len(channel.checks)
        status = STATUS_CLI.get(channel.verdict, channel.verdict.upper())
        print(
            f"  CH{channel.number:<2}    : {channel.name}  {status}  ({passed}/{total} checks)"
        )
    print(
        f"  总体    : {STATUS_CLI.get(report.overall, report.overall.upper())}  "
        f"({counts['fail']} fail, {counts['warn']} warn, "
        f"{counts['pass']} pass, {counts['skip']} skip)"
    )
    print(f"  HTML    : {files['html']}")
    print(f"  Markdown: {files['markdown']}")
    print(f"  JSON    : {files['json']}")
    if capture_path is not None:
        print(f"  原始采集: {capture_path}")
    for warning in report.warnings:
        print(f"  提示    : {warning}", file=sys.stderr)


def _quality_gate(report: AnalysisReport, fail_on: str) -> int:
    if fail_on == "fail" and report.overall == "fail":
        print("质量门禁未通过：存在 FAIL 项", file=sys.stderr)
        return 2
    if fail_on == "warn" and report.overall in {"fail", "warn"}:
        print("质量门禁未通过：存在 WARN/FAIL 项", file=sys.stderr)
        return 2
    return 0


def _run_capture(
    config: AppConfig,
    out_dir: Path,
    *,
    input_dir: str | None = None,
    fail_on: str = "none",
) -> int:
    _validate_capture_config(config)
    _print_config_warnings(config)
    print(
        f"驱动: {config.scope.driver}"
        + (f" · {config.scope.resource}" if config.scope.resource else ""),
        file=sys.stderr,
    )
    driver = open_driver(config, input_dir=input_dir)
    with driver:
        capture = driver.capture()
    print("采集完成，正在保存原始数据并生成报告…", file=sys.stderr)
    capture_path = save_capture_bundle(capture, out_dir)
    report = analyze_capture(capture, config)
    files = write_report_files(report, out_dir)
    _print_report_summary(report, files, capture_path)
    return _quality_gate(report, fail_on)


def cmd_demo(args: argparse.Namespace) -> int:
    config = (
        load_config(args.config)
        if args.config
        else load_builtin_config("demo")
    )
    config.scope.driver = "mock"
    return _run_capture(
        config,
        Path(args.out).expanduser(),
        fail_on=args.fail_on,
    )


def cmd_capture(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _apply_capture_overrides(config, args)
    out_dir = (
        Path(args.out).expanduser()
        if args.out
        else _default_run_dir(config)
    )
    return _run_capture(
        config,
        out_dir,
        input_dir=args.input_dir,
        fail_on=args.fail_on,
    )


def cmd_analyze(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    input_dir = Path(args.input).expanduser().resolve()
    out_dir = (
        Path(args.out).expanduser().resolve()
        if args.out
        else input_dir
    )
    if input_dir != out_dir:
        copy_capture_bundle(input_dir, out_dir)
    capture = load_capture_dir(out_dir)
    report = analyze_capture(capture, config)
    files = write_report_files(report, out_dir)
    _print_report_summary(report, files, out_dir / "capture.json")
    return _quality_gate(report, args.fail_on)


def cmd_validate_config(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    channels = len(config.channels)
    checks = sum(len(channel.checks) for channel in config.channels)
    print(f"配置有效: {Path(args.config).expanduser()}")
    print(f"  标题: {config.report.title}")
    print(f"  驱动: {config.scope.driver}")
    print(f"  通道: {channels}")
    print(f"  检查项: {checks}")
    for warning in config.warnings():
        print(f"  提示: {warning}")
    return 0


def cmd_init_config(args: argparse.Namespace) -> int:
    target = Path(args.out).expanduser()
    if target.exists() and not args.force:
        raise ConfigError(
            f"文件已存在: {target}。如需覆盖请添加 --force"
        )
    source = (
        resources.files("scope_report")
        .joinpath("resources/example.yaml")
        .read_text(encoding="utf-8")
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    print(f"已写入示例配置: {target}")
    print("下一步：编辑 scope.driver / scope.resource 与通道阈值，然后执行：")
    print(f"  scope-report validate-config {target}")
    print(f"  scope-report capture --config {target}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"scope-report {__version__}")
    print(f"Python {platform.python_version()} · {platform.platform()}")
    packages = [
        ("numpy", "numpy"),
        ("PyYAML", "yaml"),
        ("pyvisa", "pyvisa"),
        ("pyvisa-py", "pyvisa_py"),
    ]
    for distribution, module in packages:
        if importlib.util.find_spec(module) is None:
            print(f"  {distribution:<10} 未安装")
            continue
        try:
            version = metadata.version(distribution)
        except metadata.PackageNotFoundError:
            version = "已安装（版本未知）"
        print(f"  {distribution:<10} {version}")

    if importlib.util.find_spec("pyvisa") is None:
        print("VISA: pyvisa 未安装，实机驱动不可用；可执行 pip install -e '.[visa]'")
    else:
        try:
            found = list_visa_resources()
        except ScopeReportError as exc:
            print(f"VISA: 无法列出资源 — {exc}")
        else:
            if found:
                print("VISA 资源:")
                for resource in found:
                    print(f"  - {resource}")
            else:
                print("VISA: 未发现仪器资源")
    print("驱动状态：mock / csv 可离线使用；rigol 与 keysight 按官方编程手册实现，")
    print("          已在协议模拟器上测试，正式使用前请先用小采集验证真机。")
    return 0


def cmd_list_instruments(args: argparse.Namespace) -> int:
    resources_found = list_visa_resources()
    if not resources_found:
        print("未发现 VISA 资源。")
        print("请检查 USB 线缆/驱动，或直接填写：")
        print("  TCPIP0::<示波器IP>::INSTR")
        print("  tcp://<示波器IP>:5555   （Rigol 原始 SCPI socket）")
        return 0
    for resource in resources_found:
        print(resource)
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    print(f"scope-report {__version__}")
    return 0


def _add_fail_on(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--fail-on",
        choices=("none", "fail", "warn"),
        default="none",
        help="quality gate: exit with code 2 on FAIL (fail) or WARN/FAIL (warn)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scope-report",
        description=(
            "Capture oscilloscope waveforms via SCPI, check thresholds and generate "
            "self-contained hardware status reports."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"scope-report {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    demo = subparsers.add_parser(
        "demo",
        help="run the built-in mock capture and produce a demo report",
        description="Run a fully offline demo using the built-in simulated oscilloscope.",
    )
    demo.add_argument("--config", help="custom simulation config (optional)")
    demo.add_argument(
        "--out",
        default="reports/demo",
        help="output directory (default: reports/demo)",
    )
    _add_fail_on(demo)
    demo.set_defaults(func=cmd_demo)

    capture = subparsers.add_parser(
        "capture",
        help="capture channels, run checks and write a report",
    )
    capture.add_argument("--config", required=True, help="YAML configuration file")
    capture.add_argument("--out", help="output directory")
    capture.add_argument(
        "--driver",
        help="override scope.driver: auto / mock / csv / rigol / keysight",
    )
    capture.add_argument("--resource", help="override scope.resource (VISA address)")
    capture.add_argument(
        "--input-dir",
        help="directory containing channel CSVs (csv driver only)",
    )
    capture.add_argument(
        "--no-screenshot",
        action="store_true",
        help="do not request a scope screenshot",
    )
    _add_fail_on(capture)
    capture.set_defaults(func=cmd_capture)

    analyze = subparsers.add_parser(
        "analyze",
        help="re-analyze an existing capture bundle with a config",
    )
    analyze.add_argument("--config", required=True, help="YAML configuration file")
    analyze.add_argument(
        "--input",
        required=True,
        help="capture directory containing capture.json",
    )
    analyze.add_argument(
        "--out",
        help="output directory (defaults to --input)",
    )
    _add_fail_on(analyze)
    analyze.set_defaults(func=cmd_analyze)

    validate = subparsers.add_parser(
        "validate-config",
        help="validate a YAML configuration without connecting",
    )
    validate.add_argument("config")
    validate.set_defaults(func=cmd_validate_config)

    init_config = subparsers.add_parser(
        "init-config",
        help="write the example configuration to a file",
    )
    init_config.add_argument(
        "--out",
        default="scope-report.yaml",
        help="destination file (default: scope-report.yaml)",
    )
    init_config.add_argument("--force", action="store_true", help="overwrite")
    init_config.set_defaults(func=cmd_init_config)

    doctor = subparsers.add_parser(
        "doctor",
        help="show environment, optional dependencies and VISA resources",
    )
    doctor.set_defaults(func=cmd_doctor)

    list_instruments = subparsers.add_parser(
        "list-instruments",
        help="list VISA resources visible to pyvisa",
    )
    list_instruments.set_defaults(func=cmd_list_instruments)

    version = subparsers.add_parser("version", help="print the tool version")
    version.set_defaults(func=cmd_version)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except ScopeReportError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
