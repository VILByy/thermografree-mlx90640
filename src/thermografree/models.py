"""Immutable acquisition and event contracts, independent of camera libraries."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import ClassVar
from uuid import UUID

from ._validation import device_id, integer, number, utc


class FrameOrigin(StrEnum):
    SIMULATED = "simulated"
    HARDWARE = "hardware"


@dataclass(frozen=True, slots=True)
class FrameMeta:
    device_id: str
    sequence: int
    captured_at: datetime
    monotonic_ns: int
    origin: FrameOrigin

    def __post_init__(self) -> None:
        device_id(self.device_id)
        integer(self.sequence, "sequence")
        integer(self.monotonic_ns, "monotonic_ns")
        object.__setattr__(self, "captured_at", utc(self.captured_at, "captured_at"))
        if not isinstance(self.origin, FrameOrigin):
            raise ValueError("origin must be a FrameOrigin")


@dataclass(frozen=True, slots=True)
class ThermalFrame:
    meta: FrameMeta
    temperatures_c: tuple[tuple[float, ...], ...]

    width: ClassVar[int] = 32
    height: ClassVar[int] = 24

    def __post_init__(self) -> None:
        if not isinstance(self.meta, FrameMeta):
            raise ValueError("meta must be a FrameMeta")
        rows = tuple(tuple(row) for row in self.temperatures_c)
        if len(rows) != self.height or any(len(row) != self.width for row in rows):
            raise ValueError("temperatures_c must have 24 rows and 32 columns")
        for row in rows:
            for value in row:
                number(value, "temperature")
        object.__setattr__(self, "temperatures_c", rows)


@dataclass(frozen=True, slots=True)
class VisibleFrame:
    """Packed RGB888, row-major, without padding; never a BGR array or JPEG."""

    meta: FrameMeta
    width: int
    height: int
    rgb: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.meta, FrameMeta):
            raise ValueError("meta must be a FrameMeta")
        integer(self.width, "width", minimum=1)
        integer(self.height, "height", minimum=1)
        if not isinstance(self.rgb, bytes) or len(self.rgb) != self.width * self.height * 3:
            raise ValueError("rgb must be immutable bytes of length width * height * 3")


@dataclass(frozen=True, slots=True)
class ThermalRegion:
    """ROI in raw thermal coordinates: x=column, y=row, origin at top left."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        integer(self.x, "x")
        integer(self.y, "y")
        integer(self.width, "width", minimum=1)
        integer(self.height, "height", minimum=1)
        if self.x + self.width > ThermalFrame.width or self.y + self.height > ThermalFrame.height:
            raise ValueError("region must fit inside a 32x24 thermal frame")


class EventState(StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    RESOLVED = "resolved"


@dataclass(frozen=True, slots=True)
class AnomalyEvent:
    """Domain record only. No detection, persistence or operator acknowledgement here."""

    event_id: UUID
    device_id: str
    state: EventState
    region: ThermalRegion
    started_at: datetime
    peak_c: float
    baseline_c: float
    thermal_sequence: int
    reason: str
    confirmed_at: datetime | None = None
    resolved_at: datetime | None = None
    snapshot_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, UUID):
            raise ValueError("event_id must be a UUID")
        device_id(self.device_id)
        if not isinstance(self.state, EventState) or not isinstance(self.region, ThermalRegion):
            raise ValueError("state and region must be EventState and ThermalRegion")
        integer(self.thermal_sequence, "thermal_sequence")
        number(self.peak_c, "peak_c")
        number(self.baseline_c, "baseline_c")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        for name in ("started_at", "confirmed_at", "resolved_at"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, utc(value, name))
        if self.started_at is None:
            raise ValueError("started_at is required")
        expected = {
            EventState.CANDIDATE: (False, False),
            EventState.CONFIRMED: (True, False),
            EventState.RESOLVED: (True, True),
        }
        if (self.confirmed_at is not None, self.resolved_at is not None) != expected[self.state]:
            raise ValueError("event timestamps do not match its state")
        if self.confirmed_at is not None and self.confirmed_at < self.started_at:
            raise ValueError("confirmed_at cannot precede started_at")
        if self.resolved_at is not None and self.resolved_at < self.confirmed_at:
            raise ValueError("resolved_at cannot precede confirmed_at")
        snapshots = tuple(self.snapshot_ids)
        if any(not isinstance(item, str) or not item.strip() for item in snapshots):
            raise ValueError("snapshot_ids must contain non-empty strings")
        object.__setattr__(self, "snapshot_ids", snapshots)

    @property
    def delta_c(self) -> float:
        return self.peak_c - self.baseline_c
