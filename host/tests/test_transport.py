import io
import math
import struct
import unittest
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from champion.transport import (
    AUDIO_PARAMS, FRAME_BYTES, MAX_CONTROL, MAX_PACKET, RATE, SAMPLES,
    OpusCodec, TransportError, TurnBuffer, create_xiaozhi_router, pcm_wav,
    valid_hello, wav_frames,
)

HEADERS = {
    "authorization": "Bearer test-secret",
    "protocol-version": "1",
    "device-id": "02:00:00:00:00:01",
    "client-id": "00000000-0000-0000-0000-020000000001",
}
HELLO = {"type": "hello", "version": 1, "transport": "websocket", "features": {"mcp": True}, "audio_params": AUDIO_PARAMS}
PATH = "/xiaozhi/v1/"
VOICE = struct.pack(f"<{SAMPLES}h", *(int(8000 * math.sin(2 * math.pi * 440 * i / RATE)) for i in range(SAMPLES)))
SILENCE = b"\x00" * FRAME_BYTES


def require_codec(test):
    try:
        return OpusCodec()
    except TransportError:
        test.skipTest("libopus unavailable")


def client_for(handler, **kwargs):
    app = FastAPI()
    app.include_router(create_xiaozhi_router("test-secret", handler, **kwargs))
    return TestClient(app)


def connect_hello(ws):
    ws.send_json(HELLO)
    hello = ws.receive_json()
    assert hello["type"] == "hello", hello
    assert hello["audio_params"] == AUDIO_PARAMS, hello
    return hello["session_id"]


class AudioTests(unittest.TestCase):
    def test_roundtrip_raw_opus(self):
        with require_codec(self) as codec:
            packet = codec.encode(VOICE)
            self.assertTrue(packet)
            self.assertFalse(packet.startswith(b"OggS"))
            decoded = codec.decode(packet)
            self.assertEqual(len(decoded), FRAME_BYTES)
            self.assertGreater(max(struct.unpack(f"<{SAMPLES}h", decoded)), 100)
            for invalid in [b"", b"x" * (MAX_PACKET + 1), b"\xff"]:
                with self.assertRaises(TransportError):
                    codec.decode(invalid)
            with self.assertRaises(TransportError):
                codec.encode(b"x")

    def test_validated_wav_and_frame_padding(self):
        data = pcm_wav(VOICE + b"\x01\x00")
        frames = wav_frames(data)
        self.assertEqual(frames, [VOICE, b"\x01\x00" + bytes(FRAME_BYTES - 2)])
        with wave.open(io.BytesIO(data), "rb") as reader:
            self.assertEqual(reader.getframerate(), RATE)
        with self.assertRaises(TransportError):
            wav_frames(data, limit=1)
        with self.assertRaises(TransportError):
            wav_frames(b"not a wav")
        bad = io.BytesIO()
        with wave.open(bad, "wb") as writer:
            writer.setnchannels(2)
            writer.setsampwidth(2)
            writer.setframerate(RATE)
            writer.writeframes(VOICE)
        with self.assertRaises(TransportError):
            wav_frames(bad.getvalue())

    def test_vad_pre_roll_min_duration_and_bound(self):
        vad = TurnBuffer(threshold=400, max_frames=20, hangover=3)
        for _ in range(50):
            self.assertIsNone(vad.append(SILENCE))
        self.assertEqual(len(vad.pre), 3)
        self.assertIsNone(vad.append(VOICE))
        for _ in range(3):
            self.assertIsNone(vad.append(SILENCE))  # too brief, reject
        self.assertIsNone(vad.append(VOICE))
        self.assertIsNone(vad.append(VOICE))
        self.assertIsNone(vad.append(SILENCE))
        self.assertIsNone(vad.append(SILENCE))
        turn = vad.append(SILENCE)
        self.assertIsNotNone(turn)
        self.assertLessEqual(len(turn), 20 * FRAME_BYTES)
        vad = TurnBuffer(max_frames=5, hangover=10)
        for _ in range(4):
            self.assertIsNone(vad.append(VOICE))
        self.assertEqual(len(vad.append(VOICE)), 5 * FRAME_BYTES)
        self.assertEqual(vad.frames, [])


