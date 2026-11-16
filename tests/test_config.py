import tempfile
import unittest
from pathlib import Path

from thermografree.config import ConfigError, Scenario, load_config

from .helpers import EPOCH


class ConfigTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text(text, encoding="utf-8")
            return load_config(path)

    def test_required_device_and_defaults(self):
        cfg = self.load('[device]\nid = "pi-01"\n')
        self.assertEqual(cfg.device.id, "pi-01")
        self.assertEqual(cfg.simulation.scenario, Scenario.HOTSPOT)
        self.assertEqual(cfg.simulation.sample_rate_hz, 4)

    def test_utc_conversion_and_native_toml_datetime(self):
        for value in ('"2026-11-17T03:00:00+03:00"', "2026-11-17T00:00:00Z"):
            with self.subTest(value=value):
                cfg = self.load(f'[device]\nid="pi"\n[simulation]\nstart_at={value}\n')
                self.assertEqual(cfg.simulation.start_at, EPOCH)

    def test_unknown_or_malformed_config_is_rejected(self):
        cases = [
            "",
            '[device]\nid=""',
            '[device]\nid="../pi"',
            "[device]\nid=true",
            '[device]\nid="pi"\nname="typo"',
            '[device]\nid="pi"\n[simulaton]\nseed=3',
            'device="pi"',
            '[device]\nid="pi"\nsimulation=false',
            '[device]\nid="pi"\nid="other"',
            '[device]\nid="pi"\n[simulation]\nstart_at="2026-11-17T00:00:00"',
            '[device]\nid="pi"\n[simulation]\nscenario="hardware"',
            '[device]\nid="pi"\n[simulation]\nstart_at=42',
        ]
        for text in cases:
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.load(text)

    def test_invalid_numeric_settings_do_not_silently_fall_back(self):
        cases = {
            "seed": ["true", "-1", "1.5"],
            "duration_s": ["0", "-1", "nan", "inf", "true", '"25"'],
            "sample_rate_hz": ["0", "0.1", "65", "nan", "false"],
            "noise_amplitude_c": ["-0.1", "nan", "true"],
            "ambient_c": ["inf", "false"],
            "visible_width": ["0", "1921", "true", "640.0"],
            "visible_height": ["0", "1081", "false"],
        }
        for key, values in cases.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ConfigError):
                    self.load(f'[device]\nid="pi"\n[simulation]\n{key}={value}\n')

    def test_missing_file_has_actionable_error(self):
        with self.assertRaisesRegex(ConfigError, "cannot read config"):
            load_config("/does-not-exist/thermografree.toml")

    def test_checked_in_example(self):
        cfg = load_config(Path(__file__).resolve().parents[1] / "config/demo.toml")
        self.assertEqual(cfg.device.id, "demo-pi-01")
        self.assertEqual(cfg.simulation.start_at, EPOCH)
