"""Offline audit of the adult-recorded phrase bank; never synthesizes audio."""
import json
import math
from pathlib import Path
from .speech import PHRASES, SpeechConfig, InvalidAudio, _read_bytes, _decode_pcm16

def audit(directory: Path) -> dict:
    rows = []
    for key, text in PHRASES.items():
        path = directory / (key + ".wav")
        state = "missing"
        if path.is_file():
            try:
                samples, rate = _decode_pcm16(_read_bytes(path), 12)
                rms = math.sqrt(sum(x*x for x in samples) / len(samples))
                clipped = sum(abs(x) >= 32760 for x in samples) / len(samples)
                state = "review" if rms < 100 or clipped > 0.001 or len(samples)/rate < 0.2 else "ready_for_listening"
            except InvalidAudio:
                state = "invalid"
        rows.append({"id": key, "text": text, "status": state})
    return {"phrases": rows, "ready_for_listening": sum(r["status"] == "ready_for_listening" for r in rows)}

def main():
    print(json.dumps(audit(SpeechConfig.from_env().recordings_dir), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
