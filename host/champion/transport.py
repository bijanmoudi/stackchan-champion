"""XiaoZhi v1 LAN transport for the existing StackChan-IDF firmware.

The device sends *raw* Opus packets (one 60-ms/16-kHz/mono frame per WS
message), not Ogg files. This adapter keeps speech/audio local, does not
persist microphone recordings, and requires a shared bearer token. This is
an integration spike: hardware echo, VAD thresholds and playback are not
validated on a physical CoreS3. Camera and touch events still need a device
integration; the stock XiaoZhi protocol carries only speech/control events.
"""

from __future__ import annotations

import asyncio
import ctypes as C
import ctypes.util
import hmac
import inspect
import io
import json
import math
import os
import re
import struct
import uuid
import wave
from collections import deque
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

RATE = 16000
FRAME_MS = 60
SAMPLES = RATE * FRAME_MS // 1000
FRAME_BYTES = SAMPLES * 2
MAX_PACKET = 4096
MAX_CONTROL = 16384
MAX_TEXT = 256
MAX_CONNECTIONS = 2
MAX_REPLY_FRAMES = 334  # 20.04 seconds, including padding
AUDIO_PARAMS = {"format": "opus", "sample_rate": RATE, "channels": 1, "frame_duration": FRAME_MS}


class TransportError(RuntimeError):
    """Invalid audio, protocol or a missing local runtime."""


class DeviceBusy(RuntimeError):
    """Connected device cannot take another event at present."""


def valid_event(event: object) -> bool:
    """Strictly limit remotely requested commands to the game event vocabulary."""
    if not isinstance(event, dict):
        return False
    kind = event.get("type")
    if kind == "start":
        return event.get("game") in ("peekaboo", "colors") and set(event) == {"type", "game"}
    if kind == "stop":
        return set(event) == {"type"}
    if kind == "face":
        return type(event.get("present")) is bool and set(event) == {"type", "present"}
    if kind == "touch":
        return event.get("color") in ("red", "blue", "yellow") and set(event) == {"type", "color"}
    if kind == "speech":
        phrase = event.get("text")
        return isinstance(phrase, str) and 0 < len(phrase.strip()) <= MAX_TEXT and set(event) == {"type", "text"}
    return False


