"""Archive HTTP API. Run behind HTTPS with ARCHIVE_TOKEN in the server environment."""

import hmac
import os
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from .archive import ArchiveError, ArchiveStore
from .auth import verify_password


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class Start(BaseModel):
    device_id: str


class Measurement(BaseModel):
    id: str
    device_id: str
    measured_at: datetime
    minimum_c: float
    maximum_c: float


class Anomaly(BaseModel):
    id: str
    device_id: str
    started_at: datetime
    ended_at: datetime | None = None
    excess_c: float


class Cameras(BaseModel):
    visible: bool
    thermal: bool


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=512)


def create_app(root: Path, device_token: str, web_password_hash: str) -> FastAPI:
    if len(device_token) < 24 or not web_password_hash.startswith("pbkdf2_sha256$"):
        raise ValueError("device token and panel password hash must be configured")
    store = ArchiveStore(root)
    app = FastAPI(title="Thermografree Archive API")

    def valid_session(value: str | None) -> bool:
        if not value:
            return False
        try:
            expiry_text, signature = value.split(".", 1)
            expiry = int(expiry_text)
        except ValueError:
            return False
        expected = hmac.new(web_password_hash.encode(), expiry_text.encode(), sha256).hexdigest()
        return expiry > int(time.time()) and hmac.compare_digest(signature, expected)

    def authenticated(request: Request) -> bool:
        bearer = request.headers.get("authorization", "")
        return hmac.compare_digest(bearer, "Bearer " + device_token) or valid_session(
            request.cookies.get("thermografree_session")
        )

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        public = path in {"/login", "/api/login", "/healthz", "/favicon.svg"} or path.startswith("/fonts/")
        if not public and not authenticated(request):
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Authentication required"}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        response = await call_next(request)
        response.headers["Cache-Control"] = (
            "public, max-age=86400" if path.startswith("/fonts/") or path == "/favicon.svg" else "private, no-store"
        )
        return response

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/login")
    def login_page(request: Request):
        if authenticated(request):
            return RedirectResponse("/", status_code=303)
        return FileResponse(Path(__file__).parent / "login.html")

    @app.post("/api/login")
    def login(body: Login, request: Request):
        if not verify_password(body.password, web_password_hash):
            raise HTTPException(401, "Invalid password")
        expiry = str(int(time.time()) + 12 * 60 * 60)
        signature = hmac.new(web_password_hash.encode(), expiry.encode(), sha256).hexdigest()
        response = JSONResponse({"ok": True})
        response.set_cookie(
            "thermografree_session",
            f"{expiry}.{signature}",
            max_age=12 * 60 * 60,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
            path="/",
        )
        return response

    @app.post("/api/logout")
    def logout():
        response = JSONResponse({"ok": True})
        response.delete_cookie("thermografree_session", path="/")
        return response

    @app.get("/api/cameras/{device_id}")
    def cameras(device_id: str, authorization: str | None = Header(default=None)):
        try:
            return store.cameras(device_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/cameras/{device_id}")
    def update_cameras(
        device_id: str, body: Cameras, authorization: str | None = Header(default=None)
    ):
        try:
            store.update_cameras(device_id, body.visible, body.thermal)
            return store.cameras(device_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/statistics")
    def statistics(
        device_id: str = "thrm",
        period: str = "day",
        authorization: str | None = Header(default=None),
    ):
        days = {"day": 1, "week": 7, "month": 30}.get(period)
        if days is None:
            raise HTTPException(400, "Invalid period")
        now = datetime.now(UTC)
        try:
            return store.statistics(device_id, now - timedelta(days=days), now)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/measurements/{item_id}")
    def measurement(
        item_id: str, body: Measurement, authorization: str | None = Header(default=None)
    ):
        if item_id != body.id:
            raise HTTPException(400, "ID mismatch")
        try:
            store.add_measurement(
                body.id, body.device_id, body.measured_at, body.minimum_c, body.maximum_c
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": item_id}

    @app.put("/api/anomalies/{item_id}")
    def anomaly(item_id: str, body: Anomaly, authorization: str | None = Header(default=None)):
        if item_id != body.id:
            raise HTTPException(400, "ID mismatch")
        try:
            store.add_anomaly(
                body.id, body.device_id, body.started_at, body.ended_at, body.excess_c
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"id": item_id}

    def fail(exc: ArchiveError) -> None:
        status = 404 if "not found" in str(exc) else 409 if "conflicts" in str(exc) else 400
        raise HTTPException(status, str(exc)) from exc

    @app.get("/api/albums")
    def albums(authorization: str | None = Header(default=None), device_id: str | None = None):
        return store.albums(device_id)

    @app.post("/api/albums")
    def start(body: Start, authorization: str | None = Header(default=None)):
        try:
            return store.start(body.device_id, datetime.now(UTC))
        except ArchiveError as exc:
            fail(exc)

    @app.post("/api/albums/{album_id}/finish")
    def finish(album_id: str, authorization: str | None = Header(default=None)):
        try:
            return store.finish(album_id, datetime.now(UTC))
        except ArchiveError as exc:
            fail(exc)

    @app.patch("/api/albums/{album_id}")
    def rename(album_id: str, body: Rename, authorization: str | None = Header(default=None)):
        try:
            return store.rename(album_id, body.title)
        except ArchiveError as exc:
            fail(exc)

    @app.get("/api/albums/{album_id}/captures")
    def captures(album_id: str, authorization: str | None = Header(default=None)):
        try:
            return store.captures(album_id)
        except ArchiveError as exc:
            fail(exc)

    @app.get("/api/albums/{album_id}/statistics")
    def album_statistics(album_id: str, authorization: str | None = Header(default=None)):
        try:
            return store.album_statistics(album_id)
        except ArchiveError as exc:
            fail(exc)

    @app.put("/api/albums/{album_id}/captures/{capture_id}")
    async def upload(
        album_id: str,
        capture_id: str,
        request: Request,
        authorization: str | None = Header(default=None),
        x_captured_at: str = Header(),
        x_image_kind: str = Header(),
    ):
        data = bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data) > 5_000_000:
                raise HTTPException(413, "Image too large")
        try:
            at = datetime.fromisoformat(x_captured_at.replace("Z", "+00:00"))
            return store.add_capture(album_id, capture_id, at, x_image_kind, bytes(data))
        except (ValueError, ArchiveError) as exc:
            fail(ArchiveError(str(exc)))

    @app.get("/api/captures/{capture_id}")
    def image(capture_id: str, authorization: str | None = Header(default=None)):
        try:
            item, data = store.image(capture_id)
        except ArchiveError as exc:
            fail(exc)
        mime = (
            "image/jpeg"
            if data.startswith(b"\xff\xd8")
            else "image/png"
            if data.startswith(b"\x89PNG")
            else "application/octet-stream"
        )
        return Response(data, media_type=mime, headers={"Cache-Control": "private, no-store"})

    @app.get("/")
    def home():
        return FileResponse(Path(__file__).parent / "home.html")

    @app.get("/archive")
    def ui():
        return FileResponse(Path(__file__).parent / "archive_ui.html")

    @app.get("/statistics")
    def statistics_page():
        return FileResponse(Path(__file__).parent / "statistics.html")

    @app.get("/statistics.html")
    def statistics_file():
        return FileResponse(Path(__file__).parent / "statistics.html")

    @app.get("/home.html")
    def home_file():
        return FileResponse(Path(__file__).parent / "home.html")

    @app.get("/fonts/{filename}")
    def sf_font(filename: str):
        if filename not in {
            "SFUIText-Light.ttf",
            "SFUIText-Regular.ttf",
            "SFUIText-Semibold.ttf",
            "SFUIText-Bold_0.ttf",
            "UbuntuMono.otf",
        }:
            raise HTTPException(404)
        return FileResponse(Path(__file__).parent / "fonts" / filename)

    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(Path(__file__).parent / "favicon.svg", media_type="image/svg+xml")

    @app.get("/archive_ui.html")
    def archive_file():
        return FileResponse(Path(__file__).parent / "archive_ui.html")

    return app


def main() -> None:
    import uvicorn

    device_token = os.environ.get("THERMOGRAFREE_DEVICE_TOKEN", "")
    web_password_hash = os.environ.get("THERMOGRAFREE_WEB_PASSWORD_HASH", "")
    root = Path(os.environ.get("THERMOGRAFREE_ARCHIVE_ROOT", "./server-data"))
    app = create_app(root, device_token, web_password_hash)
    host = os.environ.get("THERMOGRAFREE_ARCHIVE_HOST", "127.0.0.1")
    port = int(os.environ.get("THERMOGRAFREE_ARCHIVE_PORT", "8765"))
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
