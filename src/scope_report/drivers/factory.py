"""Select and construct a capture driver."""

from __future__ import annotations

from pathlib import Path

from ..config import AppConfig
from ..errors import DriverError
from ..models import InstrumentInfo
from .base import ScopeDriver
from .csv_driver import CsvDriver
from .keysight import (
    KeysightInfiniiVisionDriver,
    looks_like_keysight_infinivision_x,
)
from .mock import MockDriver
from .rigol import RigolDS1000ZDriver, is_rigol_ds1000z_model
from .visa import VisaTransport


def open_driver(
    config: AppConfig,
    *,
    input_dir: str | Path | None = None,
) -> ScopeDriver:
    """Create a driver based on ``config.scope.driver``.

    ``input_dir`` is only used by the CSV driver.  When given, relative channel
    CSV paths are resolved against it (otherwise they are resolved against the
    configuration file directory).
    """
    driver = config.scope.driver

    if driver == "mock":
        return MockDriver(config)

    if driver == "csv":
        if input_dir is not None:
            base = Path(input_dir).expanduser().resolve()
            for channel in config.channels:
                relative = channel.csv_file or f"ch{channel.number}.csv"
                path = Path(relative).expanduser()
                if not path.is_absolute():
                    channel.csv_file = str(base / path)
        return CsvDriver(config)

    if driver == "rigol":
        return RigolDS1000ZDriver(config)

    if driver == "keysight":
        return KeysightInfiniiVisionDriver(config)

    if driver == "auto":
        if not config.scope.resource:
            raise DriverError(
                "driver=auto 需要 scope.resource（或 --resource）才能识别仪器"
            )
        transport = VisaTransport(
            config.scope.resource,
            timeout_ms=config.scope.timeout_ms,
        )
        try:
            idn = transport.query("*IDN?")
            instrument = InstrumentInfo.from_idn(idn)
            manufacturer = instrument.manufacturer.upper()
            if "RIGOL" in manufacturer:
                if not is_rigol_ds1000z_model(instrument.model):
                    raise DriverError(
                        "自动识别到 Rigol 仪器，但型号 "
                        f"{instrument.model!r} 不在 DS1000Z/MSO1000Z/DS1000Z-E 支持范围内。"
                    )
                return RigolDS1000ZDriver(config, transport)
            if any(name in manufacturer for name in ("KEYSIGHT", "AGILENT")):
                if not looks_like_keysight_infinivision_x(instrument.model):
                    raise DriverError(
                        f"自动识别到 Keysight/Agilent 仪器 {instrument.model!r}，"
                        "但它不在已知 InfiniiVision X 系列范围内。"
                        "如确认兼容，可显式设置 driver: keysight 试用（实验性）。"
                    )
                return KeysightInfiniiVisionDriver(config, transport)
            raise DriverError(
                f"无法自动识别仪器 {idn!r}。当前自动识别支持 Rigol DS1000Z 系列和"
                " Keysight InfiniiVision X 系列；其他仪器请使用离线 CSV 或新增驱动。"
            )
        except Exception:
            transport.close()
            raise
