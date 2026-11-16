"""Strict TOML configuration. Unimplemented settings fail instead of being ignored."""

import tomllib
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from ._validation import device_id, integer, number, utc


class ConfigError(ValueError):
    pass


class Scenario(StrEnum):
    NORMAL = "normal"
    HOTSPOT = "hotspot"
    SPIKE = "spike"
    SLOW_RISE = "slow_rise"
    SCENE_CHANGE = "scene_change"
    THERMAL_DROPOUT = "thermal_dropout"
    VISIBLE_DROPOUT = "visible_dropout"


@dataclass(frozen=True, slots=True)
class DeviceConfig:
    id: str

    def __post_init__(self) -> None:
        device_id(self.id)


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    scenario: Scenario = Scenario.HOTSPOT
    seed: int = 42
    start_at: datetime = datetime(2026, 11, 17, tzinfo=UTC)
    duration_s: float = 25.0
    sample_rate_hz: float = 4.0
    ambient_c: float = 22.0
    noise_amplitude_c: float = 0.15
    visible_width: int = 640
    visible_height: int = 480

    def __post_init__(self) -> None:
        if not isinstance(self.scenario, Scenario):
            raise ValueError("simulation.scenario must be a Scenario")
        integer(self.seed, "simulation.seed")
        object.__setattr__(self, "start_at", utc(self.start_at, "simulation.start_at"))
        number(self.duration_s, "simulation.duration_s", minimum=0.001)
        number(self.sample_rate_hz, "simulation.sample_rate_hz", minimum=0.5)
        if self.sample_rate_hz > 64:
            raise ValueError("simulation.sample_rate_hz must be <= 64")
        number(self.ambient_c, "simulation.ambient_c")
        number(self.noise_amplitude_c, "simulation.noise_amplitude_c", minimum=0)
        integer(self.visible_width, "simulation.visible_width", minimum=1)
        integer(self.visible_height, "simulation.visible_height", minimum=1)
        if self.visible_width > 1920 or self.visible_height > 1080:
            raise ValueError("simulation visible dimensions must be <= 1920x1080")


@dataclass(frozen=True, slots=True)
class AppConfig:
    device: DeviceConfig
    simulation: SimulationConfig = field(default_factory=SimulationConfig)


def _table(data: dict[str, Any], key: str, allowed: set[str]) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a TOML table")
    unknown = value.keys() - allowed
    if unknown:
        raise ConfigError(f"unknown settings in [{key}]: {', '.join(sorted(unknown))}")
    return value.copy()


def load_config(path: str | Path) -> AppConfig:
    try:
        with Path(path).open("rb") as source:
            data = tomllib.load(source)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    unknown = data.keys() - {"device", "simulation"}
    if unknown:
        raise ConfigError(f"unknown config sections: {', '.join(sorted(unknown))}")
    device = _table(data, "device", {item.name for item in fields(DeviceConfig)})
    if "id" not in device:
        raise ConfigError("[device].id is required")
    simulation = _table(data, "simulation", {item.name for item in fields(SimulationConfig)})
    try:
        if "scenario" in simulation:
            simulation["scenario"] = Scenario(simulation["scenario"])
        if "start_at" in simulation:
            value = simulation["start_at"]
            if isinstance(value, str):
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            simulation["start_at"] = utc(value, "simulation.start_at")
        return AppConfig(device=DeviceConfig(**device), simulation=SimulationConfig(**simulation))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConfigError(str(exc)) from exc
