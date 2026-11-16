"""Synthetic frames, not a model of the sensor's optics or accuracy."""

import random

from .clock import Clock
from .config import AppConfig, Scenario
from .models import FrameMeta, FrameOrigin, ThermalFrame, VisibleFrame
from .sources import SourceUnavailable


class _SimulatedSource:
    def __init__(self, config: AppConfig, clock: Clock) -> None:
        self.config = config
        self.clock = clock
        self._start_ns = clock.monotonic_ns()
        self._sequence = 0
        self.closed = False

    def _next(self) -> tuple[FrameMeta, float]:
        if self.closed:
            raise SourceUnavailable("source is closed")
        now_ns = self.clock.monotonic_ns()
        meta = FrameMeta(
            device_id=self.config.device.id,
            sequence=self._sequence,
            captured_at=self.clock.now(),
            monotonic_ns=now_ns,
            origin=FrameOrigin.SIMULATED,
        )
        self._sequence += 1
        return meta, (now_ns - self._start_ns) / 1_000_000_000

    def close(self) -> None:
        self.closed = True


class SimulatedThermalSource(_SimulatedSource):
    def read(self) -> ThermalFrame:
        meta, elapsed = self._next()
        cfg = self.config.simulation
        if cfg.scenario == Scenario.THERMAL_DROPOUT and 10 <= elapsed < 15:
            raise SourceUnavailable("simulated thermal source outage")
        changed = cfg.scenario == Scenario.SCENE_CHANGE and elapsed >= 10
        gain = 0.0
        if cfg.scenario == Scenario.HOTSPOT and elapsed >= 10:
            gain = 6.0
        elif cfg.scenario == Scenario.SPIKE and 10 <= elapsed < 10 + 1 / cfg.sample_rate_hz:
            gain = 8.0
        elif cfg.scenario == Scenario.SLOW_RISE:
            gain = min(8.0, max(0.0, (elapsed - 10) * 0.4))
        # A private PRNG per sequence is independent of RGB reads and global random state.
        rng = random.Random(f"{cfg.seed}:thermal:{meta.sequence}")
        pipe_x = 21 if changed else 9
        rows = []
        for y in range(ThermalFrame.height):
            row = []
            for x in range(ThermalFrame.width):
                value = cfg.ambient_c + x * 0.02 + y * 0.01
                value += 2.0 if abs(x - pipe_x) <= 1 else 0.0
                value += 8.0 if changed else 0.0
                value += gain if 14 <= x < 17 and 10 <= y < 13 else 0.0
                value += rng.uniform(-cfg.noise_amplitude_c, cfg.noise_amplitude_c)
                row.append(value)
            rows.append(tuple(row))
        return ThermalFrame(meta, tuple(rows))


class SimulatedVisibleSource(_SimulatedSource):
    def __init__(self, config: AppConfig, clock: Clock) -> None:
        super().__init__(config, clock)
        self._scene: bool | None = None
        self._rgb = b""

    def read(self) -> VisibleFrame:
        meta, elapsed = self._next()
        cfg = self.config.simulation
        if cfg.scenario == Scenario.VISIBLE_DROPOUT and 10 <= elapsed < 15:
            raise SourceUnavailable("simulated visible source outage")
        changed = cfg.scenario == Scenario.SCENE_CHANGE and elapsed >= 10
        if self._scene is None or self._scene != changed:
            self._rgb = self._render(changed)
            self._scene = changed
        return VisibleFrame(meta, cfg.visible_width, cfg.visible_height, self._rgb)

    def _render(self, changed: bool) -> bytes:
        cfg = self.config.simulation
        pipe_x = 21 if changed else 9
        rows = []
        for y in range(cfg.visible_height):
            row = bytearray()
            for x in range(cfg.visible_width):
                tx = x * ThermalFrame.width // cfg.visible_width
                ty = y * ThermalFrame.height // cfg.visible_height
                grid = 12 if (tx // 4 + ty // 4) % 2 else 0
                color = (45 + grid, 55 + grid, 65 + grid)
                if changed:
                    color = (65 + grid, 45 + grid, 45 + grid)
                if abs(tx - pipe_x) <= 1:
                    color = (150, 155, 160)
                if 14 <= tx < 17 and 10 <= ty < 13:
                    color = (110, 95, 70)
                row.extend(color)
            rows.append(bytes(row))
        return b"".join(rows)
