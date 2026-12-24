"""Shared driver interfaces and SCPI binary block helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Protocol

from ..config import AppConfig, ChannelConfig
from ..errors import DriverError
from ..models import CapturedChannel, CaptureResult, InstrumentInfo


class Transport(Protocol):
    """Minimal message-based transport used by SCPI drivers."""

    def write(self, command: str) -> None: ...

    def query(self, command: str) -> str: ...

    def read_bytes(self, count: int, break_on_termchar: bool = False) -> bytes: ...

    def consume_terminator(self) -> None: ...

    def close(self) -> None: ...


def read_binary_block(transport: Transport) -> bytes:
    """Read an IEEE 488.2 definite-length binary block (``#<n><len><data>``)."""
    header = transport.read_bytes(2)
    if len(header) != 2 or header[:1] != b"#":
        snippet = repr(header[:2])
        raise DriverError(f"仪器返回了无效的二进制数据块头: {snippet}")
    try:
        length_digits = int(header[1:2].decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DriverError(f"无法解析二进制块长度位数: {header!r}") from exc
    if length_digits <= 0 or length_digits > 9:
        raise DriverError("不支持不定长或超过 9 位的 SCPI 数据块")
    length_text = transport.read_bytes(length_digits)
    if len(length_text) != length_digits:
        raise DriverError("读取 SCPI 数据块长度时连接中断")
    try:
        length = int(length_text.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DriverError(f"无法解析 SCPI 数据块长度: {length_text!r}") from exc
    payload = transport.read_bytes(length)
    if len(payload) != length:
        raise DriverError(
            f"二进制数据块读取不完整：期望 {length} 字节，实际 {len(payload)} 字节"
        )
    transport.consume_terminator()
    return payload


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def scpi_number(value: float) -> str:
    """Format a number for SCPI without unnecessary trailing zeros."""
    return f"{value:.12g}"


class ScopeDriver(ABC):
    """Base class for capture backends."""

    driver_name = ""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.warnings: list[str] = []

    @abstractmethod
    def connect(self) -> InstrumentInfo:
        """Open the transport (if any), identify the instrument and return metadata."""

    @abstractmethod
    def capture_channel(self, channel: ChannelConfig) -> CapturedChannel:
        """Capture a single configured channel."""

    def after_capture(self) -> None:
        """Hook called after all channels have been captured successfully."""

    def close(self) -> None:
        """Release transport resources."""

    def capture(self) -> CaptureResult:
        """Connect, capture every configured channel and build a raw result."""
        instrument = self.connect()
        captured_at = now_iso()
        channels = [
            self.capture_channel(channel_cfg)
            for channel_cfg in self.config.channels
        ]
        self.after_capture()
        return CaptureResult(
            instrument=instrument,
            channels=channels,
            captured_at=captured_at,
            mode=self.config.acquisition.mode,
            warnings=list(self.warnings),
        )

    def __enter__(self) -> "ScopeDriver":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
