"""Project exceptions."""


class ScopeReportError(Exception):
    """Base exception for all user-facing errors."""


class ConfigError(ScopeReportError):
    """The YAML configuration is invalid."""


class DataError(ScopeReportError):
    """Waveform or capture data cannot be read."""


class DriverError(ScopeReportError):
    """An instrument driver failed to communicate or capture data."""


class DriverUnavailableError(DriverError):
    """The requested driver or its optional dependency is unavailable."""
