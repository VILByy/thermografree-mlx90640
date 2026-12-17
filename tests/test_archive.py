import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

try:
    from fastapi.testclient import TestClient

    from thermografree.archive_api import create_app
except ImportError:
    TestClient = None

from thermografree.archive import ArchiveStore
from thermografree.archive_client import CaptureSchedule, PhotoQueue, QueueFull
from thermografree.archive_demo import seed
from thermografree.auth import password_hash, verify_password

PNG = b"\x89PNG\r\n\x1a\n" + b"example image"
TOKEN = "a" * 32
PASSWORD = "a-long-panel-password"
PASSWORD_HASH = password_hash(PASSWORD)


@unittest.skipIf(TestClient is None, "Install archive extras for API tests")
class ArchiveTests(unittest.TestCase):
    def test_album_upload_rename_and_finish(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp), TOKEN, PASSWORD_HASH))
            headers = {"Authorization": "Bearer " + TOKEN}
            self.assertIn("Управление отслеживанием", client.get("/", headers=headers).text)
            self.assertIn(
                "Максимальная температура", client.get("/statistics", headers=headers).text
            )
            self.assertEqual(client.get("/api/albums").status_code, 401)
            album = client.post("/api/albums", json={"device_id": "pi_1"}, headers=headers).json()
            capture_id = str(uuid4())
            upload_headers = {
                **headers,
                "X-Captured-At": datetime.now(UTC).isoformat(),
                "X-Image-Kind": "visible",
            }
            url = f"/api/albums/{album['id']}/captures/{capture_id}"
            self.assertEqual(client.put(url, content=PNG, headers=upload_headers).status_code, 200)
            self.assertEqual(client.put(url, content=PNG, headers=upload_headers).status_code, 200)
            self.assertEqual(
                len(client.get(url.rsplit("/", 2)[0] + "/captures", headers=headers).json()), 1
            )
            self.assertEqual(
                client.get(f"/api/captures/{capture_id}", headers=headers).content, PNG
            )
            renamed = client.patch(
                f"/api/albums/{album['id']}", json={"title": "Щит 1"}, headers=headers
            ).json()
            self.assertEqual(renamed["title"], "Щит 1")
            ended = client.post(f"/api/albums/{album['id']}/finish", headers=headers).json()
            self.assertEqual(ended["title"], "Щит 1")
            self.assertEqual(
                client.get("/api/albums", headers=headers).json()[0]["capture_count"], 1
            )

    def test_login_gates_pages_and_persists_across_tabs(self):
        self.assertTrue(verify_password(PASSWORD, PASSWORD_HASH))
        self.assertFalse(verify_password("wrong-password", PASSWORD_HASH))
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp), TOKEN, PASSWORD_HASH))
            self.assertEqual(client.get("/healthz").json(), {"ok": True})
            self.assertEqual(client.get("/", follow_redirects=False).headers["location"], "/login")
            self.assertEqual(client.get("/statistics", follow_redirects=False).status_code, 303)
            self.assertEqual(client.get("/api/albums").status_code, 401)
            self.assertIn("Вход в панель", client.get("/login").text)
            font = client.get("/fonts/SFUIText-Light.ttf")
            self.assertEqual(font.status_code, 200)
            self.assertIn("max-age", font.headers["cache-control"])
            mono = client.get("/fonts/UbuntuMono.otf")
            self.assertEqual(mono.status_code, 200)
            self.assertGreater(len(mono.content), 100_000)
            self.assertEqual(client.post("/api/login", json={"password": "wrong"}).status_code, 401)
            self.assertEqual(client.post("/api/login", json={"password": TOKEN}).status_code, 401)
            response = client.post("/api/login", json={"password": PASSWORD})
            self.assertEqual(response.status_code, 200)
            self.assertIn("httponly", response.headers["set-cookie"].lower())
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/statistics").status_code, 200)
            self.assertEqual(client.get("/archive").status_code, 200)
            self.assertEqual(client.get("/api/albums").status_code, 200)
            self.assertEqual(client.post("/api/logout").status_code, 200)
            self.assertEqual(client.get("/", follow_redirects=False).status_code, 303)

    def test_queue_budget_and_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            queue = PhotoQueue(Path(tmp) / "photos.sqlite3", max_bytes=len(PNG))
            now = datetime.now(UTC)
            queue.put("album", now, "visible", PNG)
            self.assertEqual(queue.pending(), 1)
            with self.assertRaises(QueueFull):
                queue.put("album", now, "visible", PNG)
            self.assertEqual(PhotoQueue(Path(tmp) / "photos.sqlite3").pending(), 1)
            schedule = CaptureSchedule()
            self.assertTrue(schedule.due(now))
            self.assertFalse(schedule.due(now + timedelta(minutes=5)))
            self.assertTrue(schedule.due(now + timedelta(minutes=5), anomaly_started=True))
            self.assertTrue(schedule.due(now + timedelta(minutes=15)))

    def test_statistics_accepts_measurements_and_anomalies(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp), TOKEN, PASSWORD_HASH))
            headers = {"Authorization": "Bearer " + TOKEN}
            moment = datetime.now(UTC) - timedelta(minutes=2)
            measure_id, anomaly_id = str(uuid4()), str(uuid4())
            measurement = {
                "id": measure_id,
                "device_id": "thrm",
                "measured_at": moment.isoformat(),
                "minimum_c": 21.2,
                "maximum_c": 37.5,
            }
            self.assertEqual(
                client.put(
                    f"/api/measurements/{measure_id}", json=measurement, headers=headers
                ).status_code,
                200,
            )
            anomaly = {
                "id": anomaly_id,
                "device_id": "thrm",
                "started_at": moment.isoformat(),
                "ended_at": None,
                "excess_c": 5.4,
            }
            self.assertEqual(
                client.put(
                    f"/api/anomalies/{anomaly_id}", json=anomaly, headers=headers
                ).status_code,
                200,
            )
            data = client.get("/api/statistics?period=day", headers=headers).json()
            self.assertEqual(data["points"][0]["maximum_c"], 37.5)
            self.assertEqual(data["anomalies"][0]["excess_c"], 5.4)

    def test_camera_status_requires_fresh_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp), TOKEN, PASSWORD_HASH))
            headers = {"Authorization": "Bearer " + TOKEN}
            self.assertEqual(
                client.get("/api/cameras/thrm", headers=headers).json()["visible"], False
            )
            result = client.put(
                "/api/cameras/thrm", json={"visible": True, "thermal": False}, headers=headers
            )
            self.assertEqual(result.status_code, 200)
            self.assertEqual(
                client.get("/api/cameras/thrm", headers=headers).json()["visible"], True
            )

    def test_demo_albums_are_labelled_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(seed(root), 3)
            self.assertEqual(seed(root), 0)
            client = TestClient(create_app(root, TOKEN, PASSWORD_HASH))
            albums = client.get("/api/albums", headers={"Authorization": "Bearer " + TOKEN}).json()
            self.assertEqual(len(albums), 3)
            self.assertTrue(all(album["title"].startswith("Демо ·") for album in albums))
            self.assertTrue(all(album["capture_count"] == 3 for album in albums))
            for album in albums:
                stats = client.get(
                    f"/api/albums/{album['id']}/statistics",
                    headers={"Authorization": "Bearer " + TOKEN},
                ).json()
                self.assertEqual(len(stats["points"]), 19)
                self.assertEqual(stats["started_at"], album["started_at"])
            self.assertEqual(
                client.get(
                    "/api/albums/missing/statistics",
                    headers={"Authorization": "Bearer " + TOKEN},
                ).status_code,
                404,
            )

    def test_existing_demo_albums_gain_statistics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ArchiveStore(root)
            start = datetime.now(UTC) - timedelta(days=1, hours=2)
            album = store.start("demo", start)
            store.finish(album["id"], start + timedelta(minutes=90))
            store.rename(album["id"], "Демо · Электрощит")
            self.assertEqual(seed(root), 0)
            self.assertEqual(len(store.album_statistics(album["id"])["points"]), 19)
            self.assertEqual(seed(root), 0)
            self.assertEqual(len(store.album_statistics(album["id"])["points"]), 19)


if __name__ == "__main__":
    unittest.main()
