"""PyVISA-backed transport shared by live instrument drivers."""

from __future__ import annotations

import re

from ..errors import DriverError, DriverUnavailableError


def normalize_resource(resource: str) -> str:
    """Convert ``tcp://host:port`` into a VISA TCPIP SOCKET resource."""
    resource = resource.strip()
    match = re.fullmatch(r"tcp://([^/:]+):(\d+)", resource)
    if match:
        host, port = match.groups()
        return f"TCPIP0::{host}::{port}::SOCKET"
    return resource


def list_visa_resources() -> list[str]:
    """Return visible VISA resources, raising a helpful error if pyvisa is missing."""
    try:
        import pyvisa
    except ImportError as exc:
        raise DriverUnavailableError(
            "未安装 pyvisa。请执行: pip install -e '.[visa]'"
        ) from exc
    try:
        manager = pyvisa.ResourceManager()
        try:
            return list(manager.list_resources())
        finally:
            manager.close()
    except Exception as exc:  # pyvisa raises backend-specific exceptions
        raise DriverUnavailableError(
            f"无法列出 VISA 资源: {exc}。"
            "可检查 NI-VISA / pyvisa-py 后端是否安装，或改用 tcp://host:5555。"
        ) from exc


class VisaTransport:
    """Thin wrapper around a PyVISA message-based resource."""

    def __init__(
        self,
        resource: str,
        timeout_ms: int = 5000,
        *,
        backend: str | None = None,
    ) -> None:
        if not resource.strip():
            raise DriverError("scope.resource 为空；请填写 VISA 资源或 --resource")
        try:
            import pyvisa
        except ImportError as exc:
            raise DriverUnavailableError(
                "未安装 pyvisa。请执行: pip install -e '.[visa]'"
            ) from exc

        self.resource_name = normalize_resource(resource)
        self._pyvisa = pyvisa
        try:
            if backend:
                self._manager = pyvisa.ResourceManager(backend)
            else:
                self._manager = pyvisa.ResourceManager()
            self._resource = self._manager.open_resource(self.resource_name)
            self._resource.timeout = timeout_ms
            if self.resource_name.endswith("::SOCKET"):
                self._resource.read_termination = "\n"
                self._resource.write_termination = "\n"
        except Exception as exc:
            self.close()
            raise DriverError(
                f"无法打开 VISA 资源 {self.resource_name}: {exc}"
            ) from exc

    def write(self, command: str) -> None:
        try:
            self._resource.write(command)
        except Exception as exc:
            raise DriverError(f"SCPI 写入失败 ({command}): {exc}") from exc

    def query(self, command: str) -> str:
        try:
            response = self._resource.query(command)
        except Exception as exc:
            raise DriverError(f"SCPI 查询失败 ({command}): {exc}") from exc
        if isinstance(response, bytes):
            response = response.decode("ascii", errors="replace")
        return response.strip()

    def read_bytes(self, count: int, break_on_termchar: bool = False) -> bytes:
        try:
            return bytes(
                self._resource.read_bytes(
                    count, break_on_termchar=break_on_termchar
                )
            )
        except Exception as exc:
            raise DriverError(f"SCPI 二进制读取失败: {exc}") from exc

    def consume_terminator(self) -> None:
        # Every firmware revision sends a trailing newline, but be defensive:
        # a timeout here only means the block was already complete.
        try:
            self._resource.read_bytes(1, break_on_termchar=True)
        except Exception:
            pass

    def close(self) -> None:
        resource = getattr(self, "_resource", None)
        manager = getattr(self, "_manager", None)
        try:
            if resource is not None:
                resource.close()
        except Exception:
            pass
        try:
            if manager is not None:
                manager.close()
        except Exception:
            pass
        self._resource = None
        self._manager = None
