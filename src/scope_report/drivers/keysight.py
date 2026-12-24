"""Experimental Keysight/Agilent InfiniiVision SCPI driver.

Commands and scaling follow Keysight's InfiniiVision programmer's guide:
``voltage = (data - YREFerence) * YINCrement + YORigin``.
Waveform point count is left at the instrument's current setting.  This
driver has been tested against a protocol simulator, not lab hardware.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..config import AppConfig, ChannelConfig
from ..errors import DriverError
from ..images import sniff_image_mime
from ..models import CapturedChannel, InstrumentInfo, Screenshot, Waveform
from .base import ScopeDriver, Transport, read_binary_block, scpi_number
from .visa import VisaTransport

_INFINIIVISION_X_PATTERN = re.compile(r"^(?:DSO|MSO)-?X|^EDUX", re.I)
_KEYSIGHT_MANUFACTURERS = ("KEYSIGHT", "AGILENT")


def looks_like_keysight_infinivision_x(model: str) -> bool:
    return bool(_INFINIIVISION_X_PATTERN.match(model.strip()))


@dataclass(slots=True)
class KeysightPreamble:
    points: int
    x_increment: float
    x_origin: float
    x_reference: float
    y_increment: float
    y_origin: float
    y_reference: float

    @classmethod
    def from_reply(cls, reply: str) -> "KeysightPreamble":
        fields = [field.strip() for field in reply.strip().split(",")]
        if len(fields) != 10:
            raise DriverError(f"无法解析 Keysight 波形 preamble: {reply!r}")
        try:
            points = int(float(fields[2]))
            x_increment = float(fields[4])
            x_origin = float(fields[5])
            x_reference = float(fields[6])
            y_increment = float(fields[7])
            y_origin = float(fields[8])
            y_reference = float(fields[9])
        except ValueError as exc:
            raise DriverError(f"无法解析 Keysight 波形 preamble: {reply!r}") from exc
        if points <= 0:
            raise DriverError(f"Keysight 返回的波形点数为 {points}")
        if x_increment <= 0:
            raise DriverError("Keysight 返回的 X 增量无效")
        return cls(
            points=points,
            x_increment=x_increment,
            x_origin=x_origin,
            x_reference=x_reference,
            y_increment=y_increment,
            y_origin=y_origin,
            y_reference=y_reference,
        )


class KeysightInfiniiVisionDriver(ScopeDriver):
    """Capture calibrated waveforms and screenshots from InfiniiVision scopes."""

    driver_name = "keysight"

    def __init__(
        self,
        config: AppConfig,
        transport: Transport | None = None,
    ) -> None:
        super().__init__(config)
        self._transport = transport

    # ------------------------------------------------------------------ lifecycle
    def connect(self) -> InstrumentInfo:
        if self._transport is None:
            self._transport = VisaTransport(
                self.config.scope.resource,
                timeout_ms=self.config.scope.timeout_ms,
            )
        try:
            idn = self._transport.query("*IDN?")
        except DriverError:
            self._transport.close()
            self._transport = None
            raise
        instrument = InstrumentInfo.from_idn(
            idn,
            resource=getattr(
                self._transport, "resource_name", self.config.scope.resource
            ),
            driver="keysight",
            simulated=False,
        )
        manufacturer = instrument.manufacturer.upper()
        if not any(name in manufacturer for name in _KEYSIGHT_MANUFACTURERS):
            self.close()
            raise DriverError(
                "当前仪器不是 Keysight/Agilent 示波器（*IDN? = "
                f"{idn!r}）。如为其他品牌，请改用对应驱动或离线 CSV 模式。"
            )
        if not looks_like_keysight_infinivision_x(instrument.model):
            self.warnings.append(
                f"型号 {instrument.model!r} 不在已知 InfiniiVision X 系列范围内；"
                "命令可能不兼容，请先用小配置验证。"
            )
        if self.config.scope.apply_settings:
            self._transport.write("*CLS")
        return instrument

    def after_capture(self) -> None:
        if self.config.scope.resume_after_capture:
            self._write(":RUN")

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    # ------------------------------------------------------------------ transports
    def _require_transport(self) -> Transport:
        if self._transport is None:
            raise DriverError("Keysight 驱动尚未连接")
        return self._transport

    def _write(self, command: str) -> None:
        self._require_transport().write(command)

    def _query(self, command: str) -> str:
        return self._require_transport().query(command)

    def _query_block(self, command: str) -> bytes:
        self._write(command)
        return read_binary_block(self._require_transport())

    # ------------------------------------------------------------------ settings
    def _apply_channel_settings(self, channel: ChannelConfig) -> None:
        number = channel.number
        if channel.probe_ratio is not None:
            self._write(f":CHANnel{number}:PROBe {scpi_number(channel.probe_ratio)}")
        if channel.coupling is not None:
            self._write(f":CHANnel{number}:COUPling {channel.coupling}")
        if channel.vertical_scale_v_per_div is not None:
            self._write(
                f":CHANnel{number}:SCALe {scpi_number(channel.vertical_scale_v_per_div)}"
            )
        if channel.vertical_offset_v is not None:
            self._write(
                f":CHANnel{number}:OFFSet {scpi_number(channel.vertical_offset_v)}"
            )
        if channel.bandwidth_limit is not None:
            self.warnings.append(
                f"CH{number}: Keysight 驱动暂不设置带宽限制，保持示波器当前设置"
            )
        self._write(f":CHANnel{number}:DISPlay ON")
        timebase = (
            channel.timebase_s_per_div
            if channel.timebase_s_per_div is not None
            else self.config.acquisition.timebase_s_per_div
        )
        if timebase is not None:
            self._write(f":TIMebase:SCALe {scpi_number(timebase)}")

    def _drain_errors(self) -> list[str]:
        errors: list[str] = []
        for _ in range(32):
            response = self._query(":SYSTem:ERRor?")
            if not response:
                break
            code_text = response.split(",", 1)[0].strip()
            try:
                code = int(float(code_text))
            except ValueError:
                errors.append(response)
                break
            if code == 0:
                break
            errors.append(response)
        return errors

    def _check_errors(self, context: str) -> None:
        errors = self._drain_errors()
        if errors:
            raise DriverError(f"{context} 时仪器报错: " + "; ".join(errors))

    def _safe_query_float(self, command: str) -> float | None:
        try:
            return float(self._query(command))
        except (DriverError, ValueError):
            return None

    def _read_settings(self, channel: ChannelConfig) -> dict[str, Any]:
        number = channel.number
        settings: dict[str, Any] = {}
        values = {
            "vertical_scale_v_per_div": self._safe_query_float(
                f":CHANnel{number}:SCALe?"
            ),
            "vertical_offset_v": self._safe_query_float(
                f":CHANnel{number}:OFFSet?"
            ),
            "probe_ratio": self._safe_query_float(f":CHANnel{number}:PROBe?"),
            "timebase_s_per_div": self._safe_query_float(":TIMebase:SCALe?"),
        }
        for key, value in values.items():
            if value is not None:
                settings[key] = value
        try:
            coupling = self._query(f":CHANnel{number}:COUPling?")
            if coupling:
                settings["coupling"] = coupling
        except DriverError:
            pass
        settings["source"] = "keysight"
        return settings

    # ------------------------------------------------------------------ waveform read
    def _read_waveform(self, channel: ChannelConfig) -> Waveform:
        self._write(f":WAVeform:SOURce CHANnel{channel.number}")
        self._write(":WAVeform:FORMat BYTE")
        self._write(":WAVeform:UNSigned ON")
        preamble = KeysightPreamble.from_reply(
            self._query(":WAVeform:PREamble?")
        )
        payload = self._query_block(":WAVeform:DATA?")
        if len(payload) != preamble.points:
            raise DriverError(
                f"Keysight 返回的波形点数不符：preamble 为 "
                f"{preamble.points}，实际 {len(payload)}"
            )
        raw = np.frombuffer(payload, dtype=np.uint8).astype(float)
        voltage = (
            raw - preamble.y_reference
        ) * preamble.y_increment + preamble.y_origin
        indices = np.arange(raw.size, dtype=float)
        time_s = preamble.x_origin + (
            indices - preamble.x_reference
        ) * preamble.x_increment
        try:
            return Waveform(
                time_s,
                voltage,
                sample_rate_hz=1.0 / preamble.x_increment,
            )
        except ValueError as exc:
            raise DriverError(f"Keysight 波形数据无效: {exc}") from exc

    # ------------------------------------------------------------------ screenshots
    def _flush_errors_quietly(self) -> None:
        try:
            self._drain_errors()
        except DriverError:
            pass

    def _capture_screenshot(self) -> Screenshot | None:
        try:
            image = self._query_block(":DISPlay:DATA? PNG")
        except DriverError as first_error:
            self._flush_errors_quietly()
            try:
                image = self._query_block(":DISPlay:DATA?")
            except DriverError:
                self._flush_errors_quietly()
                self.warnings.append(f"示波器截屏失败，已跳过: {first_error}")
                return None
        mime = sniff_image_mime(image, fallback="image/png")
        if mime == "application/octet-stream":
            self.warnings.append("示波器截屏返回的不是可识别的图片，已跳过")
            return None
        return Screenshot(data=image, mime=mime, simulated=False)

    # ------------------------------------------------------------------ capture
    def _reacquire(self) -> None:
        if self.config.scope.reacquire:
            self._write(":RUN")
            if self.config.scope.settle_s > 0:
                time.sleep(self.config.scope.settle_s)
            self._write(":STOP")
        elif self.config.scope.stop_before_read:
            self._write(":STOP")

    def capture_channel(self, channel: ChannelConfig) -> CapturedChannel:
        if self.config.scope.apply_settings:
            self._apply_channel_settings(channel)
            self._check_errors(f"配置 CH{channel.number}")
        self._reacquire()
        waveform = self._read_waveform(channel)
        settings = self._read_settings(channel)
        screenshot = self._capture_screenshot() if self.config.scope.screenshot else None
        return CapturedChannel(
            number=channel.number,
            name=channel.name,
            description=channel.description,
            color=channel.color,
            waveform=waveform,
            settings=settings,
            screenshot=screenshot,
        )