class OpusCodec:
    """Thin ctypes wrapper around libopus; one encoder/decoder per session."""

    def __init__(self) -> None:
        name = os.environ.get("CHAMPION_OPUS_LIB") or C.util.find_library("opus")
        if not name:
            # Homebrew on Apple Silicon and Intel; ctypes discovery varies.
            for path in ("/opt/homebrew/lib/libopus.dylib", "/usr/local/lib/libopus.dylib"):
                if Path(path).is_file():
                    name = path
                    break
        if not name:
            raise TransportError("libopus is not installed; set CHAMPION_OPUS_LIB or install libopus")
        try:
            self.lib = C.CDLL(name)
        except OSError as exc:
            raise TransportError("could not load libopus") from exc
        lib = self.lib
        shortp = C.POINTER(C.c_int16)
        bytep = C.POINTER(C.c_ubyte)
        intp = C.POINTER(C.c_int)
        lib.opus_encoder_create.argtypes = [C.c_int32, C.c_int, C.c_int, intp]
        lib.opus_encoder_create.restype = C.c_void_p
        lib.opus_decoder_create.argtypes = [C.c_int32, C.c_int, intp]
        lib.opus_decoder_create.restype = C.c_void_p
        lib.opus_encoder_destroy.argtypes = [C.c_void_p]
        lib.opus_encoder_destroy.restype = None
        lib.opus_decoder_destroy.argtypes = [C.c_void_p]
        lib.opus_decoder_destroy.restype = None
        lib.opus_encode.argtypes = [C.c_void_p, shortp, C.c_int, bytep, C.c_int32]
        lib.opus_encode.restype = C.c_int32
        lib.opus_decode.argtypes = [C.c_void_p, bytep, C.c_int32, shortp, C.c_int, C.c_int]
        lib.opus_decode.restype = C.c_int
        lib.opus_packet_get_nb_samples.argtypes = [bytep, C.c_int32, C.c_int32]
        lib.opus_packet_get_nb_samples.restype = C.c_int
        err = C.c_int()
        self._encoder = self._decoder = None
        self._encoder = lib.opus_encoder_create(RATE, 1, 2048, C.byref(err))  # OPUS_APPLICATION_VOIP
        if not self._encoder or err.value != 0:
            self.close()
            raise TransportError("Opus encoder initialization failed")
        self._decoder = lib.opus_decoder_create(RATE, 1, C.byref(err))
        if not self._decoder or err.value != 0:
            self.close()
            raise TransportError("Opus decoder initialization failed")

    def close(self) -> None:
        if self._encoder:
            self.lib.opus_encoder_destroy(self._encoder)
            self._encoder = None
        if self._decoder:
            self.lib.opus_decoder_destroy(self._decoder)
            self._decoder = None

    def __enter__(self) -> OpusCodec:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def encode(self, pcm: bytes) -> bytes:
        if not self._encoder or len(pcm) != FRAME_BYTES:
            raise TransportError("expected one 60-ms PCM16 LE frame")
        samples = (C.c_int16 * SAMPLES)(*struct.unpack(f"<{SAMPLES}h", pcm))
        out = (C.c_ubyte * MAX_PACKET)()
        n = self.lib.opus_encode(self._encoder, samples, SAMPLES, out, MAX_PACKET)
        if n <= 0:
            raise TransportError("Opus encode failed")
        return bytes(out[:n])

    def decode(self, packet: bytes) -> bytes:
        if not self._decoder or not 1 <= len(packet) <= MAX_PACKET:
            raise TransportError("invalid Opus packet length")
        data = (C.c_ubyte * len(packet)).from_buffer_copy(packet)
        if self.lib.opus_packet_get_nb_samples(data, len(packet), RATE) != SAMPLES:
            raise TransportError("expected one 60-ms Opus packet")
        out = (C.c_int16 * SAMPLES)()
        n = self.lib.opus_decode(self._decoder, data, len(packet), out, SAMPLES, 0)
        if n != SAMPLES:
            raise TransportError("Opus decode failed")
        return struct.pack(f"<{SAMPLES}h", *out)


