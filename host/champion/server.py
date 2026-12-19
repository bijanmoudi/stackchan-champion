"""HTTP simulator/debug API and optional XiaoZhi device transport."""
from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .sessions import Sessions
from .speech import InvalidAudio, SpeechService, SpeechUnavailable, UnknownPhrase
from .vision import FacePresenceDetector, InvalidImage, VisionUnavailable

STATIC = Path(__file__).resolve().parents[1] / "static"
MAX_AUDIO = 512 * 1024
MAX_IMAGE = 768 * 1024
MAX_REQUEST = 1024 * 1024

def create_app(*, token: str | None = None, speech_service=None, detector=None, sessions=None) -> FastAPI:
    auth_token = os.getenv("CHAMPION_TOKEN", "") if token is None else token
    speech = speech_service if speech_service is not None else SpeechService()
    vision = detector if detector is not None else FacePresenceDetector(max_bytes=MAX_IMAGE)
    store = sessions if sessions is not None else Sessions()
    app = FastAPI(title="Champion Server", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions = store
    app.state.speech = speech

    @app.middleware("http")
    async def api_security(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and request.method not in ("GET", "HEAD", "OPTIONS"):
            from urllib.parse import urlsplit
            if urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail":"Cross-origin writes are not allowed"}, status_code=403)
        if request.url.path.startswith("/api/"):
            if auth_token:
                supplied = request.headers.get("authorization", "")
                if not hmac.compare_digest(supplied.encode(), ("Bearer " + auth_token).encode()):
                    return JSONResponse({"detail":"Authentication required"}, status_code=401)
            length = request.headers.get("content-length")
            if request.method == "POST" and request.headers.get("content-type", "").startswith("multipart/") and not length:
                return JSONResponse({"detail":"Content-Length required for image upload"}, status_code=411)
            if length:
                try:
                    if int(length) < 0 or int(length) > MAX_REQUEST:
                        return JSONResponse({"detail":"Request too large"}, status_code=413)
                except ValueError:
                    return JSONResponse({"detail":"Invalid Content-Length"}, status_code=400)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def execute(session_id: str, event: dict) -> dict:
        try:
            return store.event(session_id, event)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/health")
    def health():
        return {"ok":True,"version":"0.1.0"}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/session/{session_id}")
    def session(session_id: str):
        try:
            return store.get(session_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/session/{session_id}/event")
    async def event(session_id: str, request: Request):
        raw = await bounded_body(request, 4096)
        try:
            import json
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Invalid JSON event") from exc
        if not isinstance(data, dict):
            raise HTTPException(400,"Event must be an object")
        return await execute_or_device(session_id, data)

    @app.get("/api/audio/{clip}.wav")
    def audio(clip: str):
        try:
            path = speech.synthesize(clip)
            return FileResponse(path, media_type="audio/wav", headers={"Cache-Control":"no-store"})
        except UnknownPhrase as exc:
            raise HTTPException(404, "Unknown phrase") from exc
        except SpeechUnavailable as exc:
            raise HTTPException(503, "Speech output is not configured; see setup guide") from exc
        except InvalidAudio as exc:
            raise HTTPException(422, "Invalid audio asset") from exc

    @app.post("/api/session/{session_id}/audio")
    async def recognize(session_id: str, request: Request):
        # Raw mono PCM WAV is intentionally bounded; no server-side recording archive.
        raw = await bounded_body(request, MAX_AUDIO)
        try:
            text = await run_in_threadpool(speech.transcribe, raw)
        except InvalidAudio as exc:
            raise HTTPException(400, "Invalid audio") from exc
        except SpeechUnavailable as exc:
            raise HTTPException(503, "Speech recognition is not configured") from exc
        result = await execute_or_device(session_id, {"type":"speech","text":text.strip() or "نامفهوم"})
        result["transcript"] = text
        return result

    @app.post("/api/session/{session_id}/image")
    async def image(session_id: str, file: UploadFile = File(...)):
        try:
            raw = await file.read(MAX_IMAGE + 1)
        finally:
            await file.close()
        if len(raw) > MAX_IMAGE:
            raise HTTPException(413, "Image too large")
        try:
            detection = await run_in_threadpool(vision.detect, raw)
        except InvalidImage as exc:
            raise HTTPException(400, "Invalid image") from exc
        except VisionUnavailable as exc:
            raise HTTPException(503, "Local vision dependency is not installed") from exc
        result = await execute_or_device(session_id, {"type":"face","present":detection.present})
        result["vision"] = {"present":detection.present, "face_count":detection.face_count}
        return result

    # Existing GC0308 one-shot capture returns raw RGB565BE/gray bytes.
    @app.post("/api/session/{session_id}/frame")
    async def frame(session_id: str, request: Request):
        raw = await bounded_body(request, MAX_IMAGE)
        try:
            width = int(request.headers["x-frame-width"])
            height = int(request.headers["x-frame-height"])
            fmt = request.headers["x-frame-format"]
            detection = await run_in_threadpool(vision.detect_raw, raw, width, height, fmt)
        except (ValueError, KeyError, InvalidImage) as exc:
            raise HTTPException(400, "Invalid frame headers or data") from exc
        except VisionUnavailable as exc:
            raise HTTPException(503, "Local vision dependency is not installed") from exc
        result = await execute_or_device(session_id, {"type":"face","present":detection.present})
        result["vision"] = {"present":detection.present, "face_count":detection.face_count}
        return result

    from .transport import DeviceBusy, create_xiaozhi_router
    router = create_xiaozhi_router(
        token=auth_token,
        on_event=store.event,
        synthesize=speech.synthesize,
        transcribe=speech.transcribe,
        initial_game=os.getenv("CHAMPION_INITIAL_GAME","peekaboo"),
    )
    app.include_router(router)

    async def execute_or_device(session_id: str, event: dict) -> dict:
        try:
            if await router.champion_dispatch(session_id, event):
                result = store.get(session_id)
                result["queued"] = True
                return result
        except DeviceBusy as exc:
            raise HTTPException(409, "Device is busy") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return execute(session_id, event)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app

async def bounded_body(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "Request too large")
        data.extend(chunk)
    return bytes(data)
