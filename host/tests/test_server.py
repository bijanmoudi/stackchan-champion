from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from fastapi.testclient import TestClient
from champion.server import create_app
from champion.speech import SpeechUnavailable, UnknownPhrase

class MockSpeech:
    def __init__(self,path):
        self.path=path
    def synthesize(self,clip):
        if clip=="red":
            return self.path
        if clip=="bad":
            raise UnknownPhrase("bad")
        raise SpeechUnavailable("not configured")
    def transcribe(self,raw):
        return "قرمز"

class MockVision:
    def detect(self,raw):
        return SimpleNamespace(present=True,face_count=1)
    def detect_raw(self,raw,w,h,fmt):
        return self.detect(raw)

class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        path=Path(self.tmp.name)/"red.wav"
        path.write_bytes(b"fixture")
        self.client=TestClient(create_app(token="test-secret",speech_service=MockSpeech(path),detector=MockVision()))
        self.h={"Authorization":"Bearer test-secret"}
    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_health_and_auth(self):
        self.assertEqual(self.client.get("/health").status_code,200)
        self.assertEqual(self.client.get("/api/session/local").status_code,401)
        self.assertEqual(self.client.get("/api/session/local",headers=self.h).status_code,200)
        self.assertEqual(self.client.get("/").status_code,200)
        self.assertIn("Champion",self.client.get("/").text)

    def test_api_round_trip(self):
        path="/api/session/local"
        result=self.client.post(path+"/event",headers=self.h,json={"type":"start","game":"colors"})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["state"]["target"],"red")
        result=self.client.post(path+"/audio",headers=self.h,content=b"fixture")
        self.assertEqual(result.json()["state"]["score"],1)
        self.assertEqual(result.json()["transcript"],"قرمز")
        self.assertEqual(self.client.get("/api/audio/red.wav",headers=self.h).content,b"fixture")
        self.assertEqual(self.client.get("/api/audio/bad.wav",headers=self.h).status_code,404)
        self.assertEqual(self.client.get("/api/audio/missing.wav",headers=self.h).status_code,503)

    def test_demo_vision_and_security(self):
        p="/api/session/local"
        self.client.post(p+"/event",headers=self.h,json={"type":"start","game":"peekaboo"})
        for _ in range(2):
            r=self.client.post(p+"/image",headers=self.h,files={"file":("fake.jpg",b"fixture","image/jpeg")})
            self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["state"]["phase"],"waiting_hide")
        self.assertEqual(self.client.post(p+"/event",headers={**self.h,"Origin":"http://untrusted.test"},json={"type":"stop"}).status_code,403)
        self.assertEqual(self.client.post(p+"/event",headers=self.h,content=b"x"*5000).status_code,413)
        self.assertEqual(self.client.post(p+"/event",headers=self.h,json={"type":"unknown"}).status_code,400)

if __name__=="__main__":
    unittest.main()
