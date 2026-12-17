"""Create clearly labelled sample albums for an archive preview."""

import os
import math
import struct
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from .archive import ArchiveStore


def sample_png(seed: int) -> bytes:
    width, height = 320, 240
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            warmth = max(0, 100 - abs(x - 70 - seed * 38) - abs(y - 100 - seed * 9))
            base = 35 + (x * 55 // width) + (y * 30 // height)
            rows.extend((min(255, base + warmth * 2), min(255, base + warmth), base))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows)))
        + chunk(b"IEND", b"")
    )


def seed(root: Path) -> int:
    store = ArchiveStore(root)
    existing = store.albums("demo")
    now = datetime.now(UTC)
    titles = ("Демо · Электрощит", "Демо · Трубопровод", "Демо · Кабельный ввод")
    for index, title in enumerate(titles):
        if existing:
            album = next((a for a in existing if a["title"] == title), None)
            if album is None:
                continue
            start = datetime.fromisoformat(album["started_at"].replace("Z", "+00:00"))
            if store.album_statistics(album["id"])["points"]:
                continue
        else:
            start = now - timedelta(days=index + 1, hours=2)
            end = start + timedelta(hours=1, minutes=30)
            album = store.start("demo", start)
            for frame in range(3):
                store.add_capture(
                    album["id"],
                    str(uuid4()),
                    start + timedelta(minutes=15 * (frame + 1)),
                    "thermal",
                    sample_png(index + frame),
                )
        for sample in range(19):
            at = start + timedelta(minutes=5 * sample)
            bump = (8 - abs(sample - 9)) * 0.9 if index != 1 and 6 <= sample <= 12 else 0
            minimum = 19 + index * 1.6 + math.sin(sample / 3) * 0.7
            maximum = 29 + index * 2.4 + math.sin(sample / 2.5) * 1.2 + bump
            store.add_measurement(str(uuid4()), "demo", at, minimum, maximum)
        if index != 1:
            store.add_anomaly(
                str(uuid4()), "demo", start + timedelta(minutes=30),
                start + timedelta(minutes=65), 5.2 + index,
            )
        if not existing:
            store.finish(album["id"], end)
            store.rename(album["id"], title)
    return 0 if existing else 3


def main() -> None:
    root = Path(os.environ.get("THERMOGRAFREE_ARCHIVE_ROOT", "./server-data"))
    print(f"Создано демоальбомов: {seed(root)}")


if __name__ == "__main__":
    main()