class ProtocolTests(unittest.TestCase):
    def test_strict_hello(self):
        self.assertTrue(valid_hello(HELLO))
        for message in [{}, [], {**HELLO, "version": True}, {**HELLO, "transport": "udp"}, {**HELLO, "audio_params": {**AUDIO_PARAMS, "sample_rate": 24000}}]:
            self.assertFalse(valid_hello(message))

    def test_denies_missing_wrong_tokens_and_headers(self):
        client = client_for(lambda *_: {"actions": []})
        for headers in [{}, {**HEADERS, "authorization": "Bearer wrong"}, {**HEADERS, "protocol-version": "2"}, {**HEADERS, "device-id": "not-mac"}]:
            with self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect(PATH, headers=headers):
                    pass

    def test_wrong_hello_and_oversized_packet(self):
        client = client_for(lambda *_: {"actions": []}, transcribe=lambda _: "")
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            ws.send_json({**HELLO, "version": 2})
            with self.assertRaises(WebSocketDisconnect) as error:
                ws.receive_json()
            self.assertEqual(error.exception.code, 1008)
        with client.websocket_connect(PATH, headers=HEADERS) as ws:
            connect_hello(ws)
            # Some environments will also emit a libopus-not-installed alert.
            ws.send_bytes(bytes(MAX_PACKET + 1))
            with self.assertRaises(WebSocketDisconnect) as error:
                while True:
                    ws.receive_json()
            self.assertEqual(error.exception.code, 1009)

    def test_live_text_and_audio_protocol_roundtrip(self):
        with require_codec(self) as client_codec:
            events, received_wav = [], []
            def handle(sid, event):
                events.append((sid, event))
                return {"state": {}, "actions": [{"type": "expression", "value": "happy"}, {"type": "say", "text": "سلام", "clip": "test"}]}
            def transcribe(data):
                received_wav.append(data)
                with wave.open(io.BytesIO(data), "rb") as reader:
                    self.assertEqual(reader.getframerate(), RATE)
                    self.assertEqual(reader.getnchannels(), 1)
                    self.assertGreater(reader.getnframes(), 0)
                return "قرمز"
            client = client_for(handle, synthesize=lambda _: pcm_wav(VOICE), transcribe=transcribe)
            with client.websocket_connect(PATH, headers=HEADERS) as ws:
                sid = connect_hello(ws)
                def reply():
                    self.assertEqual(ws.receive_json()["type"], "llm")
                    self.assertEqual(ws.receive_json()["state"], "start")
                    self.assertEqual(ws.receive_json()["text"], "سلام")
                    downlink = ws.receive_bytes()
                    self.assertEqual(len(client_codec.decode(downlink)), FRAME_BYTES)
                    self.assertEqual(ws.receive_json()["state"], "stop")
                ws.send_json({"session_id": sid, "type": "listen", "state": "start", "mode": "auto"})
                reply()
                self.assertEqual(events[0], (sid, {"type": "start", "game": "peekaboo"}))
                # Firmware sends text with listen/detect; Persian must roundtrip.
                ws.send_json({"session_id": sid, "type": "listen", "state": "detect", "text": "آبی"})
                self.assertEqual(ws.receive_json()["text"], "آبی")
                reply()
                self.assertEqual(events[1][1], {"type": "speech", "text": "آبی"})
                # Host receives raw Opus voice + a bounded silence tail. The
                # STT backend is deliberately a fake: this tests wire/audio,
                # not actual Persian recognition quality.
                for frame in [VOICE] * 6 + [SILENCE] * 18:
                    ws.send_bytes(client_codec.encode(frame))
                self.assertEqual(ws.receive_json()["text"], "قرمز")
                reply()
                self.assertEqual(events[2][1], {"type": "speech", "text": "قرمز"})
                self.assertEqual(len(received_wav), 1)

    def test_abort_releases_half_duplex_playback(self):
        with require_codec(self):
            actions = lambda *_: {"actions": [{"type": "say", "text": "سلام", "clip": "test"}]}
            client = client_for(actions, synthesize=lambda _: pcm_wav(VOICE * 100), transcribe=lambda _: "")
            with client.websocket_connect(PATH, headers=HEADERS) as ws:
                sid = connect_hello(ws)
                ws.send_json({"session_id": sid, "type": "listen", "state": "start", "mode": "auto"})
                self.assertEqual(ws.receive_json()["state"], "start")
                self.assertEqual(ws.receive_json()["state"], "sentence_start")
                ws.receive_bytes()
                ws.send_json({"session_id": sid, "type": "abort"})
                while True:
                    message = ws.receive()
                    if "text" in message:
                        import json
                        self.assertEqual(json.loads(message["text"])["state"], "stop")
                        break
                ws.send_json({"session_id": sid, "type": "listen", "state": "detect", "text": "سلام"})
                self.assertEqual(ws.receive_json()["type"], "stt")


