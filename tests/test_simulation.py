import random
import unittest
from contextlib import closing
from datetime import timedelta
from unittest.mock import patch

from thermografree.clock import ManualClock
from thermografree.config import Scenario
from thermografree.runner import capture_samples
from thermografree.simulator import SimulatedThermalSource, SimulatedVisibleSource
from thermografree.sources import SourceUnavailable

from .helpers import EPOCH, config


def run(cfg, pacer=None):
    clock = ManualClock(cfg.simulation.start_at)
    thermal = SimulatedThermalSource(cfg, clock)
    visible = SimulatedVisibleSource(cfg, clock)
    samples = list(
        capture_samples(
            thermal,
            visible,
            clock,
            duration_s=cfg.simulation.duration_s,
            sample_rate_hz=cfg.simulation.sample_rate_hz,
            pacer=pacer,
        )
    )
    return samples, thermal, visible


class ClockTests(unittest.TestCase):
    def test_ninety_days_pass_without_sleeping(self):
        clock = ManualClock(EPOCH)
        with patch("time.sleep", side_effect=AssertionError("real sleep")):
            clock.sleep(90 * 86400)
        self.assertEqual(clock.now(), EPOCH + timedelta(days=90))
        self.assertEqual(clock.monotonic_ns(), 90 * 86400 * 1_000_000_000)

    def test_wall_clock_jump_does_not_change_elapsed_time(self):
        clock = ManualClock(EPOCH)
        clock.advance(10)
        clock.set_utc(EPOCH - timedelta(days=1))
        self.assertEqual(clock.monotonic_ns(), 10_000_000_000)
        self.assertEqual(clock.now(), EPOCH - timedelta(days=1))
        clock.advance(0.25)
        self.assertEqual(clock.now(), EPOCH - timedelta(days=1) + timedelta(seconds=0.25))

    def test_negative_and_nonfinite_advances_fail(self):
        for value in (-1, float("inf"), float("nan"), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ManualClock(EPOCH).advance(value)


class SimulationTests(unittest.TestCase):
    def test_all_scenarios_are_deterministic(self):
        for scenario in Scenario:
            with self.subTest(scenario=scenario):
                cfg = config(scenario=scenario, duration_s=16)
                first, _, _ = run(cfg)
                second, _, _ = run(cfg)
                self.assertEqual(first, second)

    def test_seed_changes_thermal_noise_only(self):
        first, _, _ = run(config(seed=42, duration_s=1))
        second, _, _ = run(config(seed=43, duration_s=1))
        self.assertNotEqual(first[0].thermal.temperatures_c, second[0].thermal.temperatures_c)
        self.assertEqual(first[0].visible, second[0].visible)

    def test_rgb_reads_and_global_random_do_not_affect_thermal_noise(self):
        cfg = config()
        first_clock, second_clock = ManualClock(EPOCH), ManualClock(EPOCH)
        first = SimulatedThermalSource(cfg, first_clock)
        second = SimulatedThermalSource(cfg, second_clock)
        visible = SimulatedVisibleSource(cfg, first_clock)
        with closing(first), closing(second), closing(visible):
            original_random = random.getstate()
            visible.read()
            visible.read()
            self.assertEqual(first.read(), second.read())
            self.assertEqual(random.getstate(), original_random)

    def test_normal_noise_stays_inside_declared_amplitude(self):
        samples, _, _ = run(config(scenario=Scenario.NORMAL, duration_s=1))
        for sample in samples:
            for y, row in enumerate(sample.thermal.temperatures_c):
                for x, value in enumerate(row):
                    expected = 22 + x * 0.02 + y * 0.01 + (2 if 8 <= x <= 10 else 0)
                    self.assertLessEqual(abs(value - expected), 0.15)

    def test_hotspot_changes_only_the_expected_nine_pixels(self):
        samples, _, _ = run(config(noise_amplitude_c=0, duration_s=11))
        before, after = samples[39].thermal, samples[40].thermal
        changed = []
        for y in range(24):
            for x in range(32):
                delta = after.temperatures_c[y][x] - before.temperatures_c[y][x]
                if delta:
                    changed.append((x, y))
                    self.assertAlmostEqual(delta, 6.0)
        self.assertEqual(set(changed), {(x, y) for x in range(14, 17) for y in range(10, 13)})

    def test_spike_lasts_one_scheduled_sample(self):
        samples, _, _ = run(config(scenario=Scenario.SPIKE, noise_amplitude_c=0, duration_s=12))
        baseline = samples[0].thermal.temperatures_c[10][14]
        hot = [s.sequence for s in samples if s.thermal.temperatures_c[10][14] - baseline > 5]
        self.assertEqual(hot, [40])

    def test_slow_rise_reaches_threshold_without_an_abrupt_jump(self):
        samples, _, _ = run(config(scenario=Scenario.SLOW_RISE, noise_amplitude_c=0, duration_s=32))
        baseline = samples[0].thermal.temperatures_c[10][14]
        self.assertAlmostEqual(samples[90].thermal.temperatures_c[10][14] - baseline, 5)
        self.assertAlmostEqual(samples[120].thermal.temperatures_c[10][14] - baseline, 8)

    def test_scene_change_changes_both_images(self):
        samples, _, _ = run(
            config(scenario=Scenario.SCENE_CHANGE, noise_amplitude_c=0, duration_s=11)
        )
        before, after = samples[39], samples[40]
        self.assertNotEqual(before.visible.rgb, after.visible.rgb)
        self.assertAlmostEqual(
            after.thermal.temperatures_c[0][0] - before.thermal.temperatures_c[0][0], 8
        )

    def test_each_outage_is_bounded_other_source_continues_and_recovery_is_fresh(self):
        for scenario, source in (
            (Scenario.THERMAL_DROPOUT, "thermal"),
            (Scenario.VISIBLE_DROPOUT, "visible"),
        ):
            with self.subTest(source=source):
                samples, thermal, visible = run(config(scenario=scenario, duration_s=16))
                failed = [s for s in samples if s.failures]
                self.assertEqual(len(failed), 20)
                other = "visible" if source == "thermal" else "thermal"
                for sample in failed:
                    self.assertIsNone(getattr(sample, source))
                    self.assertIsNotNone(getattr(sample, other))
                    self.assertEqual(sample.failures[0].source, source)
                self.assertEqual(getattr(samples[60], source).meta.sequence, 60)
                self.assertTrue(thermal.closed and visible.closed)

    def test_scenario_uses_monotonic_time_after_wall_clock_correction(self):
        clock = ManualClock(EPOCH)
        source = SimulatedThermalSource(config(noise_amplitude_c=0), clock)
        with closing(source):
            before = source.read()
            clock.advance(10)
            clock.set_utc(EPOCH - timedelta(days=1))
            after = source.read()
        self.assertAlmostEqual(after.temperatures_c[10][14] - before.temperatures_c[10][14], 6)
        self.assertLess(after.meta.captured_at, before.meta.captured_at)


class RunnerTests(unittest.TestCase):
    def test_noninteger_rate_and_duration_have_no_accumulated_time_drift(self):
        samples, _, _ = run(config(sample_rate_hz=3, duration_s=1.1))
        self.assertEqual([s.sequence for s in samples], [0, 1, 2, 3])
        self.assertEqual(
            [s.thermal.meta.monotonic_ns for s in samples],
            [0, 333333333, 666666667, 1000000000],
        )
        self.assertTrue(all(s.elapsed_s < 1.1 for s in samples))

    def test_pacing_does_not_change_simulated_frames_or_times(self):
        cfg = config(duration_s=2)
        fast, _, _ = run(cfg)
        paced, _, _ = run(cfg, pacer=ManualClock(EPOCH))
        self.assertEqual(fast, paced)

    def test_early_close_closes_both_sources_without_reading_history(self):
        cfg = config()
        clock = ManualClock(EPOCH)
        thermal, visible = SimulatedThermalSource(cfg, clock), SimulatedVisibleSource(cfg, clock)
        with closing(
            capture_samples(thermal, visible, clock, duration_s=90 * 86400, sample_rate_hz=4)
        ) as samples:
            self.assertEqual(next(samples).sequence, 0)
        self.assertTrue(thermal.closed and visible.closed)
        with self.assertRaises(SourceUnavailable):
            thermal.read()

    def test_programming_error_is_not_hidden_as_source_unavailable(self):
        cfg = config()
        clock = ManualClock(EPOCH)
        thermal, visible = SimulatedThermalSource(cfg, clock), SimulatedVisibleSource(cfg, clock)
        with patch.object(thermal, "read", side_effect=ValueError("broken invariant")):
            with self.assertRaisesRegex(ValueError, "broken invariant"):
                list(capture_samples(thermal, visible, clock, duration_s=1, sample_rate_hz=4))
        self.assertTrue(thermal.closed and visible.closed)
