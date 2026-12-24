"""Protocol-level fake transports used by the test-suite."""

from __future__ import annotations

import re
import struct
import zlib
from typing import Any


def make_tiny_png() -> bytes:
    """Return a valid 1x1 red PNG image."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    image_data = zlib.compress(b"\x00\xff\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", image_data)
        + chunk(b"IEND", b"")
    )


class FakeScopeTransport:
    """A small wire-level SCPI simulator for Rigol and Keysight drivers.

    It implements only the command subset used by this project, plus enough
    state to verify that channel/timebase settings were applied.
    """

    resource_name = "TCPIP0::192.0.2.10::INSTR"

    def __init__(
        self,
        *,
        style: str = "rigol",
        idn: str | None = None,
        points: int = 10,
        raw_values: list[int] | None = None,
        x_increment: float = 1e-6,
        x_origin: float = 0.0,
        x_reference: float = 5.0,
        y_increment: float = 0.01,
        y_origin: float = 0.0,
        y_reference: float = 127.0,
        screenshot: bytes | None = None,
    ) -> None:
        self.style = style
        if style == "rigol":
            self.idn = idn or "RIGOL TECHNOLOGIES,DS1054Z,DS1ZA000000001,00.04.04.SP4"
        elif style == "keysight":
            self.idn = idn or "KEYSIGHT TECHNOLOGIES,DSOX1204G,MY00000001,01.20"
        else:
            raise ValueError(style)
        self.points = points
        self.raw_values = (
            list(raw_values)
            if raw_values is not None
            else [((index * 7 + 10) % 256) for index in range(points)]
        )
        if len(self.raw_values) != points:
            raise ValueError("raw_values length must match points")
        self.x_increment = x_increment
        self.x_origin = x_origin
        self.x_reference = x_reference
        self.y_increment = y_increment
        self.y_origin = y_origin
        self.y_reference = y_reference
        self.screenshot = screenshot if screenshot is not None else make_tiny_png()
        self.commands: list[str] = []
        self.closed = False
        self.channel_settings: dict[int, dict[str, Any]] = {}
        self.timebase_s_per_div = 0.001
        self.waveform_channel = 1
        self.waveform_mode = "NORM"
        self.waveform_format = "BYTE"
        self.waveform_start = 1
        self.waveform_stop = points
        self._buffer = b""

    # ------------------------------------------------------------------ helpers
    def _channel(self, number: int) -> dict[str, Any]:
        return self.channel_settings.setdefault(
            number,
            {
                "scale": 1.0,
                "offset": 0.0,
                "coupling": "DC",
                "probe": 1.0,
                "bandwidth": False,
                "display": True,
            },
        )

    @staticmethod
    def _block(payload: bytes) -> bytes:
        length_text = str(len(payload)).encode("ascii")
        return b"#" + str(len(length_text)).encode("ascii") + length_text + payload + b"\n"

    def _preamble_reply(self) -> str:
        return ",".join(
            [
                "0",
                "0",
                str(self.points),
                str(self.points),
                f"{self.x_increment:.9e}",
                f"{self.x_origin:.9e}",
                f"{self.x_reference:.9e}",
                f"{self.y_increment:.9e}",
                f"{self.y_origin:.9e}",
                f"{self.y_reference:.9e}",
            ]
        )

    def _channel_query(self, number: int, key: str) -> str:
        settings = self._channel(number)
        if key == "SCALE":
            return f"{float(settings['scale']):.9e}"
        if key == "OFFSET":
            return f"{float(settings['offset']):.9e}"
        if key == "PROBE":
            return f"{float(settings['probe']):.9e}"
        if key == "COUPLING":
            return str(settings["coupling"])
        if key in {"BWLIMIT", "BANDWIDTH"}:
            if key == "BANDWIDTH":
                return "20.000000e+06"
            return "20M" if settings["bandwidth"] else "OFF"
        return ""

    def _apply_channel_command(self, number: int, key: str, value: str) -> None:
        settings = self._channel(number)
        if key == "SCALE":
            settings["scale"] = float(value)
        elif key == "OFFSET":
            settings["offset"] = float(value)
        elif key == "PROBE":
            settings["probe"] = float(value)
        elif key == "COUPLING":
            settings["coupling"] = value
        elif key in {"BWLIMIT", "BANDWIDTH"}:
            settings["bandwidth"] = value.upper() in {"ON", "1", "TRUE", "20M"}
        elif key == "DISPLAY":
            settings["display"] = value.upper() in {"ON", "1", "TRUE"}

    # ------------------------------------------------------------------ transport
    def write(self, command: str) -> None:
        cmd = command.strip()
        self.commands.append(cmd)
        upper = cmd.upper()

        if upper in {"*CLS", "*RST", ":RUN", ":STOP"}:
            return

        setting = re.match(
            r"^:CHAN(?:NEL)?(\d+):(PROBE|COUPLING|SCALE|OFFSET|BWLIMIT|DISPLAY)\s+(.+)$",
            cmd,
            re.I,
        )
        if setting:
            number, key, value = setting.groups()
            self._apply_channel_command(int(number), key.upper(), value.strip())
            return

        timebase = re.match(r"^:TIMEBASE(?::MAIN)?:SCALE\s+(.+)$", cmd, re.I)
        if timebase:
            self.timebase_s_per_div = float(timebase.group(1))
            return

        source = re.match(r"^:WAV(?:EFORM)?:SOUR(?:CE)?\s+(.+)$", cmd, re.I)
        if source:
            digits = re.search(r"(\d+)", source.group(1))
            if not digits:
                raise AssertionError(f"cannot parse waveform source: {cmd}")
            self.waveform_channel = int(digits.group(1))
            return

        mode = re.match(r"^:WAV(?:EFORM)?:MODE\s+(.+)$", cmd, re.I)
        if mode:
            self.waveform_mode = mode.group(1).strip().upper()
            return

        data_format = re.match(r"^:WAV(?:EFORM)?:FORM(?:AT)?\s+(.+)$", cmd, re.I)
        if data_format:
            self.waveform_format = data_format.group(1).strip().upper()
            return

        unsigned = re.match(r"^:WAV(?:EFORM)?:UNSIGNED\s+(.+)$", cmd, re.I)
        if unsigned:
            return

        start = re.match(r"^:WAV(?:EFORM)?:STAR(?:T)?\s+(\d+)$", cmd, re.I)
        if start:
            self.waveform_start = int(start.group(1))
            return

        stop = re.match(r"^:WAV(?:EFORM)?:STOP\s+(\d+)$", cmd, re.I)
        if stop:
            self.waveform_stop = int(stop.group(1))
            return

        if re.match(r"^:WAV(?:EFORM)?:DATA\?$", cmd, re.I):
            if self.style == "rigol":
                payload = bytes(
                    self.raw_values[self.waveform_start - 1 : self.waveform_stop]
                )
            else:
                payload = bytes(self.raw_values)
            self._buffer = self._block(payload)
            return

        if re.match(r"^:DISP(?:LAY)?:DATA\?.*$", cmd, re.I):
            self._buffer = self._block(self.screenshot)
            return

        raise AssertionError(f"unexpected SCPI write: {cmd}")

    def query(self, command: str) -> str:
        cmd = command.strip()
        self.commands.append(cmd)
        upper = cmd.upper()

        if upper == "*IDN?":
            return self.idn
        if upper in {":WAV:PRE?", ":WAVEFORM:PREAMBLE?"}:
            return self._preamble_reply()
        if upper == ":SYSTEM:ERROR?":
            return "0,No error"

        setting = re.match(
            r"^:CHAN(?:NEL)?(\d+):(PROBE|COUPLING|SCALE|OFFSET|BWLIMIT|BANDWIDTH)\?$",
            cmd,
            re.I,
        )
        if setting:
            number, key = setting.groups()
            return self._channel_query(int(number), key.upper())

        timebase = re.match(r"^:TIMEBASE(?::MAIN)?:SCALE\?$", cmd, re.I)
        if timebase:
            return f"{self.timebase_s_per_div:.9e}"

        raise AssertionError(f"unexpected SCPI query: {cmd}")

    def read_bytes(self, count: int, break_on_termchar: bool = False) -> bytes:
        data = self._buffer[:count]
        self._buffer = self._buffer[count:]
        return data

    def consume_terminator(self) -> None:
        if self._buffer.startswith(b"\r\n"):
            self._buffer = self._buffer[2:]
        elif self._buffer.startswith((b"\n", b"\r")):
            self._buffer = self._buffer[1:]

    def close(self) -> None:
        self.closed = True


class BrokenBlockTransport:
    """Transport that returns an invalid or truncated SCPI block header."""

    resource_name = "FAKE"

    def __init__(self, payload: bytes) -> None:
        self._buffer = payload
        self.closed = False

    def write(self, command: str) -> None:
        pass

    def query(self, command: str) -> str:
        return ""

    def read_bytes(self, count: int, break_on_termchar: bool = False) -> bytes:
        data = self._buffer[:count]
        self._buffer = self._buffer[count:]
        return data

    def consume_terminator(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True