class DeviceBridgeTests(unittest.TestCase):
    def test_device_registry_and_external_game_events(self):
        events = []
        def handle(sid, event):
            events.append((sid, event))
            expression = {"start": "curious", "face": "hide", "touch": "happy", "stop": "neutral"}[event["type"]]
            return {"actions": [{"type": "expression", "value": expression}]}
        with require_codec(self), client_for(handle, transcribe=lambda _: "") as client:
            self.assertEqual(client.get("/api/devices").status_code, 401)
            self.assertEqual(client.get("/api/devices", headers=HEADERS).json(), {"devices": []})
            with client.websocket_connect(PATH, headers=HEADERS) as ws:
                sid = connect_hello(ws)
                self.assertEqual(client.get("/api/devices", headers=HEADERS).json(), {"devices": []})
                ws.send_json({"session_id":sid, "type":"listen", "state":"start", "mode":"auto"})
                self.assertEqual(ws.receive_json()["emotion"], "confused")
                entry = client.get("/api/devices", headers=HEADERS).json()["devices"][0]
                self.assertEqual(entry["session_id"], sid)
                self.assertTrue(entry["ready"])
                self.assertTrue(entry["game_active"])
                self.assertNotIn("device-id", entry)
                endpoint = f"/api/devices/{sid}/event"
                self.assertEqual(client.post(endpoint, json={"type":"stop"}).status_code, 401)
                self.assertEqual(client.post(endpoint, headers=HEADERS, json={"type":"motor", "degrees":200}).status_code, 400)
                self.assertEqual(client.post(endpoint, headers=HEADERS, json={"type":"face", "present":"true"}).status_code, 400)
                self.assertEqual(client.post(endpoint, headers=HEADERS, content=b"x" * 4097).status_code, 413)
                self.assertEqual(client.post("/api/devices/nonexistent/event", headers=HEADERS, json={"type":"face", "present":True}).status_code, 404)
                result = client.post(endpoint, headers=HEADERS, json={"type":"face", "present":True})
                self.assertEqual(result.status_code, 202)
                self.assertEqual(ws.receive_json()["emotion"], "neutral")  # hidden pose unsupported
                self.assertEqual(events[-1], (sid, {"type":"face", "present":True}))
                # Future firmware can send the same constrained event schema.
                ws.send_json({"type":"champion_event", "session_id":sid, "event":{"type":"touch", "color":"red"}})
                messages = [ws.receive_json(), ws.receive_json()]
                self.assertEqual({m["type"] for m in messages}, {"champion_event_result", "llm"})
                self.assertTrue(next(m["accepted"] for m in messages if m["type"] == "champion_event_result"))
                self.assertEqual(events[-1][1], {"type":"touch", "color":"red"})
                ws.send_json({"type":"champion_event", "session_id":sid, "event":{"type":"start", "game":"peekaboo"}})
                self.assertFalse(ws.receive_json()["accepted"])
            self.assertEqual(client.get("/api/devices", headers=HEADERS).json(), {"devices": []})

    def test_busy_rejection_and_stop_pauses_audio(self):
        recognized = []
        events = []
        def handle(sid, event):
            events.append(event)
            if event["type"] == "start":
                return {"actions": [{"type":"say", "clip":"long", "text":"سلام"}]}
            return {"actions": [{"type":"expression", "value":"neutral"}]}
        with require_codec(self) as codec, client_for(handle, transcribe=lambda data: recognized.append(data) or "رنگ", synthesize=lambda _: pcm_wav(VOICE*100)) as client:
            with client.websocket_connect(PATH, headers=HEADERS) as ws:
                sid = connect_hello(ws)
                ws.send_json({"session_id":sid, "type":"listen", "state":"start", "mode":"auto"})
                self.assertEqual(ws.receive_json()["state"], "start")
                self.assertEqual(ws.receive_json()["state"], "sentence_start")
                ws.receive_bytes()
                path = f"/api/devices/{sid}/event"
                self.assertEqual(client.post(path, headers=HEADERS, json={"type":"face", "present":True}).status_code, 409)
                self.assertEqual(client.post(path, headers=HEADERS, json={"type":"stop"}).status_code, 202)
                for expected in ["tts", "llm"]:
                    while True:
                        message = ws.receive()
                        if "text" in message:
                            import json
                            self.assertEqual(json.loads(message["text"])["type"], expected)
                            break
                self.assertFalse(client.get("/api/devices", headers=HEADERS).json()["devices"][0]["game_active"])
                self.assertEqual(events[-1], {"type":"stop"})
                # Device may continue transmitting in its conversation mode,
                # but the paused host must not decode/transcribe it.
                for frame in [VOICE]*6 + [SILENCE]*18:
                    ws.send_bytes(codec.encode(frame))
                ws.send_json({"type":"champion_event", "session_id":sid, "event":{"type":"face", "present":True}})
                self.assertFalse(ws.receive_json()["accepted"])
                self.assertEqual(recognized, [])
                self.assertEqual(client.post(path, headers=HEADERS, json={"type":"start", "game":"colors"}).status_code, 202)
                self.assertEqual(ws.receive_json()["state"], "start")
                self.assertEqual(events[-1], {"type":"start", "game":"colors"})


if __name__ == "__main__":
    unittest.main()
