"""Wall time identifies captures; monotonic time measures elapsed intervals."""

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol

from ._validation import number, utc


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic_ns(self) -> int: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic_ns(self) -> int:
        return time.monotonic_ns()

    def sleep(self, seconds: float) -> None:
        number(seconds, "seconds", minimum=0)
        time.sleep(seconds)


class ManualClock:
    """Single-threaded test clock. Advancing it never waits in real time."""

    def __init__(self, start_at: datetime) -> None:
        self._wall_origin = utc(start_at, "start_at")
        self._elapsed_ns = 0

    def now(self) -> datetime:
        return self._wall_origin + timedelta(microseconds=self._elapsed_ns // 1000)

    def monotonic_ns(self) -> int:
        return self._elapsed_ns

    def advance(self, seconds: float) -> None:
        number(seconds, "seconds", minimum=0)
        self._elapsed_ns += round(seconds * 1_000_000_000)

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def set_utc(self, value: datetime) -> None:
        """Simulate an NTP wall-clock correction without changing monotonic time."""
        self._wall_origin = utc(value, "wall time") - timedelta(
            microseconds=self._elapsed_ns // 1000
        )
