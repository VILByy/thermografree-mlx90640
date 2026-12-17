"""Server-side session albums and immutable captured images."""

import hashlib
import math
import os
import sqlite3
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from ._validation import device_id as validate_device_id
from ._validation import iso_utc


class ArchiveError(ValueError):
    pass


class ArchiveStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.objects = self.root / "objects"
        self.objects.mkdir(exist_ok=True)
        self.database = self.root / "archive.sqlite3"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS albums (
                    id TEXT PRIMARY KEY, device_id TEXT NOT NULL, started_at TEXT NOT NULL,
                    ended_at TEXT, title TEXT NOT NULL, custom_title INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS captures (
                    id TEXT PRIMARY KEY, album_id TEXT NOT NULL REFERENCES albums(id),
                    captured_at TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL,
                    bytes INTEGER NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(album_id,id)
                );
                CREATE INDEX IF NOT EXISTS captures_by_album ON captures(album_id,captured_at);
                CREATE TABLE IF NOT EXISTS measurements (
                    id TEXT PRIMARY KEY, device_id TEXT NOT NULL, measured_at TEXT NOT NULL,
                    minimum_c REAL NOT NULL, maximum_c REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS measurements_by_device_time
                    ON measurements(device_id,measured_at);
                CREATE TABLE IF NOT EXISTS anomalies (
                    id TEXT PRIMARY KEY, device_id TEXT NOT NULL, started_at TEXT NOT NULL,
                    ended_at TEXT, excess_c REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS anomalies_by_device_time
                    ON anomalies(device_id,started_at);
                CREATE TABLE IF NOT EXISTS camera_status (
                    device_id TEXT PRIMARY KEY, visible INTEGER NOT NULL,
                    thermal INTEGER NOT NULL, received_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_album ON albums(device_id)
                    WHERE ended_at IS NULL;
            """)

    def _db(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _title(at: datetime) -> str:
        return "Отслеживание до " + at.astimezone(UTC).strftime("%d.%m.%Y %H:%M UTC")

    def add_measurement(
        self, item_id: str, device: str, at: datetime, minimum_c: float, maximum_c: float
    ) -> None:
        from uuid import UUID

        UUID(item_id)
        validate_device_id(device)
        if not all(math.isfinite(v) for v in (minimum_c, maximum_c)) or minimum_c > maximum_c:
            raise ArchiveError("invalid temperature range")
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO measurements VALUES(?,?,?,?,?)",
                (item_id, device, iso_utc(at), minimum_c, maximum_c),
            )

    def add_anomaly(
        self, item_id: str, device: str, start: datetime, end: datetime | None, excess_c: float
    ) -> None:
        from uuid import UUID

        UUID(item_id)
        validate_device_id(device)
        if not math.isfinite(excess_c) or excess_c < 0 or (end and end < start):
            raise ArchiveError("invalid anomaly")
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO anomalies VALUES(?,?,?,?,?)",
                (item_id, device, iso_utc(start), iso_utc(end) if end else None, excess_c),
            )

    def statistics(self, device: str, since: datetime, until: datetime) -> dict:
        validate_device_id(device)
        start, stop = iso_utc(since), iso_utc(until)
        with self._db() as db:
            points = [
                dict(row)
                for row in db.execute(
                    "SELECT measured_at,minimum_c,maximum_c FROM measurements "
                    "WHERE device_id=? AND measured_at>=? AND measured_at<? "
                    "ORDER BY measured_at LIMIT 50000",
                    (device, start, stop),
                )
            ]
            spans = [
                dict(row)
                for row in db.execute(
                    "SELECT id,started_at,ended_at,excess_c FROM anomalies "
                    "WHERE device_id=? AND started_at<? AND (ended_at IS NULL OR ended_at>=?) "
                    "ORDER BY started_at LIMIT 10000",
                    (device, stop, start),
                )
            ]
        return {"points": points, "anomalies": spans}

    def album_statistics(self, album_id: str) -> dict:
        with self._db() as db:
            album = db.execute(
                "SELECT device_id,started_at,ended_at FROM albums WHERE id=?", (album_id,)
            ).fetchone()
        if album is None:
            raise ArchiveError("album not found")
        start = datetime.fromisoformat(album["started_at"].replace("Z", "+00:00"))
        end = (
            datetime.fromisoformat(album["ended_at"].replace("Z", "+00:00"))
            if album["ended_at"]
            else datetime.now(UTC)
        )
        # statistics() uses an exclusive upper bound; include the final instant.
        data = self.statistics(album["device_id"], start, end + timedelta(microseconds=1))
        return {**data, "started_at": album["started_at"], "ended_at": album["ended_at"]}

    def update_cameras(self, device: str, visible: bool, thermal: bool) -> None:
        validate_device_id(device)
        with self._db() as db:
            db.execute(
                "INSERT INTO camera_status VALUES(?,?,?,?) ON CONFLICT(device_id) DO UPDATE SET "
                "visible=excluded.visible,thermal=excluded.thermal,received_at=excluded.received_at",
                (device, int(visible), int(thermal), iso_utc(datetime.now(UTC))),
            )

    def cameras(self, device: str) -> dict:
        validate_device_id(device)
        with self._db() as db:
            row = db.execute(
                "SELECT visible,thermal,received_at FROM camera_status WHERE device_id=?", (device,)
            ).fetchone()
        fresh = bool(
            row
            and (
                datetime.now(UTC)
                - datetime.fromisoformat(row["received_at"].replace("Z", "+00:00"))
            ).total_seconds()
            < 30
        )
        return {
            "visible": bool(row["visible"]) if fresh else False,
            "thermal": bool(row["thermal"]) if fresh else False,
            "received_at": row["received_at"] if row else None,
        }

    def start(self, device_id: str, started_at: datetime) -> dict:
        try:
            validate_device_id(device_id)
        except ValueError as exc:
            raise ArchiveError(str(exc)) from exc
        start = iso_utc(started_at)
        with self._db() as db:
            active = db.execute(
                "SELECT * FROM albums WHERE device_id=? AND ended_at IS NULL", (device_id,)
            ).fetchone()
            if active:
                return dict(active)
            album_id = str(uuid4())
            db.execute(
                "INSERT INTO albums(id,device_id,started_at,title) VALUES(?,?,?,?)",
                (album_id, device_id, start, "Отслеживание начато " + start),
            )
            return dict(db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone())

    def finish(self, album_id: str, ended_at: datetime) -> dict:
        end = iso_utc(ended_at)
        with self._db() as db:
            album = db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone()
            if album is None:
                raise ArchiveError("album not found")
            if album["ended_at"] is None:
                if end < album["started_at"]:
                    raise ArchiveError("end precedes start")
                title = album["title"] if album["custom_title"] else self._title(ended_at)
                db.execute(
                    "UPDATE albums SET ended_at=?,title=? WHERE id=?", (end, title, album_id)
                )
            return dict(db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone())

    def rename(self, album_id: str, title: str) -> dict:
        title = title.strip()
        if not title or len(title) > 120 or any(ord(char) < 32 for char in title):
            raise ArchiveError("title must contain 1–120 printable characters")
        with self._db() as db:
            result = db.execute(
                "UPDATE albums SET title=?,custom_title=1 WHERE id=?", (title, album_id)
            )
            if result.rowcount == 0:
                raise ArchiveError("album not found")
            return dict(db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone())

    def albums(self, device_id: str | None = None) -> list[dict]:
        with self._db() as db:
            where = "WHERE a.device_id=?" if device_id else ""
            rows = db.execute(
                "SELECT a.*,COUNT(c.id) AS capture_count FROM albums a "
                "LEFT JOIN captures c ON c.album_id=a.id "
                + where
                + " GROUP BY a.id ORDER BY a.started_at DESC LIMIT 200",
                (device_id,) if device_id else (),
            ).fetchall()
            return [dict(row) for row in rows]

    def captures(self, album_id: str) -> list[dict]:
        with self._db() as db:
            if not db.execute("SELECT 1 FROM albums WHERE id=?", (album_id,)).fetchone():
                raise ArchiveError("album not found")
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM captures WHERE album_id=? ORDER BY captured_at,id LIMIT 10000",
                    (album_id,),
                )
            ]

    def add_capture(
        self, album_id: str, capture_id: str, captured_at: datetime, kind: str, data: bytes
    ) -> dict:
        if kind not in {"visible", "thermal", "overlay"}:
            raise ArchiveError("invalid image kind")
        if not isinstance(data, bytes) or not data or len(data) > 5_000_000:
            raise ArchiveError("image size must be 1–5 MB")
        if not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG\r\n\x1a\n")):
            raise ArchiveError("image must be JPEG or PNG")
        try:
            from uuid import UUID

            capture_id = str(UUID(capture_id))
        except ValueError as exc:
            raise ArchiveError("capture id must be UUID") from exc
        captured = iso_utc(captured_at)
        digest = hashlib.sha256(data).hexdigest()
        path = self.objects / digest
        with self._db() as db:
            album = db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone()
            if album is None:
                raise ArchiveError("album not found")
            existing = db.execute("SELECT * FROM captures WHERE id=?", (capture_id,)).fetchone()
            if existing:
                if (existing["album_id"], existing["sha256"], existing["kind"]) != (
                    album_id,
                    digest,
                    kind,
                ):
                    raise ArchiveError("capture id conflicts with existing image")
                return dict(existing)
            if captured < album["started_at"] or (
                album["ended_at"] is not None and captured > album["ended_at"]
            ):
                raise ArchiveError("capture time outside tracking period")
            if not path.exists():
                fd, temp = tempfile.mkstemp(dir=self.objects)
                try:
                    with os.fdopen(fd, "wb") as output:
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                    os.replace(temp, path)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
            db.execute(
                "INSERT INTO captures VALUES(?,?,?,?,?,?,?)",
                (
                    capture_id,
                    album_id,
                    captured,
                    kind,
                    digest,
                    len(data),
                    iso_utc(datetime.now(UTC)),
                ),
            )
            return dict(db.execute("SELECT * FROM captures WHERE id=?", (capture_id,)).fetchone())

    def image(self, capture_id: str) -> tuple[dict, bytes]:
        with self._db() as db:
            row = db.execute("SELECT * FROM captures WHERE id=?", (capture_id,)).fetchone()
            if row is None:
                raise ArchiveError("capture not found")
            return dict(row), (self.objects / row["sha256"]).read_bytes()
