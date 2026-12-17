"""Bounded, persistent Pi-side photo queue and HTTPS archive uploader."""

import json
import sqlite3
import urllib.request
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from ._validation import iso_utc


class QueueFull(RuntimeError):
    """The local photo budget is exhausted; capture must be reported as missed."""


class PhotoQueue:
    def __init__(self, path: Path, max_bytes: int = 256_000_000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS photos (
                id TEXT PRIMARY KEY, album_id TEXT NOT NULL, captured_at TEXT NOT NULL,
                kind TEXT NOT NULL, data BLOB NOT NULL
            )""")

    def _db(self):
        return sqlite3.connect(self.path, timeout=30)

    def put(self, album_id: str, captured_at: datetime, kind: str, data: bytes) -> str:
        if not data or len(data) > 5_000_000:
            raise ValueError("photo must be 1–5 MB")
        with self._db() as db:
            used = db.execute("SELECT COALESCE(SUM(length(data)),0) FROM photos").fetchone()[0]
            if used + len(data) > self.max_bytes:
                raise QueueFull("local photo queue is full")
            photo_id = str(uuid4())
            db.execute(
                "INSERT INTO photos VALUES(?,?,?,?,?)",
                (photo_id, album_id, iso_utc(captured_at), kind, data),
            )
        return photo_id

    def pending(self) -> int:
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM photos").fetchone()[0]

    def flush(self, server_url: str, token: str) -> int:
        """Upload in order; retain a photo if the server does not acknowledge it."""
        if not server_url.startswith("https://") and not server_url.startswith("http://127.0.0.1:"):
            raise ValueError("archive server must use HTTPS")
        sent = 0
        with self._db() as db:
            rows = db.execute("SELECT * FROM photos ORDER BY captured_at,id").fetchall()
            for photo_id, album_id, at, kind, data in rows:
                url = f"{server_url.rstrip('/')}/api/albums/{album_id}/captures/{photo_id}"
                request = urllib.request.Request(
                    url,
                    data=data,
                    method="PUT",
                    headers={
                        "Authorization": "Bearer " + token,
                        "X-Captured-At": at,
                        "X-Image-Kind": kind,
                        "Content-Type": "application/octet-stream",
                    },
                )
                with urllib.request.urlopen(request, timeout=20) as response:
                    result = json.load(response)
                    if result.get("id") != photo_id:
                        raise RuntimeError("archive acknowledgement does not match photo")
                db.execute("DELETE FROM photos WHERE id=?", (photo_id,))
                db.commit()
                sent += 1
        return sent


class CaptureSchedule:
    """Decides when to save a photo; call with each timestamped camera frame."""

    def __init__(self, interval_seconds: int = 900):
        if interval_seconds < 60:
            raise ValueError("capture interval must be at least one minute")
        self.interval_seconds = interval_seconds
        self.last_periodic: datetime | None = None

    def due(self, at: datetime, anomaly_started: bool = False) -> bool:
        if (
            self.last_periodic is None
            or (at - self.last_periodic).total_seconds() >= self.interval_seconds
        ):
            self.last_periodic = at
            return True
        return anomaly_started