def pcm_wav(pcm: bytes) -> bytes:
    """Build an in-memory WAV suitable for the local speech adapter."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(RATE)
        writer.writeframes(pcm)
    return buffer.getvalue()


def wav_frames(source: Path | str | bytes, limit: int = MAX_REPLY_FRAMES) -> list[bytes]:
    """Read a bounded, normalized 16k mono PCM WAV and zero-pad its final frame."""
    file = io.BytesIO(source) if isinstance(source, bytes) else str(source)
    try:
        with wave.open(file, "rb") as reader:
            if (reader.getframerate(), reader.getnchannels(), reader.getsampwidth(), reader.getcomptype()) != (RATE, 1, 2, "NONE"):
                raise TransportError("expected 16kHz mono PCM16 WAV")
            count = reader.getnframes()
            if not 0 < count <= SAMPLES * limit:
                raise TransportError("WAV reply is empty or too long")
            pcm = reader.readframes(count)
            if len(pcm) != count * 2:
                raise TransportError("truncated WAV reply")
    except (OSError, EOFError, wave.Error) as exc:
        raise TransportError("invalid WAV reply") from exc
    return [pcm[i:i + FRAME_BYTES].ljust(FRAME_BYTES, b"\x00") for i in range(0, len(pcm), FRAME_BYTES)]


class TurnBuffer:
    """Simple bounded RMS VAD spike (not validated with toddler/ambient audio)."""

    def __init__(self, threshold: int = 450, max_frames: int = 134,
                 hangover: int = 9, min_voiced: int = 2) -> None:
        if threshold <= 0 or max_frames <= 0 or hangover <= 0 or min_voiced <= 0:
            raise ValueError("positive VAD parameters required")
        self.threshold, self.max_frames, self.hangover, self.min_voiced = threshold, max_frames, hangover, min_voiced
        self.reset()

    def reset(self) -> None:
        self.pre = deque(maxlen=3)
        self.frames: list[bytes] = []
        self.voiced = self.silent = 0

    def append(self, pcm: bytes) -> bytes | None:
        if len(pcm) != FRAME_BYTES:
            raise TransportError("invalid PCM frame")
        samples = struct.unpack(f"<{SAMPLES}h", pcm)
        rms = math.sqrt(sum(x * x for x in samples) / SAMPLES)
        voice = rms >= self.threshold
        if not self.frames:
            if not voice:
                self.pre.append(pcm)
                return None
            self.frames = list(self.pre)
            self.pre.clear()
        self.frames.append(pcm)
        self.voiced += int(voice)
        self.silent = 0 if voice else self.silent + 1
        if len(self.frames) >= self.max_frames or self.silent >= self.hangover:
            return self.finish()
        return None

    def finish(self) -> bytes | None:
        pcm = b"".join(self.frames) if self.voiced >= self.min_voiced else None
        self.reset()
        return pcm


def valid_headers(headers: Any, token: str) -> bool:
    auth = headers.get("authorization", "")
    # compare_digest on bytes supports all Unicode input safely.
    return bool(token and hmac.compare_digest(auth.encode(), ("Bearer " + token).encode())
                and headers.get("protocol-version") == "1"
                and re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", headers.get("device-id", ""), re.I)
                and 0 < len(headers.get("client-id", "")) <= 128)


def valid_hello(message: object) -> bool:
    if not isinstance(message, dict):
        return False
    return (message.get("type") == "hello" and type(message.get("version")) is int
            and message["version"] == 1 and message.get("transport") == "websocket"
            and message.get("audio_params") == AUDIO_PARAMS)


async def _call(callback: Callable, *args: Any) -> Any:
    if inspect.iscoroutinefunction(callback):
        return await callback(*args)
    result = await asyncio.to_thread(callback, *args)
    if inspect.isawaitable(result):
        return await result
    return result


def create_xiaozhi_router(token: str, on_event: Callable[[str, dict], dict],
                          synthesize: Callable | None = None,
                          transcribe: Callable | None = None,
                          initial_game: str = "peekaboo") -> APIRouter:
    """Attach to FastAPI via include_router().

    Callback contracts: on_event(session_id, event) -> {state, actions};
    synthesize(clip_id) -> normalized WAV path/bytes; transcribe(wav_bytes)
    -> Persian str. Callbacks may be async or sync. Sync callbacks run in
    a worker thread. Without speech adapters, text events still work, but
    real speech is unavailable; a system alert makes that gap explicit.
    """
    if initial_game not in {"peekaboo", "colors"}:
        raise ValueError("unsupported initial game")
    router = APIRouter()
    active: set[str] = set()
    # Ready sessions only, no persistent device identifier/MAC. All registry
    # operations run on the same ASGI event loop as the socket handler.
    connected: dict[str, tuple[Callable, Callable]] = {}

    def authenticated(request: Request) -> None:
        supplied = request.headers.get("authorization", "")
        if not token or not hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "Authentication required")

    async def dispatch(session_id: str, event: dict) -> bool:
        """Submit a validated event to a ready physical connection.

        Return False for no such active socket; DeviceBusy signals half-duplex
        contention/paused local capture. The existing session callback updates
        its own authoritative state before speaking.
        """
        if not valid_event(event):
            raise ValueError("Invalid device event")
        connection = connected.get(session_id)
        if connection is None:
            return False
        await connection[0](event)
        return True

    # Internal, already authenticated by callers such as the vision API.
    router.champion_dispatch = dispatch

    @router.get("/api/devices")
    async def devices(request: Request) -> dict:
        authenticated(request)
        return {"devices": [{"session_id": sid, **info()} for sid, (_, info) in connected.items()]}

    @router.post("/api/devices/{session_id}/event", status_code=202)
    async def device_event(session_id: str, request: Request) -> dict:
        authenticated(request)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                raise HTTPException(413, "Device event too large")
            raw.extend(chunk)
        try:
            event = json.loads(raw)
            if not await dispatch(session_id, event):
                raise HTTPException(404, "No ready device with that session ID")
        except (ValueError, RecursionError) as exc:
            raise HTTPException(400, "Invalid device event") from exc
        except DeviceBusy as exc:
            raise HTTPException(409, "Device is speaking, processing or inactive; try again") from exc
        return {"accepted": True, "session_id": session_id}

    @router.websocket("/xiaozhi/v1/")
    async def xiaozhi(ws: WebSocket) -> None:
        if not valid_headers(ws.headers, token):
            await ws.close(code=1008)
            return
        if len(active) >= MAX_CONNECTIONS:
            await ws.close(code=1013)
            return
        sid = uuid.uuid4().hex
        active.add(sid)
        codec: OpusCodec | None = None
        worker: asyncio.Task | None = None
        vad = TurnBuffer()
        started = False
        game_active = False
        busy = False
        tts_started = False
        send_lock = asyncio.Lock()

        async def send(kind: str, **fields: Any) -> None:
            async with send_lock:
                await ws.send_json({"session_id": sid, "type": kind, **fields})

        async def alert(message: str) -> None:
            await send("alert", message=message)

        async def do_event(event: dict) -> None:
            nonlocal tts_started
            response = await _call(on_event, sid, event)
            actions = response.get("actions", [])
            # Establish the device's half-duplex reply state before emitting
            # PCM, then always send tts stop on success/failure/abort.
            spoken = [a for a in actions if a.get("type") == "say"]
            for action in actions:
                if action.get("type") == "expression":
                    value = action.get("value")
                    # Existing firmware supports six expressions; "hide" has
                    # no equivalent. Keep neutral rather than pretending it
                    # can physically hide its eyes.
                    emotion = {"happy": "happy", "neutral": "neutral", "sad": "sad", "angry": "angry",
                               "doubt": "confused", "curious": "confused", "gentle": "neutral",
                               "sleepy": "sleepy", "hide": "neutral", "hidden": "neutral",
                               "excited": "happy"}.get(value, "neutral")
                    await send("llm", emotion=emotion)
            if not spoken:
                return
            if synthesize is None or codec is None:
                await alert("Persian audio unavailable; configure local WAV/Piper and libopus")
                # Text-only TTS events do not claim audible output.
            await send("tts", state="start")
            tts_started = True
            remaining = MAX_REPLY_FRAMES
            try:
                for action in spoken:
                    await send("tts", state="sentence_start", text=str(action.get("text", ""))[:MAX_TEXT])
                    if synthesize is None or codec is None:
                        continue
                    try:
                        source = await _call(synthesize, action.get("clip", ""))
                        frames = wav_frames(source, remaining)
                    except Exception:
                        await alert("Persian clip unavailable or invalid WAV")
                        continue
                    remaining -= len(frames)
                    deadline = asyncio.get_running_loop().time()
                    for pcm in frames:
                        packet = codec.encode(pcm)
                        async with send_lock:
                            await ws.send_bytes(packet)
                        deadline += FRAME_MS / 1000
                        await asyncio.sleep(max(0, deadline - asyncio.get_running_loop().time()))
            finally:
                # websocket cancellation/disconnect is handled by outer loop.
                await send("tts", state="stop")
                tts_started = False

        async def process(event: dict | None = None, pcm: bytes | None = None) -> None:
            nonlocal busy
            try:
                if pcm is not None:
                    if transcribe is None:
                        return
                    try:
                        speech = await _call(transcribe, pcm_wav(pcm))
                    except Exception:
                        await alert("Local Persian speech recognition unavailable")
                        return
                    if not isinstance(speech, str) or not speech.strip():
                        return
                    event = {"type": "speech", "text": speech.strip()[:MAX_TEXT]}
                if event is not None:
                    if event.get("type") == "speech":
                        await send("stt", text=event["text"])
                    await do_event(event)
            except asyncio.CancelledError:
                raise
            except (RuntimeError, WebSocketDisconnect):
                # Receiver handles actual disconnect. Runtime errors from a
                # local action should not leave busy state or audio latched.
                pass
            except Exception:
                await alert("Champion game action failed")
            finally:
                busy = False
                vad.reset()

        def launch(event: dict | None = None, pcm: bytes | None = None) -> None:
            nonlocal worker, busy
            if busy:
                return  # half-duplex device cannot accept simultaneous replies
            busy = True
            worker = asyncio.create_task(process(event, pcm))

        async def abort() -> None:
            nonlocal worker, busy, tts_started
            had_tts = tts_started
            if worker and not worker.done():
                worker.cancel()
                try:
                    await worker
                except (asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                    pass
            worker = None
            busy = False
            vad.reset()
            # If no TTS section had begun, firmware still expects a stop
            # response to reset its half-duplex conversation state.
            if not had_tts:
                await send("tts", state="stop")
            tts_started = False

        def info() -> dict:
            return {"ready": started, "busy": busy, "game_active": game_active}

        async def submit(event: dict) -> None:
            nonlocal game_active
            if event["type"] == "stop":
                # Stop is always accepted even while speaking. The stock
                # firmware may still send microphone packets while its
                # Conversation Mode is selected; drop these locally and do
                # not run ASR until an explicit new start.
                game_active = False
                if busy:
                    await abort()
                vad.reset()
                launch(event)
                return
            if busy or (not game_active and event["type"] != "start"):
                raise DeviceBusy("device busy or game inactive")
            if event["type"] == "start":
                game_active = True
            launch(event)

        try:
            await ws.accept()
            try:
                first = await asyncio.wait_for(ws.receive(), timeout=8)
            except TimeoutError:
                await ws.close(code=1008)
                return
            raw = first.get("text")
            if raw is None or len(raw.encode()) > MAX_CONTROL:
                await ws.close(code=1003)
                return
            try:
                hello = json.loads(raw)
            except (ValueError, RecursionError):
                await ws.close(code=1003)
                return
            if not valid_hello(hello):
                await ws.close(code=1008)
                return
            try:
                codec = OpusCodec()
            except TransportError:
                # Continue control handshake in diagnostic mode; clearly no audio.
                codec = None
            await send("hello", version=1, transport="websocket", audio_params=AUDIO_PARAMS)
            if codec is None:
                await alert("libopus is missing: diagnostic mode only")
            if transcribe is None:
                await alert("Local Persian speech recognition is not configured")
            while True:
                message = await ws.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                packet = message.get("bytes")
                if packet is not None:
                    if len(packet) > MAX_PACKET:
                        await ws.close(code=1009)
                        break
                    if not started or not game_active or busy or codec is None or transcribe is None:
                        continue
                    try:
                        utterance = vad.append(codec.decode(packet))
                    except TransportError:
                        # Bad packets never enter the VAD buffer.
                        continue
                    if utterance is not None:
                        launch(pcm=utterance)
                    continue
                raw = message.get("text")
                if raw is None or len(raw.encode()) > MAX_CONTROL:
                    await ws.close(code=1009)
                    break
                try:
                    control = json.loads(raw)
                except (ValueError, RecursionError):
                    await ws.close(code=1003)
                    break
                if not isinstance(control, dict) or control.get("session_id", sid) != sid:
                    await ws.close(code=1008)
                    break
                kind = control.get("type")
                state = control.get("state")
                if kind == "listen" and state == "start" and control.get("mode") == "auto":
                    if not started:
                        started = True
                        game_active = True
                        connected[sid] = (submit, info)
                        launch({"type": "start", "game": initial_game})
                elif started and game_active and kind == "listen" and state == "detect":
                    phrase = control.get("text")
                    if isinstance(phrase, str) and 0 < len(phrase.strip()) <= MAX_TEXT:
                        launch({"type": "speech", "text": phrase.strip()})
                elif started and game_active and kind == "listen" and state == "stop":
                    utterance = vad.finish()
                    if utterance is not None:
                        launch(pcm=utterance)
                elif started and kind == "abort":
                    await abort()
                elif started and kind == "champion_event":
                    # Optional future firmware extension, never required for
                    # existing XiaoZhi clients. No arbitrary command allowed.
                    event = control.get("event")
                    if not valid_event(event) or event["type"] not in ("touch", "face", "stop"):
                        await send("champion_event_result", accepted=False, reason="invalid_event")
                        continue
                    try:
                        await submit(event)
                    except DeviceBusy:
                        await send("champion_event_result", accepted=False, reason="busy")
                    else:
                        await send("champion_event_result", accepted=True)
                # Unknown control/MCP responses are ignored; no arbitrary
                # commands or firmware motion are accepted in this spike.
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            connected.pop(sid, None)
            if worker and not worker.done():
                worker.cancel()
                try:
                    await worker
                except (asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                    pass
            vad.reset()
            if codec:
                codec.close()
            active.discard(sid)

    return router
