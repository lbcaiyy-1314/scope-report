"""Offline driver that reads one waveform CSV per configured channel."""

from __future__ import annotations

from pathlib import Path

from ..config import ChannelConfig
from ..csv_io import read_waveform_csv
from ..models import CapturedChannel, InstrumentInfo
from .base import ScopeDriver


class CsvDriver(ScopeDriver):
    """Analyse previously exported waveforms without connecting to an instrument."""

    driver_name = "csv"

    def connect(self) -> InstrumentInfo:
        return InstrumentInfo(
            manufacturer="Offline",
            model="CSV waveforms",
            serial="",
            firmware="",
            resource="",
            driver="csv",
            idn="",
            simulated=False,
        )

    def _path_for(self, channel: ChannelConfig) -> Path:
        relative = channel.csv_file or f"ch{channel.number}.csv"
        path = Path(relative).expanduser()
        if not path.is_absolute():
            base = (
                Path(self.config.source_path).parent
                if self.config.source_path
                else Path.cwd()
            )
            path = base / path
        return path

    def capture_channel(self, channel: ChannelConfig) -> CapturedChannel:
        path = self._path_for(channel)
        waveform = read_waveform_csv(path)
        return CapturedChannel(
            number=channel.number,
            name=channel.name,
            description=channel.description,
            color=channel.color,
            waveform=waveform,
            settings={"source": f"csv:{path}"},
            screenshot=None,
        )
