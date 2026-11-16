import unittest
from dataclasses import FrozenInstanceError, replace
from datetime import timedelta, timezone
from uuid import UUID

from thermografree.models import (
    AnomalyEvent,
    EventState,
    FrameMeta,
    FrameOrigin,
    ThermalFrame,
    ThermalRegion,
    VisibleFrame,
)

from .helpers import EPOCH


class FrameTests(unittest.TestCase):
    def setUp(self):
        self.meta = FrameMeta("pi", 0, EPOCH, 0, FrameOrigin.SIMULATED)

    def test_thermal_data_is_owned_and_immutable(self):
        values = [[22.0] * 32 for _ in range(24)]
        values[3][7] = 31.25
        frame = ThermalFrame(self.meta, values)
        values[3][7] = 90
        self.assertEqual(frame.temperatures_c[3][7], 31.25)
        with self.assertRaises(TypeError):
            frame.temperatures_c[0][0] = 0
        with self.assertRaises(FrozenInstanceError):
            frame.meta = None

    def test_transposed_partial_and_nonfinite_frames_are_rejected(self):
        invalid = [
            [[22] * 24 for _ in range(32)],
            [[22] * 32 for _ in range(23)],
            [[22] * 31 for _ in range(24)],
            *[[[value] * 32 for _ in range(24)] for value in (float("nan"), float("inf"), True)],
        ]
        for values in invalid:
            with self.subTest(size=len(values)), self.assertRaises(ValueError):
                ThermalFrame(self.meta, values)

    def test_rgb_layout_is_explicit(self):
        frame = VisibleFrame(self.meta, 2, 1, bytes([255, 0, 0, 0, 0, 255]))
        self.assertEqual(frame.rgb[:3], bytes([255, 0, 0]))
        with self.assertRaises(ValueError):
            VisibleFrame(self.meta, 2, 1, b"bad")
        with self.assertRaises(ValueError):
            VisibleFrame(self.meta, 2, 1, bytearray(6))

    def test_metadata_normalizes_utc_and_rejects_naive_time(self):
        local = EPOCH.astimezone(timezone(timedelta(hours=3)))
        self.assertEqual(replace(self.meta, captured_at=local).captured_at, EPOCH)
        with self.assertRaises(ValueError):
            replace(self.meta, captured_at=EPOCH.replace(tzinfo=None))
        for key, value in (("sequence", -1), ("monotonic_ns", True), ("origin", "simulated")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                replace(self.meta, **{key: value})

    def test_region_bounds_use_raw_thermal_coordinates(self):
        self.assertEqual(ThermalRegion(31, 23, 1, 1).x, 31)
        self.assertEqual(ThermalRegion(0, 0, 32, 24).height, 24)
        for roi in ((32, 0, 1, 1), (0, 24, 1, 1), (0, 0, 0, 1), (-1, 0, 1, 1)):
            with self.subTest(roi=roi), self.assertRaises(ValueError):
                ThermalRegion(*roi)


class EventTests(unittest.TestCase):
    def setUp(self):
        self.event = AnomalyEvent(
            event_id=UUID("00000000-0000-0000-0000-000000000001"),
            device_id="pi",
            state=EventState.CANDIDATE,
            region=ThermalRegion(14, 10, 3, 3),
            started_at=EPOCH,
            peak_c=28,
            baseline_c=22,
            thermal_sequence=40,
            reason="local_temperature_rise",
        )

    def test_event_is_a_record_without_automatic_confirmation(self):
        self.assertEqual(self.event.delta_c, 6)
        self.assertIsNone(self.event.confirmed_at)
        confirmed = replace(
            self.event, state=EventState.CONFIRMED, confirmed_at=EPOCH + timedelta(seconds=3)
        )
        resolved = replace(
            confirmed, state=EventState.RESOLVED, resolved_at=EPOCH + timedelta(seconds=8)
        )
        self.assertEqual(resolved.state, EventState.RESOLVED)

    def test_inconsistent_event_times_are_rejected(self):
        cases = [
            {"state": EventState.CONFIRMED},
            {"state": EventState.RESOLVED},
            {"confirmed_at": EPOCH},
            {"started_at": None},
            {"state": EventState.CONFIRMED, "confirmed_at": EPOCH - timedelta(seconds=1)},
            {
                "state": EventState.RESOLVED,
                "confirmed_at": EPOCH + timedelta(seconds=3),
                "resolved_at": EPOCH + timedelta(seconds=1),
            },
            {"peak_c": float("nan")},
            {"baseline_c": float("inf")},
        ]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.event, **changes)
