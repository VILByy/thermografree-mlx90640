"""Acquisition boundaries for real adapters and their simulation substitutes.

read() returns a fresh frame or raises SourceUnavailable; an old frame is never
returned as a new capture. close() must be safe to call more than once. Sources
are single-consumer objects; capture_samples owns them for its lifetime.
"""

from typing import Protocol

from .models import ThermalFrame, VisibleFrame


class SourceUnavailable(RuntimeError):
    """Expected acquisition failure; callers may continue with the other source."""


class ThermalSource(Protocol):
    def read(self) -> ThermalFrame: ...

    def close(self) -> None: ...


class VisibleSource(Protocol):
    def read(self) -> VisibleFrame: ...

    def close(self) -> None: ...
