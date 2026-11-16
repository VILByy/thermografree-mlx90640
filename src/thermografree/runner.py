"""Bounded streaming acquisition; it retains no history or anomaly state."""

from collections.abc import Iterator
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import datetime

from ._validation import number
from .clock import Clock
from .models import ThermalFrame, VisibleFrame
from .sources import SourceUnavailable, ThermalSource, VisibleSource


@dataclass(frozen=True, slots=True)
class SourceFailure:
    source: str
    message: str


@dataclass(frozen=True, slots=True)
class CaptureSample:
    sequence: int
    captured_at: datetime
    elapsed_s: float
    thermal: ThermalFrame | None
    visible: VisibleFrame | None
    failures: tuple[SourceFailure, ...]


def capture_samples(
    thermal: ThermalSource,
    visible: VisibleSource,
    clock: Clock,
    *,
    duration_s: float,
    sample_rate_hz: float,
    pacer: Clock | None = None,
) -> Iterator[CaptureSample]:
    """Own both sources until exhausted or closed; sample times are in [0, duration).

    Use ManualClock for reproducible runs and an optional SystemClock pacer to
    slow playback without changing simulated timestamps. This paired sampler is
    not the independent-rate hardware capture scheduler planned for later blocks.
    """
    number(duration_s, "duration_s", minimum=0.001)
    number(sample_rate_hz, "sample_rate_hz", minimum=0.5)
    if sample_rate_hz > 64:
        raise ValueError("sample_rate_hz must be <= 64")
    start_ns = clock.monotonic_ns()
    pace_start_ns = pacer.monotonic_ns() if pacer is not None else 0
    duration_ns = round(duration_s * 1_000_000_000)
    with ExitStack() as stack:
        stack.enter_context(closing(thermal))
        stack.enter_context(closing(visible))
        index = 0
        while (offset_ns := round(index * 1_000_000_000 / sample_rate_hz)) < duration_ns:
            if pacer is not None:
                delay_ns = pace_start_ns + offset_ns - pacer.monotonic_ns()
                if delay_ns > 0:
                    pacer.sleep(delay_ns / 1_000_000_000)
            delay_ns = start_ns + offset_ns - clock.monotonic_ns()
            if delay_ns > 0:
                clock.sleep(delay_ns / 1_000_000_000)
            captured_at = clock.now()
            elapsed = (clock.monotonic_ns() - start_ns) / 1_000_000_000
            failures = []
            thermal_frame = None
            visible_frame = None
            try:
                thermal_frame = thermal.read()
            except SourceUnavailable as exc:
                failures.append(SourceFailure("thermal", str(exc)))
            try:
                visible_frame = visible.read()
            except SourceUnavailable as exc:
                failures.append(SourceFailure("visible", str(exc)))
            yield CaptureSample(
                index, captured_at, elapsed, thermal_frame, visible_frame, tuple(failures)
            )
            index += 1
