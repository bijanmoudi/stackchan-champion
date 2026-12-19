"""Local-first, opt-in speech adapters for Champion.

No network calls, implicit model downloads or persistent microphone recordings.
The shipped phrase catalog is not audio: use adult recordings or explicitly
configure a local Piper voice to render it. Whisper CLI is also optional.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
from typing import Final
import wave


PHRASES: Final[dict[str, str]] = {
    "colors_intro": "بیا با هم رنگ‌ها رو یاد بگیریم!",
    "colors_start_red": "رنگ قرمز کدومه؟ نشونم بده!",
    "colors_start_blue": "رنگ آبی کدومه؟ نشونم بده!",
    "colors_start_yellow": "رنگ زرد کدومه؟ نشونم بده!",
    "colors_correct_red": "آفرین! قرمز رو پیدا کردی!",
    "colors_correct_blue": "آفرین! آبی رو پیدا کردی!",
    "colors_correct_yellow": "آفرین! زرد رو پیدا کردی!",
    "colors_correct_red_then_blue": "آفرین! قرمز رو پیدا کردی! حالا آبی کدومه؟",
    "colors_correct_red_then_yellow": "آفرین! قرمز رو پیدا کردی! حالا زرد کدومه؟",
    "colors_correct_blue_then_red": "آفرین! آبی رو پیدا کردی! حالا قرمز کدومه؟",
    "colors_correct_blue_then_yellow": "آفرین! آبی رو پیدا کردی! حالا زرد کدومه؟",
    "colors_correct_yellow_then_red": "آفرین! زرد رو پیدا کردی! حالا قرمز کدومه؟",
    "colors_correct_yellow_then_blue": "آفرین! زرد رو پیدا کردی! حالا آبی کدومه؟",
    "colors_wrong": "اشکالی نداره! بیا دوباره امتحان کنیم.",
    "colors_retry": "می‌خوای یه بار دیگه امتحان کنیم؟",
    "colors_try_red": "بیا قرمز رو پیدا کنیم.",
    "colors_try_blue": "بیا آبی رو پیدا کنیم.",
    "colors_try_yellow": "بیا زرد رو پیدا کنیم.",
    "colors_wrong_red_for_blue": "این قرمزه! بیا با هم آبی رو پیدا کنیم.",
    "colors_wrong_red_for_yellow": "این قرمزه! بیا با هم زرد رو پیدا کنیم.",
    "colors_wrong_blue_for_red": "این آبیه! بیا با هم قرمز رو پیدا کنیم.",
    "colors_wrong_blue_for_yellow": "این آبیه! بیا با هم زرد رو پیدا کنیم.",
    "colors_wrong_yellow_for_red": "این زرده! بیا با هم قرمز رو پیدا کنیم.",
    "colors_wrong_yellow_for_blue": "این زرده! بیا با هم آبی رو پیدا کنیم.",
    "peekaboo_start": "بیا دالی موشه بازی کنیم!",
    "peekaboo_found": "دالی! پیدات کردم!",
    "peekaboo_wait": "کجایی؟",
    "peekaboo_retry": "دوباره بازی کنیم؟",
    "bravo": "آفرین!",
    "red": "قرمز",
    "blue": "آبی",
    "yellow": "زرد",
    "dali": "دالی!",
}

RATE = 16000
_MAX_WAV_BYTES = 16 * 1024 * 1024
_NORMALIZER_VERSION = b"pcm16-mono-16khz-v1\0"


class SpeechError(Exception):
    """Base class for speech-specific errors."""


class SpeechUnavailable(SpeechError):
    """No audio or configured local engine is usable."""


class InvalidAudio(SpeechError):
    """Malformed, unsupported, empty, or oversized PCM WAV input."""


class UnknownPhrase(SpeechError):
    """A recording outside the allowlisted game phrase IDs was requested."""


@dataclass(frozen=True)
class SpeechConfig:
    recordings_dir: Path = Path(".champion/audio/recordings")
    cache_dir: Path = Path(".champion/audio/cache")
    piper_bin: str | None = None
    piper_model: Path | None = None
    whisper_bin: str | None = None
    whisper_model: Path | None = None
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls) -> SpeechConfig:
        base = Path(os.environ.get("CHAMPION_AUDIO_DIR", ".champion/audio")).expanduser()

        def path(key: str) -> Path | None:
            value = os.environ.get(key)
            return Path(value).expanduser() if value else None

        return cls(
            recordings_dir=path("CHAMPION_RECORDINGS_DIR") or base / "recordings",
            cache_dir=path("CHAMPION_CACHE_DIR") or base / "cache",
            piper_bin=os.environ.get("CHAMPION_PIPER_BIN") or None,
            piper_model=path("CHAMPION_PIPER_MODEL"),
            whisper_bin=os.environ.get("CHAMPION_WHISPER_BIN") or None,
            whisper_model=path("CHAMPION_WHISPER_MODEL"),
            timeout_seconds=float(os.environ.get("CHAMPION_SPEECH_TIMEOUT_SECONDS", "30")),
        )


def _read_bytes(source: Path | bytes) -> bytes:
    if isinstance(source, bytes):
        data = source
    else:
        try:
            with Path(source).open("rb") as handle:
                data = handle.read(_MAX_WAV_BYTES + 1)
        except OSError as exc:
            raise InvalidAudio("WAV could not be read") from exc
    if not data or len(data) > _MAX_WAV_BYTES:
        raise InvalidAudio("WAV is empty or too large")
    return data


def _decode_pcm16(data: bytes, max_seconds: float) -> tuple[array, int]:
    """Read a bounded uncompressed PCM16 mono or stereo WAV into mono samples."""
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            channels, width, rate, count, compression, _ = wav.getparams()
            if channels not in (1, 2) or width != 2 or compression != "NONE":
                raise InvalidAudio("Expected uncompressed mono/stereo 16-bit PCM WAV")
            if not (8000 <= rate <= 48000):
                raise InvalidAudio("Sample rate must be between 8 and 48 kHz")
            if not 0 < count <= int(max_seconds * rate):
                raise InvalidAudio("WAV is empty or exceeds the duration limit")
            raw = wav.readframes(count)
            if len(raw) != count * channels * width:
                raise InvalidAudio("WAV is truncated")
    except (wave.Error, EOFError, ValueError, OverflowError, struct.error) as exc:
        raise InvalidAudio("Invalid PCM WAV") from exc
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if channels == 2:
        samples = array("h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)))
    return samples, rate


def _resample(samples: array, source_rate: int) -> array:
    """Resample conversational audio with bounded, dependency-free arithmetic.

    Downsampling averages over the source interval as a simple anti-aliasing
    filter. Upsampling linearly interpolates. A production audio-quality path
    can supply already-normalized WAV (e.g. using high-quality ffmpeg resampling).
    """
    if source_rate == RATE:
        return samples
    out = array("h")
    out_count = max(1, round(len(samples) * RATE / source_rate))
    if source_rate > RATE:
        # Weighted area average over [i*source_rate/RATE, (i+1)*source_rate/RATE].
        # Integers in units of 1/RATE avoid floating point and overshoot.
        for i in range(out_count):
            left = i * source_rate
            right = min((i + 1) * source_rate, len(samples) * RATE)
            total = 0
            weight = 0
            for j in range(left // RATE, min(len(samples), (right + RATE - 1) // RATE)):
                overlap = max(0, min((j + 1) * RATE, right) - max(j * RATE, left))
                total += samples[j] * overlap
                weight += overlap
            out.append(round(total / weight) if weight else samples[-1])
    else:
        for i in range(out_count):
            pos = i * source_rate
            j, frac = divmod(pos, RATE)
            j = min(j, len(samples) - 1)
            next_j = min(j + 1, len(samples) - 1)
            out.append(round((samples[j] * (RATE - frac) + samples[next_j] * frac) / RATE))
    return out


def normalize_wav(source: Path | bytes, *, max_seconds: float = 20) -> bytes:
    """Return canonical little-endian 16 kHz/mono/PCM16 WAV bytes."""
    if max_seconds <= 0:
        raise ValueError("max_seconds must be positive")
    samples, source_rate = _decode_pcm16(_read_bytes(source), max_seconds)
    out = _resample(samples, source_rate)
    if sys.byteorder != "little":
        out = array("h", out)
        out.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(out.tobytes())
    return buf.getvalue()


def phrase_text(phrase_id: str) -> str:
    if phrase_id not in PHRASES:
        raise UnknownPhrase("Unknown game phrase")
    return PHRASES[phrase_id]


def _digest(*parts: bytes) -> str:
    h = hashlib.sha256(_NORMALIZER_VERSION)
    for part in parts:
        h.update(len(part).to_bytes(8, "big"))
        h.update(part)
    return h.hexdigest()[:32]


def _model_key(path: Path) -> bytes:
    """Cache key changes with model/config metadata, without hashing GB models."""
    pieces = []
    for item in (path, Path(str(path) + ".json")):
        if item.is_file():
            stat = item.stat()
            pieces.append(f"{item.resolve()}:{stat.st_size}:{stat.st_mtime_ns}")
    return "\n".join(pieces).encode("utf-8")


class SpeechService:
    """Resolve whole-phrase WAVs and optionally transcribe local PCM WAV audio."""

    def __init__(self, config: SpeechConfig | None = None):
        self.config = config or SpeechConfig.from_env()
        if not 0 < self.config.timeout_seconds <= 180:
            raise ValueError("Speech timeout must be greater than 0 and at most 180 seconds")
        self._synthesis_lock = threading.Lock()
        self._transcription_lock = threading.Lock()

    def status(self) -> dict[str, bool | int]:
        """Configuration indicators, not a model-quality or engine health test."""
        return {
            "recordings": sum((self.config.recordings_dir / f"{item}.wav").is_file() for item in PHRASES),
            "piper_configured": bool(self.config.piper_model and self.config.piper_model.is_file()),
            "whisper_configured": bool(self.config.whisper_model and self.config.whisper_model.is_file()),
        }

    def _cache_path(self, phrase_id: str, key: str) -> Path:
        return self.config.cache_dir / f"{phrase_id}-{key}.wav"

    @staticmethod
    def _valid_cache(path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            data = _read_bytes(path)
            with wave.open(io.BytesIO(data), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
                    return False
            _decode_pcm16(data, 12)
            return True
        except (InvalidAudio, wave.Error, EOFError, struct.error):
            return False

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
            work = Path(tmp.name)
            try:
                tmp.write(data)
                tmp.flush()
            except BaseException:
                work.unlink(missing_ok=True)
                raise
        try:
            os.replace(work, path)
        finally:
            work.unlink(missing_ok=True)

    def _run(self, argv: list[str], *, stdin: bytes | None = None) -> None:
        try:
            subprocess.run(
                argv,
                input=stdin,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=self.config.timeout_seconds,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            # Never include arbitrary speech, credentials or command output in errors.
            raise SpeechUnavailable("Local speech engine failed or timed out") from exc

    def synthesize(self, phrase_id: str) -> Path:
        """Serve an adult override or generate/cache a Piper phrase, or fail explicitly.

        The known spoken phrase is the cache's only content. A corrupted override
        is rejected (not silently replaced), so a caregiver can fix the recording.
        """
        text = phrase_text(phrase_id)
        source = self.config.recordings_dir / f"{phrase_id}.wav"
        with self._synthesis_lock:
            if source.is_file():
                raw = _read_bytes(source)
                key = _digest(b"recording", raw)
                result = self._cache_path(phrase_id, key)
                if not self._valid_cache(result):
                    self._atomic_write(result, normalize_wav(raw, max_seconds=12))
                return result
            model = self.config.piper_model
            if model is None or not model.is_file():
                raise SpeechUnavailable("No recording or local Piper model configured")
            piper = self.config.piper_bin or "piper"
            key = _digest(b"piper", piper.encode(), text.encode("utf-8"), _model_key(model))
            result = self._cache_path(phrase_id, key)
            if self._valid_cache(result):
                return result
            with tempfile.TemporaryDirectory(prefix="champion-piper-") as temp:
                output = Path(temp) / "phrase.wav"
                # Current and legacy Piper accept -m/-f and UTF-8 input from stdin.
                self._run([piper, "-m", str(model.resolve()), "-f", str(output)], stdin=(text + "\n").encode("utf-8"))
                if not output.is_file():
                    raise SpeechUnavailable("Piper did not produce audio")
                self._atomic_write(result, normalize_wav(output, max_seconds=12))
            return result

    def transcribe(self, source: Path | bytes) -> str:
        """Recognize a bounded utterance with a configured multilingual Whisper CLI.

        Temporary normalized audio and transcript are deleted, even on failure.
        The result is a hypothesis, not a calibrated confidence or confirmation.
        """
        model = self.config.whisper_model
        if model is None or not model.is_file():
            raise SpeechUnavailable("No local Whisper model configured")
        binary = self.config.whisper_bin or "whisper-cli"
        # Force fa: a constrained language and short, bounded utterance; the
        # game must still treat empty or unrecognized responses as uncertain.
        data = normalize_wav(source, max_seconds=20)
        with self._transcription_lock, tempfile.TemporaryDirectory(prefix="champion-whisper-") as temp:
            audio = Path(temp) / "input.wav"
            audio.write_bytes(data)
            prefix = Path(temp) / "transcript"
            self._run([
                binary, "--model", str(model.resolve()), "--language", "fa", "--output-txt",
                "--output-file", str(prefix), str(audio),
            ])
            output = prefix.with_suffix(".txt")
            if not output.is_file():
                raise SpeechUnavailable("Whisper did not produce a transcript")
            try:
                return output.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError) as exc:
                raise SpeechUnavailable("Whisper transcript could not be read") from exc
