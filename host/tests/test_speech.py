"""Deterministic speech contract tests; no real microphones, models or network."""

from __future__ import annotations

from dataclasses import replace
import io
from itertools import permutations
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

from champion.speech import (
    InvalidAudio,
    PHRASES,
    SpeechConfig,
    SpeechService,
    SpeechUnavailable,
    UnknownPhrase,
    normalize_wav,
    phrase_text,
)


def pcm_wav(rate: int = 16000, frames: int = 160, channels: int = 1, sample: int = 1234,
            width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        payload = struct.pack("<h", sample) if width == 2 else b"\x7f" * width
        wav.writeframes(payload * frames * channels)
    return buf.getvalue()


def read_wav(blob: bytes) -> tuple[tuple, bytes]:
    with wave.open(io.BytesIO(blob), "rb") as wav:
        return wav.getparams(), wav.readframes(wav.getnframes())


class AudioTests(unittest.TestCase):
    def test_normalize_already_canonical_is_exact(self):
        data = pcm_wav()
        self.assertEqual(normalize_wav(data), data)

    def test_stereo_24khz_downsampling_is_mono_16khz(self):
        data = pcm_wav(24000, 240, 2, sample=995)
        params, content = read_wav(normalize_wav(data))
        self.assertEqual(params[:4], (1, 2, 16000, 160))
        self.assertEqual(content, struct.pack("<h", 995) * 160)

    def test_upsampling(self):
        params, content = read_wav(normalize_wav(pcm_wav(8000, 80, 1, -127)))
        self.assertEqual(params[:4], (1, 2, 16000, 160))
        self.assertEqual(content, struct.pack("<h", -127) * 160)

    def test_downsampling_44100(self):
        params, content = read_wav(normalize_wav(pcm_wav(44100, 441, 2, -2000)))
        self.assertEqual(params[:4], (1, 2, 16000, 160))
        self.assertEqual(content, struct.pack("<h", -2000) * 160)

    def test_stereo_mixes_signed_samples(self):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(struct.pack("<hh", -32768, 32767) * 10)
        _, content = read_wav(normalize_wav(buf.getvalue()))
        self.assertEqual(content, struct.pack("<h", -1) * 10)

    def test_rejects_malformed_and_truncated_wav(self):
        for data in (b"", b"not an audio file", pcm_wav()[:-20], b"RIFF\x00\x00\x00\x00WAVE"):
            with self.subTest(data=data[:16]), self.assertRaises(InvalidAudio):
                normalize_wav(data)

    def test_rejects_wrong_width_rate_and_channels(self):
        for data in (pcm_wav(width=1), pcm_wav(rate=1000), pcm_wav(channels=3)):
            with self.subTest(data=data[:16]), self.assertRaises(InvalidAudio):
                normalize_wav(data)

    def test_rejects_empty_and_over_duration(self):
        for data in (pcm_wav(frames=0), pcm_wav(frames=801)):
            with self.subTest(data=data[:16]), self.assertRaises(InvalidAudio):
                normalize_wav(data, max_seconds=0.05)


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.recordings = self.root / "recordings"
        self.recordings.mkdir()
        self.config = SpeechConfig(self.recordings, self.root / "cache")
        self.service = SpeechService(self.config)

    def test_complete_color_phrase_catalog(self):
        colors = ("red", "blue", "yellow")
        for color in colors:
            self.assertIn(f"colors_start_{color}", PHRASES)
            self.assertIn(f"colors_retry", PHRASES)
        for chosen, target in permutations(colors, 2):
            self.assertIn(f"colors_correct_{chosen}_then_{target}", PHRASES)
            self.assertIn(f"colors_wrong_{chosen}_for_{target}", PHRASES)
        for name in ("peekaboo_start", "peekaboo_found", "peekaboo_wait", "peekaboo_retry", "bravo", "red", "dali"):
            self.assertRegex(phrase_text(name), r"[\u0600-\u06FF]")

    def test_no_path_traversal_or_unrecognized_phrase(self):
        for phrase in ("../secret", "/etc/passwd", "nonexistent"):
            with self.subTest(phrase=phrase), self.assertRaises(UnknownPhrase):
                self.service.synthesize(phrase)

    def test_no_engine_without_configuration(self):
        with self.assertRaises(SpeechUnavailable):
            self.service.synthesize("red")
        with self.assertRaises(SpeechUnavailable):
            self.service.transcribe(pcm_wav())
        self.assertFalse(self.config.cache_dir.exists())
        self.assertEqual(self.service.status(), {"recordings": 0, "piper_configured": False, "whisper_configured": False})

    @patch("champion.speech.subprocess.run")
    def test_recording_override_is_normalized_cached_and_invalidated(self, run):
        recording = self.recordings / "peekaboo_found.wav"
        recording.write_bytes(pcm_wav(24000, 240, 2))
        first = self.service.synthesize("peekaboo_found")
        self.assertEqual(self.service.synthesize("peekaboo_found"), first)
        self.assertEqual(read_wav(first.read_bytes())[0][:4], (1, 2, 16000, 160))
        recording.write_bytes(pcm_wav(sample=5000))
        second = self.service.synthesize("peekaboo_found")
        self.assertNotEqual(first, second)
        self.assertEqual(read_wav(second.read_bytes())[1], struct.pack("<h", 5000) * 160)
        run.assert_not_called()

    def test_corrupt_cache_is_rebuilt_and_bad_recording_rejected(self):
        source = self.recordings / "red.wav"
        source.write_bytes(pcm_wav())
        old = self.service.synthesize("red")
        old.write_bytes(b"corrupt")
        self.assertEqual(self.service.synthesize("red").read_bytes(), pcm_wav())
        source.write_bytes(b"bad recording")
        with self.assertRaises(InvalidAudio):
            self.service.synthesize("red")

    @patch("champion.speech.subprocess.run")
    def test_local_piper_synthesis_uses_persian_utf8_and_caches(self, run):
        model = self.root / "mana.onnx"
        model.write_bytes(b"fake model")
        config = replace(self.config, piper_bin="fake-piper", piper_model=model)
        service = SpeechService(config)

        def render(args, **kwargs):
            self.assertEqual(args[:3], ["fake-piper", "-m", str(model.resolve())])
            self.assertEqual(kwargs["input"].decode().strip(), PHRASES["red"])
            self.assertTrue(kwargs["check"])
            self.assertEqual(kwargs["timeout"], 30.0)
            Path(args[args.index("-f") + 1]).write_bytes(pcm_wav(22050, 220))

        run.side_effect = render
        first = service.synthesize("red")
        self.assertEqual(first, service.synthesize("red"))
        run.assert_called_once()
        self.assertEqual(read_wav(first.read_bytes())[0][:3], (1, 2, 16000))
        self.assertFalse(Path(run.call_args.args[0][-1]).exists())
        (self.recordings / "red.wav").write_bytes(pcm_wav(sample=99))
        self.assertNotEqual(first, service.synthesize("red"))
        run.assert_called_once()

    @patch("champion.speech.subprocess.run")
    def test_piper_timeout_does_not_cache_failure(self, run):
        model = self.root / "mana.onnx"
        model.touch()
        service = SpeechService(replace(self.config, piper_model=model))
        run.side_effect = subprocess.TimeoutExpired("piper", 30.0)
        with self.assertRaises(SpeechUnavailable):
            service.synthesize("red")
        self.assertFalse(self.config.cache_dir.exists())
        self.assertFalse(Path(run.call_args.args[0][-1]).exists())

    @patch("champion.speech.subprocess.run")
    def test_whisper_is_persian_local_and_cleans_temporary_files(self, run):
        model = self.root / "ggml-small.bin"
        model.write_bytes(b"fake model")
        service = SpeechService(replace(self.config, whisper_bin="fake-whisper", whisper_model=model))
        observed = []

        def recognize(args, **kwargs):
            self.assertEqual(args[:5], ["fake-whisper", "--model", str(model.resolve()), "--language", "fa"])
            audio = Path(args[-1])
            self.assertEqual(read_wav(audio.read_bytes())[0][:4], (1, 2, 16000, 160))
            out = Path(args[args.index("--output-file") + 1]).with_suffix(".txt")
            out.write_text(" قرمز\n", encoding="utf-8")
            observed.append(audio.parent)

        run.side_effect = recognize
        self.assertEqual(service.transcribe(pcm_wav(24000, 240, 2)), "قرمز")
        self.assertEqual(service.status()["whisper_configured"], True)
        self.assertFalse(observed[0].exists())

    @patch("champion.speech.subprocess.run")
    def test_whisper_failure_cleans_temporary_files(self, run):
        model = self.root / "whisper.bin"
        model.touch()
        service = SpeechService(replace(self.config, whisper_model=model))
        run.side_effect = subprocess.CalledProcessError(1, "whisper-cli")
        with self.assertRaises(SpeechUnavailable):
            service.transcribe(pcm_wav())
        self.assertFalse(Path(run.call_args.args[0][-1]).parent.exists())

    @patch("champion.speech.subprocess.run")
    def test_empty_whisper_transcript_is_not_a_recognized_color(self, run):
        model = self.root / "whisper.bin"
        model.touch()
        service = SpeechService(replace(self.config, whisper_model=model))

        def empty(args, **_):
            Path(args[args.index("--output-file") + 1]).with_suffix(".txt").touch()

        run.side_effect = empty
        self.assertEqual(service.transcribe(pcm_wav()), "")

    def test_config_from_env(self):
        with patch.dict(os.environ, {
            "CHAMPION_AUDIO_DIR": str(self.root / "audio"),
            "CHAMPION_RECORDINGS_DIR": str(self.recordings),
            "CHAMPION_PIPER_BIN": "piper-custom",
            "CHAMPION_PIPER_MODEL": str(self.root / "model"),
            "CHAMPION_SPEECH_TIMEOUT_SECONDS": "12",
        }, clear=True):
            config = SpeechConfig.from_env()
        self.assertEqual(config.recordings_dir, self.recordings)
        self.assertEqual(config.cache_dir, self.root / "audio" / "cache")
        self.assertEqual(config.piper_bin, "piper-custom")
        self.assertEqual(config.timeout_seconds, 12.0)


if __name__ == "__main__":
    unittest.main()
