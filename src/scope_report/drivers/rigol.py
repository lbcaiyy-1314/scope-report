"""Rigol DS1000Z / MSO1000Z / DS1000Z-E SCPI driver.

The implementation follows Rigol's programming guide for the 1000Z family:
byte waveforms are converted with
``volts = (raw - YORigin - YREFerence) * YINCrement`` and RAW transfers are
read in chunks of at most 250,000 points.  It has been exercised against a
wire-level simulator in the test-suite, not yet against lab hardware.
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

_MODEL_PATTERN = re.compile(r"^(?:DS|MSO)1\d{3}Z(?:-E)?(?:-S)?(?:\s*Plus)?", re.I)
_MAX_CHUNK_POINTS = 250_000


def is_rigol_ds1000z_model(model: str) -> bool:
    return bool(_MODEL_PATTERN.match(model.strip()))


@dataclass(slots=True)
class RigolPreamble:
    points: int
    x_increment: float
    x_origin: float
    x_reference: float
    y_increment: float
    y_origin: float
    y_reference: float

    @classmethod
    def from_reply(cls, reply: str) -> "RigolPreamble":
        fields = [field.strip() for field in reply.strip().split(",")]
        if len(fields) != 10:
            raise DriverError(f"无法解析 Rigol 波形 preamble: {reply!r}")
        try:
            points = int(float(fields[2]))
            x_increment = float(fields[4])
            x_origin = float(fields[5])
            x_reference = float(fields[6])
            y_increment = float(fields[7])
            y_origin = float(fields[8])
            y_reference = float(fields[9])
        except ValueError as exc:
            raise DriverError(f"无法解析 Rigol 波形 preamble: {reply!r}") from exc
        if points <= 0:
            raise DriverError(f"Rigol 返回的波形点数为 {points}")
        if x_increment <= 0:
            raise DriverError("Rigol 返回的 X 增量无效")
        return cls(
            points=points,
            x_increment=x_increment,
            x_origin=x_origin,
            x_reference=x_reference,
            y_increment=y_increment,
            y_origin=y_origin,
            y_reference=y_reference,
        )


class RigolDS1000ZDriver(ScopeDriver):
    """Capture calibrated waveforms and screenshots from Rigol 1000Z scopes."""

    driver_name = "rigol"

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
            driver="rigol",
            simulated=False,
        )
        if "RIGOL" not in instrument.manufacturer.upper():
            self.close()
            raise DriverError(
                "当前仪器不是 Rigol 示波器（*IDN? = "
                f"{idn!r}）。如为其他品牌，请改用对应驱动或离线 CSV 模式。"
            )
        if not is_rigol_ds1000z_model(instrument.model):
            self.close()
            raise DriverError(
                "Rigol 驱动仅支持 DS1000Z / MSO1000Z / DS1000Z-E 系列；"
                f"当前型号为 {instrument.model!r}。其他型号请先导出 CSV，"
                "或在 scope_report/drivers 下新增驱动。"
            )
        if self.config.scope.apply_settings:
            # Clear stale instrument errors before applying our settings.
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
            raise DriverError("Rigol 驱动尚未连接")
        return self._transport

    def _write(self, command: str) -> None:
        self._require_transport().write(command)

    def _query(self, command: str) -> str:
        return self._require_transport().query(command)

    def _read_block(self) -> bytes:
        return read_binary_block(self._require_transport())

    def _query_block(self, command: str) -> bytes:
        self._write(command)
        return self._read_block()

    # ------------------------------------------------------------------ settings
    def _apply_channel_settings(self, channel: ChannelConfig) -> None:
        number = channel.number
        if channel.probe_ratio is not None:
            self._write(f":CHAN{number}:PROBe {scpi_number(channel.probe_ratio)}")
        if channel.coupling is not None:
            self._write(f":CHAN{number}:COUPling {channel.coupling}")
        if channel.vertical_scale_v_per_div is not None:
            self._write(
                f":CHAN{number}:SCALe {scpi_number(channel.vertical_scale_v_per_div)}"
            )
        if channel.vertical_offset_v is not None:
            self._write(
                f":CHAN{number}:OFFSet {scpi_number(channel.vertical_offset_v)}"
            )
        if channel.bandwidth_limit is not None:
            self._write(
                f":CHAN{number}:BWLimit "
                + ("20M" if channel.bandwidth_limit else "OFF")
            )
        self._write(f":CHAN{number}:DISPlay ON")
        timebase = (
            channel.timebase_s_per_div
            if channel.timebase_s_per_div is not None
            else self.config.acquisition.timebase_s_per_div
        )
        if timebase is not None:
            self._write(f":TIMebase:MAIN:SCALe {scpi_number(timebase)}")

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
                f":CHAN{number}:SCALe?"
            ),
            "vertical_offset_v": self._safe_query_float(
                f":CHAN{number}:OFFSet?"
            ),
            "probe_ratio": self._safe_query_float(f":CHAN{number}:PROBe?"),
            "timebase_s_per_div": self._safe_query_float(
                ":TIMebase:MAIN:SCALe?"
            ),
        }
        for key, value in values.items():
            if value is not None:
                settings[key] = value
        try:
            coupling = self._query(f":CHAN{number}:COUPling?")
            if coupling:
                settings["coupling"] = coupling
        except DriverError:
            pass
        try:
            bandwidth = self._query(f":CHAN{number}:BWLimit?").strip().upper()
            if bandwidth in {"ON", "1", "TRUE", "20M"}:
                settings["bandwidth_limit"] = True
            elif bandwidth in {"OFF", "0", "FALSE"}:
                settings["bandwidth_limit"] = False
        except DriverError:
            pass
        settings["source"] = "rigol"
        return settings

    # ------------------------------------------------------------------ waveform read
    def _choose_window(
        self, preamble: RigolPreamble
    ) -> tuple[int, int]:
        total = int(preamble.points)
        limit = int(self.config.acquisition.max_points)
        if limit == 0 or total <= limit:
            return 1, total
        reference = int(round(preamble.x_reference))
        if 1 <= reference <= total:
            start = max(1, reference - limit // 2)
        else:
            start = 1
        stop = min(total, start + limit - 1)
        start = max(1, stop - limit + 1)
        return start, stop

    def _read_waveform(self, channel: ChannelConfig) -> Waveform:
        mode = "RAW" if self.config.acquisition.mode == "raw" else "NORM"
        self._write(f":WAV:SOUR CHAN{channel.number}")
        self._write(f":WAV:MODE {mode}")
        self._write(":WAV:FORM BYTE")
        preamble = RigolPreamble.from_reply(self._query(":WAV:PRE?"))
        start, stop = self._choose_window(preamble)

        raw_chunks: list[bytes] = []
        position = start
        while position <= stop:
            chunk_stop = min(stop, position + _MAX_CHUNK_POINTS - 1)
            self._write(f":WAV:STAR {position}")
            self._write(f":WAV:STOP {chunk_stop}")
            chunk = self._query_block(":WAV:DATA?")
            expected = chunk_stop - position + 1
            if len(chunk) != expected:
                raise DriverError(
                    f"Rigol 返回的波形点数不符：期望 {expected}，实际 {len(chunk)}"
                )
            raw_chunks.append(chunk)
            position = chunk_stop + 1

        raw = np.frombuffer(b"".join(raw_chunks), dtype=np.uint8).astype(float)
        if raw.size == 0:
            raise DriverError("Rigol 未返回任何波形数据")
        voltage = (
            raw - preamble.y_origin - preamble.y_reference
        ) * preamble.y_increment
        indices = np.arange(start - 1, start - 1 + raw.size, dtype=float)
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
            raise DriverError(f"Rigol 波形数据无效: {exc}") from exc

    # ------------------------------------------------------------------ screenshots
    def _flush_errors_quietly(self) -> None:
        try:
            self._drain_errors()
        except DriverError:
            pass

    def _capture_screenshot(self) -> Screenshot | None:
        try:
            image = self._query_block(":DISP:DATA? ON,OFF,PNG")
        except DriverError as first_error:
            self._flush_errors_quietly()
            try:
                image = self._query_block(":DISP:DATA?")
            except DriverError:
                self._flush_errors_quietly()
                self.warnings.append(
                    f"示波器截屏失败，已跳过: {first_error}"
                )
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
        elif self.config.scope.stop_before_read or self.config.acquisition.mode == "raw":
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
