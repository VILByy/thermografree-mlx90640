import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from thermografree.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "demo.toml"
        self.config.write_text(
            '[device]\nid="test-pi"\n[simulation]\nvisible_width=32\nvisible_height=24\n',
            encoding="utf-8",
        )

    def args(self, *more):
        return ["simulate", "--config", str(self.config), *map(str, more)]

    def test_stdout_is_pure_jsonl_with_no_false_alarm_claims(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = main(self.args("--duration", "1"))
        records = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(result, 0)
        self.assertFalse(records[0]["anomaly_detection_enabled"])
        self.assertEqual(records[-1]["sample_count"], 4)
        self.assertEqual(len(records), 6)
        self.assertNotIn("temperatures_c", records[1]["thermal"])
        self.assertEqual(records[1]["visible"]["pixel_format"], "RGB888")

    def test_repeated_runs_produce_identical_files_and_real_frames(self):
        output1, output2 = self.root / "first.jsonl", self.root / "second.jsonl"
        for path in (output1, output2):
            self.assertEqual(
                main(self.args("--duration", "1", "--include-temperatures", "--output", path)), 0
            )
        self.assertEqual(output1.read_bytes(), output2.read_bytes())
        first = json.loads(output1.read_text().splitlines()[1])
        self.assertEqual(len(first["thermal"]["temperatures_c"]), 24)
        self.assertEqual(len(first["thermal"]["temperatures_c"][0]), 32)

    def test_previews_have_dimensions_units_and_individual_capture_times(self):
        previews = self.root / "preview"
        result = main(
            self.args(
                "--duration",
                "13",
                "--scenario",
                "thermal_dropout",
                "--output",
                self.root / "run.jsonl",
                "--preview-dir",
                previews,
            )
        )
        self.assertEqual(result, 0)
        with (previews / "last_thermal.csv").open(newline="") as source:
            rows = list(csv.reader(source))
        self.assertEqual((len(rows), len(rows[0])), (24, 32))
        ppm = (previews / "last_visible.ppm").read_bytes()
        header = b"P6\n32 24\n255\n"
        self.assertTrue(ppm.startswith(header))
        self.assertEqual(len(ppm) - len(header), 32 * 24 * 3)
        manifest = json.loads((previews / "manifest.json").read_text())
        self.assertEqual(manifest["thermal"]["units"], "Celsius")
        self.assertEqual(manifest["thermal"]["sequence"], 39)
        self.assertEqual(manifest["visible"]["sequence"], 51)
        self.assertNotEqual(manifest["thermal"]["captured_at"], manifest["visible"]["captured_at"])

    def test_existing_output_is_not_overwritten(self):
        path = self.root / "existing.jsonl"
        path.write_text("important data", encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.args("--output", path)), 1)
        self.assertEqual(path.read_text(), "important data")

    def test_bad_cli_values_fail_before_creating_output(self):
        for value in ("0", "nan", "inf", "-1"):
            with self.subTest(value=value), redirect_stderr(io.StringIO()):
                path = self.root / "invalid.jsonl"
                with self.assertRaises(SystemExit) as error:
                    main(self.args("--duration", value, "--output", path))
                self.assertEqual(error.exception.code, 2)
                self.assertFalse(path.exists())

    def test_installed_module_runs_with_hardware_and_scientific_imports_blocked(self):
        script = """
import sys
class BlockHardware:
    def find_spec(self, fullname, path=None, target=None):
        forbidden = {
            "picamera", "picamera2", "libcamera", "board", "busio", "adafruit_mlx90640",
            "smbus2", "RPi", "numpy", "cv2"
        }
        if fullname.split(".")[0] in forbidden:
            raise AssertionError("unexpected hardware/scientific import: " + fullname)
sys.meta_path.insert(0, BlockHardware())
from thermografree.cli import main
raise SystemExit(main(sys.argv[1:]))
"""
        result = subprocess.run(
            [sys.executable, "-I", "-c", script, *self.args("--duration", "1")],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout.splitlines()[-1])["sample_count"], 4)

    def test_module_entry_point_works_outside_repository(self):
        result = subprocess.run(
            [sys.executable, "-I", "-m", "thermografree", *self.args("--duration", "1")],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout.splitlines()[0])["simulated"])
