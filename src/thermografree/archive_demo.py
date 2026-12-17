"""Create clearly labelled sample albums for an archive preview."""

import os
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
    if store.albums("demo"):
        return 0
    now = datetime.now(UTC)
    titles = ("Демо · Электрощит", "Демо · Трубопровод", "Демо · Кабельный ввод")
    for index, title in enumerate(titles):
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
        store.finish(album["id"], end)
        store.rename(album["id"], title)
    return 3


def main() -> None:
    root = Path(os.environ.get("THERMOGRAFREE_ARCHIVE_ROOT", "./server-data"))
    print(f"Создано демоальбомов: {seed(root)}")


if __name__ == "__main__":
    main()
