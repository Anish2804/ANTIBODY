"""Service failures with a stable code. The API layer maps them to HTTP statuses."""

from __future__ import annotations


class ServiceError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class NotFound(ServiceError):
    """Absent, or present in another tenant. Callers cannot tell which."""


class Conflict(ServiceError):
    pass


class Stale(ServiceError):
    """The caller acted on a revision that is no longer current."""


class Invalid(ServiceError):
    pass


class Throttled(ServiceError):
    pass


class Unavailable(ServiceError):
    pass
