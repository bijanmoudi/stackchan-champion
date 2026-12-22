#!/usr/bin/env python3
"""Optional local Persian speech setup; run explicitly with network access.

Downloads ONLY the pinned Mana ONNX model and JSON (not the training checkpoint)
from Hugging Face, verifies both SHA-256 digests, installs Piper into an isolated
virtual environment, and pre-renders known game phrases. No audio, images or
API keys are uploaded. Mana model card: MIT; Piper: GPL-3.0-or-later.

Optionally provide an installed whisper.cpp CLI to download the pinned MIT
multilingual Base model. Recognition quality, especially child speech, must be
validated separately; the model is only a starting point for benchmarking.
Initial synthesized-Persian loopback tests with Base produced substantial errors.
Do not treat this diagnostic model as production-quality ASR.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

HOST_DIR = Path(__file__).resolve().parents[1]
MANA_REVISION = "ad9dd8518bedf517bd7cbc9f63b8e5c844bf5bc0"
MANA_URL = "https://huggingface.co/MahtaFetrat/Mana-Persian-Piper/resolve/" + MANA_REVISION + "/"
PIPER_VERSION = "1.8.0"
MANA_FILES = {
    "fa_IR-mana-medium.onnx": (63531379, "e390c0e74ba71fd97c49ba662ee0c6e1724b462ba2d4561698af4f564840f126"),
    "fa_IR-mana-medium.onnx.json": (7088, "d102276a05436613a05e1fbad8f125abcf8f56759aaf4fd36adf216653949997"),
}
WHISPER_REVISION = "0b364b566045a405be7225ee1e415a073e04da77"
WHISPER_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/" + WHISPER_REVISION + "/ggml-base.bin"
WHISPER_SIZE = 147951465
WHISPER_SHA256 = "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"


class SetupError(Exception):
    pass


def verify(path: Path, size: int, checksum: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == checksum


def download(url: str, destination: Path, size: int, checksum: str) -> Path:
    """Use exactly a pinned HTTPS asset; never publish partial/unverified data."""
    if destination.exists():
        if verify(destination, size, checksum):
            print(f"Verified existing {destination.name}", flush=True)
            return destination
        raise SetupError(f"Existing {destination} failed integrity checks; move or remove it and retry.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=destination.name + ".", suffix=".part", dir=destination.parent)
    partial = Path(temp_name)
    digest = hashlib.sha256()
    total = 0
    try:
        print(f"Downloading {destination.name} ({size / 1e6:.1f} MB)", flush=True)
        with os.fdopen(fd, "wb") as handle:
            request = urllib.request.Request(url, headers={"User-Agent": "Champion-local-speech-setup/1"})
            with urllib.request.urlopen(request, timeout=60) as response:
                if not response.geturl().startswith("https://"):
                    raise SetupError("Refusing non-HTTPS download redirect")
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    total += len(chunk)
                    if total > size:
                        raise SetupError("Downloaded data exceeds expected size")
                    digest.update(chunk)
                    handle.write(chunk)
        if total != size or digest.hexdigest() != checksum:
            raise SetupError(f"Integrity verification failed for {destination.name}; data was discarded.")
        os.replace(partial, destination)
    finally:
        partial.unlink(missing_ok=True)
    return destination


def install_piper(venv: Path) -> Path:
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
    python = bin_dir / ("python.exe" if os.name == "nt" else "python")
    piper = bin_dir / ("piper.exe" if os.name == "nt" else "piper")
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", f"piper-tts=={PIPER_VERSION}"], check=True)
    if not piper.is_file():
        raise SetupError("Piper CLI was not installed in the requested virtual environment")
    return piper


def options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audio-dir", type=Path, default=Path(os.environ.get("CHAMPION_AUDIO_DIR", str(HOST_DIR / ".champion/audio"))), help="Private model, recording and cache directory")
    parser.add_argument("--venv", type=Path, help="Piper virtual environment (default: audio-dir/venv)")
    parser.add_argument("--piper-bin", help="Use an already-installed Piper CLI instead of creating a venv")
    parser.add_argument("--whisper-bin", help="Path to installed whisper-cli; also download multilingual Base model")
    parser.add_argument("--no-precache", action="store_true", help="Do not synthesize every game phrase during setup")
    return parser.parse_args()


def main() -> int:
    args = options()
    audio_dir = args.audio_dir.expanduser().resolve()
    models = audio_dir / "models"
    try:
        for name, (size, checksum) in MANA_FILES.items():
            download(MANA_URL + name, models / name, size, checksum)
        if args.piper_bin:
            found = shutil.which(os.path.expanduser(args.piper_bin))
            if not found:
                raise SetupError("Specified Piper executable was not found")
            piper = Path(found).resolve()
        else:
            piper = install_piper((args.venv or audio_dir / "venv").expanduser().resolve())
        mana = models / "fa_IR-mana-medium.onnx"
        sys.path.insert(0, str(HOST_DIR))
        from champion.speech import PHRASES, SpeechConfig, SpeechService

        recordings = audio_dir / "recordings"
        cache = audio_dir / "cache"
        recordings.mkdir(parents=True, exist_ok=True)
        config = SpeechConfig(recordings, cache, str(piper), mana)
        if not args.no_precache:
            service = SpeechService(config)
            for name in PHRASES:
                service.synthesize(name)
            print(f"Prepared {len(PHRASES)} phrase WAVs. Listen to red and dali before hardware use.")
        env = {
            "CHAMPION_AUDIO_DIR": str(audio_dir),
            "CHAMPION_PIPER_BIN": str(piper),
            "CHAMPION_PIPER_MODEL": str(mana),
        }
        if args.whisper_bin:
            executable = shutil.which(os.path.expanduser(args.whisper_bin))
            if not executable:
                raise SetupError("Specified whisper-cli executable was not found")
            whisper = download(WHISPER_URL, models / "ggml-base.bin", WHISPER_SIZE, WHISPER_SHA256)
            env.update(CHAMPION_WHISPER_BIN=str(Path(executable).resolve()), CHAMPION_WHISPER_MODEL=str(whisper))
        print("\nSet these variables in the terminal before starting Champion:")
        for key, value in env.items():
            if os.name == "nt":
                print(f"$env:{key} = '" + value.replace("'", "''") + "'")
            else:
                print(f"export {key}={shlex.quote(value)}")
        print("\nNo speech models are bundled in the project. Local setup only; API keys are not required.")
        return 0
    except (OSError, urllib.error.URLError, SetupError, subprocess.SubprocessError) as exc:
        print(f"Speech setup failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # SpeechService errors include actionable configuration/format diagnostics.
        print(f"Speech setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
