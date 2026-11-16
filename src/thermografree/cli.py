"""Local demonstration commands. JSONL is diagnostic output, not the server API."""

import argparse
import csv
import hashlib
import json
import sys
from contextlib import ExitStack, closing
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from ._validation import iso_utc
from .clock import ManualClock, SystemClock
from .config import ConfigError, Scenario, load_config
from .models import ThermalFrame, VisibleFrame
from .runner import CaptureSample, capture_samples
from .simulator import SimulatedThermalSource, SimulatedVisibleSource


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Thermografree: демонстрация без оборудования")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("simulate", help="генерировать синтетические кадры")
    demo.add_argument("--config", type=Path, required=True, help="TOML-конфигурация")
    demo.add_argument("--scenario", choices=[item.value for item in Scenario])
    demo.add_argument("--duration", type=float, help="длительность в модельных секундах")
    demo.add_argument("--seed", type=int, help="seed шума для воспроизводимого запуска")
    demo.add_argument(
        "--real-time", action="store_true", help="замедлить показ до модельного темпа"
    )
    demo.add_argument("--output", type=Path, help="новый JSONL-файл; по умолчанию stdout")
    demo.add_argument(
        "--include-temperatures", action="store_true", help="включить матрицы 24×32 в JSONL"
    )
    demo.add_argument(
        "--preview-dir", type=Path, help="сохранить последние доступные кадры как CSV и RGB PPM"
    )
    return parser


def _sample_record(sample: CaptureSample, *, include_temperatures: bool) -> dict[str, Any]:
    record: dict[str, Any] = {
        "type": "sample",
        "sequence": sample.sequence,
        "captured_at": iso_utc(sample.captured_at),
        "elapsed_s": sample.elapsed_s,
        "thermal": None,
        "visible": None,
        "failures": [asdict(item) for item in sample.failures],
    }
    if sample.thermal is not None:
        frame = sample.thermal
        values = [value for row in frame.temperatures_c for value in row]
        record["thermal"] = {
            "sequence": frame.meta.sequence,
            "device_id": frame.meta.device_id,
            "captured_at": iso_utc(frame.meta.captured_at),
            "monotonic_ns": frame.meta.monotonic_ns,
            "origin": frame.meta.origin.value,
            "width": frame.width,
            "height": frame.height,
            "minimum_c": round(min(values), 4),
            "maximum_c": round(max(values), 4),
            "mean_c": round(sum(values) / len(values), 4),
        }
        if include_temperatures:
            record["thermal"]["temperatures_c"] = frame.temperatures_c
    if sample.visible is not None:
        visible = sample.visible
        record["visible"] = {
            "sequence": visible.meta.sequence,
            "device_id": visible.meta.device_id,
            "captured_at": iso_utc(visible.meta.captured_at),
            "monotonic_ns": visible.meta.monotonic_ns,
            "origin": visible.meta.origin.value,
            "width": visible.width,
            "height": visible.height,
            "pixel_format": "RGB888",
            "sha256": hashlib.sha256(visible.rgb).hexdigest(),
        }
    return record


def _write_record(output: TextIO, record: dict[str, Any]) -> None:
    output.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    output.write("\n")


def _preview(directory: Path, thermal: ThermalFrame | None, visible: VisibleFrame | None) -> None:
    """Export only the final available frames; this is not the snapshot/archival service."""
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"simulated": True, "thermal": None, "visible": None}
    if thermal is not None:
        with (directory / "last_thermal.csv").open("x", encoding="utf-8", newline="") as output:
            csv.writer(output).writerows(thermal.temperatures_c)
        manifest["thermal"] = {
            "file": "last_thermal.csv",
            "units": "Celsius",
            "captured_at": iso_utc(thermal.meta.captured_at),
            "sequence": thermal.meta.sequence,
        }
    if visible is not None:
        with (directory / "last_visible.ppm").open("xb") as output:
            output.write(f"P6\n{visible.width} {visible.height}\n255\n".encode("ascii"))
            output.write(visible.rgb)
        manifest["visible"] = {
            "file": "last_visible.ppm",
            "captured_at": iso_utc(visible.meta.captured_at),
            "sequence": visible.meta.sequence,
        }
    with (directory / "manifest.json").open("x", encoding="utf-8") as output:
        json.dump(manifest, output, ensure_ascii=False, indent=2)
        output.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        overrides: dict[str, Any] = {}
        if args.scenario is not None:
            overrides["scenario"] = Scenario(args.scenario)
        if args.duration is not None:
            overrides["duration_s"] = args.duration
        if args.seed is not None:
            overrides["seed"] = args.seed
        config = replace(config, simulation=replace(config.simulation, **overrides))
    except (ConfigError, ValueError, OverflowError) as exc:
        parser.error(str(exc))

    cfg = config.simulation
    clock = ManualClock(cfg.start_at)
    thermal = SimulatedThermalSource(config, clock)
    visible = SimulatedVisibleSource(config, clock)
    samples = capture_samples(
        thermal,
        visible,
        clock,
        duration_s=cfg.duration_s,
        sample_rate_hz=cfg.sample_rate_hz,
        pacer=SystemClock() if args.real_time else None,
    )
    sample_count = 0
    failure_count = 0
    last_thermal = None
    last_visible = None
    try:
        with ExitStack() as stack:
            # Explicit ownership also covers a failure opening the output before iteration starts.
            stack.callback(thermal.close)
            stack.callback(visible.close)
            stack.enter_context(closing(samples))
            output = sys.stdout
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                output = stack.enter_context(args.output.open("x", encoding="utf-8"))
            _write_record(
                output,
                {
                    "type": "simulation_start",
                    "format_version": 1,
                    "device_id": config.device.id,
                    "scenario": cfg.scenario.value,
                    "seed": cfg.seed,
                    "start_at": iso_utc(cfg.start_at),
                    "duration_s": cfg.duration_s,
                    "sample_rate_hz": cfg.sample_rate_hz,
                    "simulated": True,
                    "anomaly_detection_enabled": False,
                },
            )
            for sample in samples:
                _write_record(
                    output, _sample_record(sample, include_temperatures=args.include_temperatures)
                )
                output.flush()
                sample_count += 1
                failure_count += len(sample.failures)
                if sample.thermal is not None:
                    last_thermal = sample.thermal
                if sample.visible is not None:
                    last_visible = sample.visible
            _write_record(
                output,
                {
                    "type": "simulation_end",
                    "sample_count": sample_count,
                    "source_failure_count": failure_count,
                },
            )
        if args.preview_dir is not None:
            _preview(args.preview_dir, last_thermal, last_visible)
    except BrokenPipeError:
        # A closed stdout pipe is an interrupted export, not a source failure.
        return 1
    except KeyboardInterrupt:
        print("Симуляция остановлена пользователем.", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"Ошибка вывода: {exc}", file=sys.stderr)
        return 1
    return 0
