# scope-report

把示波器抓到的波形变成硬件工程师可以直接看的设备状态报告。

![Python](https://img.shields.io/badge/python-3.10%2B-3776ab)
![License](https://img.shields.io/badge/license-MIT-green)
[![CI](https://github.com/lbcaiyy-1314/scope-report/actions/workflows/ci.yml/badge.svg)](https://github.com/lbcaiyy-1314/scope-report/actions/workflows/ci.yml)

`scope-report` 通过 SCPI / PyVISA 从示波器抓取通道波形，自动测量电压、纹波、频率、占空比、上升/下降时间等指标，按 YAML 中定义的阈值给出 **PASS / WARN / FAIL**，最后生成一份自包含的 HTML 报告（内嵌波形图、检查表和示波器截屏）、Markdown 摘要和 JSON 数据。

项目自带模拟器和离线 CSV 驱动：**没有示波器也能跑通完整流程**，方便先看报告效果、写测试或在 CI 中回归。

![报告预览](assets/report-preview.png)

> **真机状态说明**
>
> - `mock`、`csv` 驱动：已完成离线测试。
> - `rigol` 驱动（DS1000Z / MSO1000Z / DS1000Z-E）：按 Rigol 官方编程手册实现，已通过协议级模拟器测试，**尚未在真机上完成联调**。
> - `keysight` 驱动（InfiniiVision X 系列，实验性）：按 Keysight 官方编程手册实现，已通过协议级模拟器测试，**尚未在真机上完成联调**。
>
> 第一次连接真机请先跑通道数较少、阈值较宽松的配置，并与示波器自带测量值核对。

## 特性

- 抓取：SCPI 波形、通道设置、时基、示波器截屏；支持 VISA（LAN/USB）和 Rigol 原始 SCPI socket。
- 分析：均值、有效值、峰峰值/纹波、交流有效值、频率、周期、高低电平台阶、占空比、10–90% 上升/下降时间、过冲、下冲。
- 判定：通道和指标级阈值检查，支持硬阈值（FAIL）与建议阈值（WARN），以及 `SKIP` 处理。
- 报告：单个 HTML 文件即可离线查看；另有 Markdown 和 JSON。
- 输出目录会同时保存原始波形 CSV、截屏和 `capture.json`，可用新的阈值重新分析。
- 模拟器、CSV 导入、CLI 质量门禁、pytest 测试、GitHub Actions 工作流均已准备好。

数据流：

```text
SCPI 仪器 / mock 模拟器 / CSV 文件
        │
        ▼
capture.json + waveforms/*.csv + screenshots/*
        │
        ▼
测量 + 阈值检查
        │
        ├── report.html
        ├── report.md
        └── report.json
```

## 快速开始（不需要示波器）

要求 Python 3.10+。

```bash
git clone https://github.com/lbcaiyy-1314/scope-report.git
cd scope-report

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"          # 或仅 pip install .

scope-report demo --out reports/demo
```

打开 `reports/demo/report.html` 即可查看示例报告；仓库里也保存了一份生成好的示例：[examples/demo-report/report.html](examples/demo-report/report.html)。

示例故意注入了 1 项纹波警告和 1 项 PWM 占空比失败，用来展示 PASS / WARN / FAIL 的全部效果。报告顶部的“模拟数据”提示会明确标出来源。

## 连接真实示波器

```bash
pip install -e ".[visa]"
scope-report doctor
scope-report list-instruments
```

`doctor` 会显示 Python、依赖、pyvisa/pyvisa-py 版本和可见的 VISA 资源；`list-instruments` 只列出资源地址。

生成一份配置模板并修改：

```bash
scope-report init-config --out my-scope.yaml
# 编辑 scope.driver / scope.resource、通道名、波形类型和 checks
scope-report validate-config my-scope.yaml
scope-report capture --config my-scope.yaml --out reports/run1 --fail-on fail
```

配置里 `scope.resource` 常用写法：

```text
TCPIP0::192.168.1.50::INSTR        # LAN（VXI-11 / LXI）
USB0::0x1AB1::...::INSTR           # USB-TMC
tcp://192.168.1.50:5555            # Rigol 原始 SCPI socket
```

`scope.driver` 可以显式指定 `rigol` / `keysight` / `csv` / `mock`，也可以设为 `auto`，由 `*IDN?` 自动识别 Rigol 1000Z 系列或 Keysight InfiniiVision X 系列。

> 当前的实现**不修改触发设置**：脚本只按配置修改通道垂直设置和时基（当 `scope.apply_settings: true` 时），触发条件沿用示波器当前设置。建议手动把触发设为 AUTO 或先调好稳定触发。
>
> Rigol 驱动默认使用屏幕/常规点数；`acquisition.mode: raw` 会按手册要求先 STOP，再以 250,000 点为块读取 RAW 存储深度数据。使用 RAW 前请正确设置示波器的存储深度和时基。Keysight 驱动暂时不修改传输点数，沿用仪器当前设置。

## 支持范围

| driver | 仪器/输入 | 状态 | 说明 |
| --- | --- | --- | --- |
| `mock` | 内置模拟器 | 已验证 | 用于 demo、文档和测试 |
| `csv` | 每通道一个 CSV | 已验证 | 无需仪器，支持时间/电压列及表头单位 |
| `rigol` | DS1000Z / MSO1000Z / DS1000Z-E | 协议模拟测试通过，真机待验证 | 波形、通道设置、时基、截屏 |
| `keysight` | InfiniiVision X 系列 | 实验性，真机待验证 | 不修改波形点数；带宽限制设置未实现 |
| `auto` | 自动识别 | — | 通过 `*IDN?` 选择驱动 |

## 报告说明

每次 `capture` 会生成：

```text
reports/run1/
├── report.html            # 自包含报告：内嵌 SVG 波形和截屏（base64）
├── report.md              # 适合贴到 PR / issue 的摘要
├── report.json            # 机器可读的指标、检查结果和元数据
├── capture.json           # 原始采集元数据
├── waveforms/
│   └── ch1.csv ...        # time_s,voltage_v
└── screenshots/
    └── ch1.png ...        # 仪器截屏（mock 为生成图）
```

- HTML 不依赖外部 CSS、字体或 CDN，可以直接发送或归档。
- 报告包含：总体结论、关键发现、仪器信息、每通道波形、完整检查表、其他测量、可展开的示波器截屏、原始文件链接。
- 从真实仪器采集的报告会保留连接地址和序列号。**把真实报告提交到公开仓库前请先脱敏**（IP、序列号、板卡名称、截图等）。
- 模拟器生成的报告会在顶部显示“模拟数据”，不会冒充真实测量。

## 配置

完整示例见 [configs/example.yaml](configs/example.yaml)；`scope-report init-config` 会写出同一份模板。

### 顶层结构

| 字段 | 说明 |
| --- | --- |
| `schema_version` | 当前为 `1` |
| `report.title` / `device` / `operator` / `notes` | 报告封面信息 |
| `scope.driver` | `auto` / `mock` / `csv` / `rigol` / `keysight` |
| `scope.resource` | VISA 资源或 `tcp://host:port` |
| `scope.timeout_ms` | VISA 超时，默认 5000 |
| `scope.screenshot` | 是否抓取截屏，默认 `true` |
| `scope.apply_settings` | 是否按配置修改垂直档位、偏置、耦合、探头比、带宽限制、时基，默认 `false` |
| `scope.reacquire` | 每个通道读取前是否 RUN + 等待 + STOP，默认 `true` |
| `scope.settle_s` | RUN 后等待时间，默认 0.2 s |
| `scope.resume_after_capture` | 全部通道完成后是否重新 RUN |
| `acquisition.mode` | `normal` 或 `raw` |
| `acquisition.max_points` | 最大读取点数；`0` 表示不限制 |
| `acquisition.timebase_s_per_div` | 未在通道上单独指定时使用的时基 |

每个通道（`channels[]`）：

| 字段 | 说明 |
| --- | --- |
| `number` | 通道号，必填且不能重复 |
| `name` / `description` / `color` | 报告展示信息；`color` 为 `#RRGGBB` |
| `signal_type` | `auto`（默认）/ `dc` / `periodic` |
| `probe_ratio` / `coupling` / `bandwidth_limit` | 探头比、耦合方式、带宽限制（仅 `apply_settings` 或 mock 时体现） |
| `vertical_scale_v_per_div` / `vertical_offset_v` | 垂直档位和偏置 |
| `timebase_s_per_div` | 通道覆盖时基 |
| `checks` | 指标阈值检查，见下文 |
| `simulation` | mock 驱动用的信号定义 |
| `csv_file` | csv 驱动的输入文件，默认 `ch{number}.csv` |

### checks 语法

```yaml
checks:
  mean_v:
    min: 3.20
    max: 3.40
    label: "3.3 V 输出精度"
  vpp_mv:
    max: 120
    warn_max: 80
    label: "输出纹波"
  duty_pct:
    min: 45
    max: 55
```

- `min` / `max`：硬阈值，超限为 **FAIL**。
- `warn_min` / `warn_max`：建议阈值；在硬阈值内但超出建议范围为 **WARN**。
- 至少要有一个阈值；`warn_min` 不能低于 `min`，`warn_max` 不能高于 `max`。
- 指标没有计算出来时（例如把频率检查放在 `signal_type: dc` 的通道上），结果为 **SKIP**，不会误报为通过。

可用指标：

| 指标 key | 含义 | 单位 |
| --- | --- | --- |
| `mean_v` | 平均电压 | V |
| `rms_v` | 有效值 | V |
| `min_v` / `max_v` | 最小/最大电压 | V |
| `vpp_mv` | 峰峰值 / 纹波 | mV |
| `ac_rms_mv` | 交流有效值（标准差） | mV |
| `frequency_khz` | 频率 | kHz |
| `period_us` | 周期 | µs |
| `vhigh_v` / `vlow_v` | 高低电平台阶估计（P98 / P2） | V |
| `amplitude_v` | 高低电平之差 | V |
| `duty_pct` | 占空比 | % |
| `rise_ns` / `fall_ns` | 10–90% / 90–10% 转换时间 | ns |
| `overshoot_pct` / `undershoot_pct` | 过冲 / 下冲 | % |

关于 `signal_type`：

- `dc`：只计算电压类指标，不做频率/占空比判定。
- `periodic`：计算全部可用指标；即使波形采样不足导致某项无法计算，也返回 SKIP。
- `auto`：峰峰值大于 `max(50 mV, 均值绝对值的 20%)` 时尝试按周期信号分析；电源轨通常应显式写 `dc`。

### CSV 输入

每通道一个两列 CSV；第一列时间、第二列电压：

```csv
time_s,voltage_v
0,3.290
0.000001,3.310
```

也支持带单位的表头，例如 `Time (ms),Voltage (mV)`，以及分号/制表符分隔。没有表头时按秒和伏特处理。强制按周期信号分析（`signal_type: periodic`）时，注意采样率对边沿测量的限制。

### mock 模拟器

`simulation.kind` 支持 `dc_rail`、`square`、`sine`。主要参数：

- `dc_rail`：`mean_v`、`ripple_mv`（峰峰值）、`ripple_freq_hz`、`noise_mv`（RMS）。
- `square`：`low_v`、`high_v`、`frequency_hz`、`duty_cycle`、`rise_s`、`fall_s`、`phase_cycles`。
- `sine`：`offset_v`、`amplitude_v`、`frequency_hz`。
- 通用：`sample_rate_hz`、`duration_s`（或 `samples`）、`noise_mv`、`seed`。

完整演示见 [configs/demo.yaml](configs/demo.yaml)。

## CLI 命令

| 命令 | 作用 |
| --- | --- |
| `scope-report demo [--out DIR]` | 使用内置模拟器生成演示报告 |
| `scope-report capture --config FILE [--out DIR]` | 抓取并生成报告 |
| `scope-report analyze --config FILE --input DIR [--out DIR]` | 用新的阈值重新分析已有采集包 |
| `scope-report validate-config FILE` | 校验 YAML，不连接仪器 |
| `scope-report init-config --out FILE` | 写出示例配置 |
| `scope-report doctor` | 检查依赖和 VISA 资源 |
| `scope-report list-instruments` | 列出 VISA 资源 |
| `scope-report version` | 显示版本 |

`capture` 的常用覆盖参数：

- `--driver`：覆盖 `scope.driver`
- `--resource`：覆盖 `scope.resource`
- `--no-screenshot`：不抓取截屏
- `--input-dir`：`csv` 驱动使用，指定 CSV 所在目录
- `--fail-on fail|warn`：存在 FAIL（或 WARN/FAIL）时以退出码 2 结束，适合 CI 质量门禁

### 在 GitHub Actions 中使用

```yaml
- name: Capture hardware status
  run: scope-report capture --config scope.yaml --out reports/run --fail-on fail

- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: scope-report
    path: reports/run
```

仓库中的 [.github/workflows/ci.yml](.github/workflows/ci.yml) 会运行测试、生成演示报告并上传 artifact；[.github/workflows/pages.yml](.github/workflows/pages.yml) 在手动运行后会部署演示报告。启用 Pages 时把 Source 设为 **GitHub Actions** 即可。

## 已知限制

- 测量值是**根据采样波形在本地计算**的，不是示波器内置“自动测量”项目的原样读取；高精度时序（特别是上升/下降时间）受采样率和 `timebase` 影响。报告会显示采样率和点数，便于判断。
- 自动识别周期信号只适用于默认启发式场合；电源轨、PWM、时钟建议在配置中显式写 `signal_type`。
- `scope.apply_settings` 当前不包含触发源/触发电平/触发沿；脚本不会调整也不读取触发配置。
- Rigol RAW 模式只读取 `max_points` 指定的窗口，窗口默认围绕 preamble 的 X 参考点；需要完整存储深度时设 `max_points: 0`，同时留意文件大小和传输时间。
- Rigol 1000Z 系列不同固件对截屏/缩放细节可能有差异；截屏失败不会中断波形采集，会在报告中显示提示。
- Keysight 驱动目前为实验性：不设置传输点数，也不支持自动设置带宽限制，未知型号会给出警告。
- 本项目用于工程巡检和回归辅助，不替代正式电气规格测试。

## 开发与测试

```bash
pip install -e ".[dev]"
pytest -q
ruff check src tests
```

测试中包含：

- 波形测量（直流电源轨、1 MHz 时钟、25 kHz PWM、正弦、常量信号）
- 阈值检查/跳过/预警/失败
- CSV 读写与单位换算
- capture 包存取与路径穿越防护
- Rigol / Keysight 协议级模拟传输、分块读取、换算和截屏
- CLI、HTML/Markdown/JSON 报告

驱动接口在 `src/scope_report/drivers/base.py`。新增品牌时实现 `ScopeDriver.connect` 和 `capture_channel`，并按需复用 `drivers/visa.py` 和 `drivers/base.py` 的二进制块读取函数。

项目结构：

```text
src/scope_report/
├── cli.py              # 命令行
├── config.py           # YAML 解析与校验
├── metrics.py          # 波形测量
├── analysis.py         # 阈值检查与报告模型
├── report.py           # HTML/Markdown/JSON
├── charts.py           # 自包含 SVG
├── storage.py          # 采集包读写
├── csv_io.py           # CSV 波形读写
└── drivers/            # mock / csv / rigol / keysight
```

## English quickstart

`scope-report` captures oscilloscope waveforms over SCPI/VISA, measures voltage and timing metrics, checks YAML thresholds, and writes a self-contained HTML report plus Markdown and JSON.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
scope-report demo --out reports/demo
open reports/demo/report.html
```

For a real instrument install the optional VISA dependencies (`pip install -e ".[visa]"`), edit `scope.resource` in a config created with `scope-report init-config --out scope.yaml`, verify it with `scope-report validate-config scope.yaml`, then run `scope-report capture --config scope.yaml --out reports/run`.

Supported drivers: `mock`, `csv`, Rigol DS1000Z/MSO1000Z (protocol-tested, hardware verification pending), and experimental Keysight InfiniiVision X. Report labels are currently in Chinese; the CLI and configuration keys are English.

## License

[MIT](LICENSE)
