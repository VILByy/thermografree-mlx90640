from datetime import UTC, datetime

from thermografree.config import AppConfig, DeviceConfig, SimulationConfig

EPOCH = datetime(2026, 11, 17, tzinfo=UTC)


def config(**overrides):
    values = {"visible_width": 32, "visible_height": 24, **overrides}
    return AppConfig(DeviceConfig("test-pi"), SimulationConfig(**values))
