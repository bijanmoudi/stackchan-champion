import tempfile
import unittest
from pathlib import Path
from champion.recording_audit import audit
from champion.speech import PHRASES
import wave
import struct

class RecordingAuditTests(unittest.TestCase):
    def test_missing_invalid_silent_clipped_and_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "red.wav").write_bytes(b"broken")
            for key, amplitude in [("blue", 0), ("yellow", 32767), ("dali", 1500)]:
                with wave.open(str(root / (key + ".wav")), "wb") as w:
                    w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    w.writeframes(struct.pack("<hh", amplitude, -amplitude) * 4000)
            result = audit(root)
            states = {r["id"]: r["status"] for r in result["phrases"]}
            self.assertEqual(set(states), set(PHRASES))
            self.assertEqual(states["red"], "invalid")
            self.assertEqual(states["blue"], "review")
            self.assertEqual(states["yellow"], "review")
            self.assertEqual(states["dali"], "ready_for_listening")
            self.assertEqual(states["bravo"], "missing")
            self.assertEqual(result["ready_for_listening"], 1)
            self.assertEqual(len(list(root.iterdir())), 4)
