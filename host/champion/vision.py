"""Optional, local face-presence inference. No image storage or identification.

This adapter recognizes frontal faces with OpenCV's bundled Haar cascade, not
individual people. It has no calibrated confidence score and is not guaranteed
for occluded faces, profiles, or young children. Game logic should require
consistent presence/absence across samples; a failed sample is not absence.

JPEG limits are checked before native decoding. The raw-frame adapter matches
StackChan's authenticated one-shot capture endpoint (gray8/rgb565be), rather
than implying the robot can currently stream video safely.
"""
from __future__ import annotations

from dataclasses import dataclass
import importlib
from pathlib import Path
import threading
from typing import Any


class VisionUnavailable(RuntimeError):
    """The optional face detection backend could not run."""


class InvalidImage(ValueError):
    """The supplied image is unsupported, malformed, or too large."""


@dataclass(frozen=True, slots=True)
class FacePresence:
    present: bool
    face_count: int
    # Haar's raw level weights are not calibrated probabilities. Do not invent
    # confidence: callers must treat this as unknown, even when present is true.
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class _Backend:
    cv: Any
    np: Any
    cascade: Any


# Start-of-Frame markers carrying width and height in JPEG's marker header.
_SOF = frozenset((0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9,
                  0xCA, 0xCB, 0xCD, 0xCE, 0xCF))


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    # Read pre-scan segment lengths only: marker-like bytes inside EXIF or
    # encoded scan data are not interpreted as dimensions. Requires an actual
    # frame header and EOI, while leaving full JPEG validation to the decoder.
    if len(data) < 4 or data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        raise InvalidImage("expected a complete JPEG image")
    i = 2
    dimensions = None
    while i < len(data) - 2:
        if data[i] != 0xFF:
            raise InvalidImage("malformed JPEG segment")
        while i < len(data) and data[i] == 0xFF:
            i += 1
        if i >= len(data):
            break
        marker = data[i]
        i += 1
        if marker == 0xD9:
            break
        if marker == 0x00 or marker == 0xD8 or 0xD0 <= marker <= 0xD7:
            raise InvalidImage("unexpected JPEG marker before scan")
        if marker == 0x01:  # standalone TEM marker
            continue
        if i + 2 > len(data):
            raise InvalidImage("truncated JPEG segment")
        length = int.from_bytes(data[i:i + 2], "big")
        if length < 2 or i + length > len(data) - 2:
            raise InvalidImage("invalid JPEG segment length")
        if marker in _SOF:
            if length < 8:
                raise InvalidImage("truncated JPEG frame header")
            precision = data[i + 2]
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            components = data[i + 7]
            if precision != 8 or components not in (1, 3):
                raise InvalidImage("expected 8-bit grayscale or color JPEG")
            if length != 8 + 3 * components or dimensions is not None:
                raise InvalidImage("unsupported JPEG frame header")
            dimensions = (width, height)
        if marker == 0xDA:  # start of scan, entropy-coded data follows
            if dimensions is None:
                raise InvalidImage("JPEG scan has no frame dimensions")
            return dimensions
        i += length
    raise InvalidImage("JPEG has no scan")


class FacePresenceDetector:
    """Bounded synchronous inference, safe to call via a worker thread.

    Defaults accept JPEG <= 512 KiB, raw <= 4 MiB, and <= 2,073,600
    decoded pixels. A CPU inference lock serializes OpenCV cascade calls.
    Requests should additionally be rate-limited by the server/caller.
    """

    def __init__(self, *, max_bytes: int = 512 * 1024,
                 max_pixels: int = 1920 * 1080,
                 max_raw_bytes: int = 4 * 1024 * 1024,
                 detection_size: int = 640) -> None:
        if any(type(n) is not int or n <= 0 for n in
               (max_bytes, max_pixels, max_raw_bytes, detection_size)):
            raise ValueError("vision resource limits must be positive integers")
        self.max_bytes = max_bytes
        self.max_pixels = max_pixels
        self.max_raw_bytes = max_raw_bytes
        self.detection_size = detection_size
        self._lock = threading.Lock()
        self._backend: _Backend | None = None

    def _check_dimensions(self, width: int, height: int) -> None:
        if (type(width) is not int or type(height) is not int or
                width <= 0 or height <= 0 or width > 4096 or height > 4096 or
                width * height > self.max_pixels):
            raise InvalidImage("image dimensions exceed allowed limits")

    def _load_backend(self) -> _Backend:
        # Called under the inference lock; the dependency and cascade are not
        # loaded until the first valid image, preserving a small core install.
        if self._backend is not None:
            return self._backend
        try:
            np = importlib.import_module("numpy")
            cv = importlib.import_module("cv2")
            path = Path(cv.data.haarcascades) / "haarcascade_frontalface_default.xml"
            classifier = cv.CascadeClassifier(str(path))
            if classifier.empty():
                raise VisionUnavailable("OpenCV frontal-face cascade not available")
        except VisionUnavailable:
            raise
        except Exception as exc:
            raise VisionUnavailable(
                "local vision unavailable; install opencv-python-headless"
            ) from exc
        self._backend = _Backend(cv, np, classifier)
        return self._backend

    def _detect_gray(self, backend: _Backend, gray: Any,
                     width: int, height: int) -> FacePresence:
        if gray is None or getattr(gray, "shape", None) != (height, width):
            raise InvalidImage("decoded image dimensions do not match header")
        # Extremely small (or panoramic) images cannot distinguish absence
        # from lack of useful detail; reject rather than report no face.
        scaled_min = min(width, height) * min(1.0, self.detection_size / max(width, height))
        if scaled_min < 24:
            raise InvalidImage("image too small for face presence detection")
        try:
            if max(width, height) > self.detection_size:
                ratio = self.detection_size / max(width, height)
                gray = backend.cv.resize(
                    gray, (max(1, round(width * ratio)), max(1, round(height * ratio))),
                    interpolation=backend.cv.INTER_AREA,
                )
            faces = backend.cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24),
            )
            count = len(faces)
        except Exception as exc:
            raise VisionUnavailable("face presence detection failed") from exc
        return FacePresence(bool(count), count)

    def detect(self, jpeg: bytes) -> FacePresence:
        """Infer presence from a single JPEG; never retain its bytes."""
        if not isinstance(jpeg, bytes) or len(jpeg) > self.max_bytes:
            raise InvalidImage("JPEG exceeds byte limit or is not bytes")
        width, height = _jpeg_dimensions(jpeg)
        self._check_dimensions(width, height)
        with self._lock:
            backend = self._load_backend()
            try:
                gray = backend.cv.imdecode(
                    backend.np.frombuffer(jpeg, dtype=backend.np.uint8),
                    backend.cv.IMREAD_GRAYSCALE | backend.cv.IMREAD_IGNORE_ORIENTATION,
                )
            except Exception as exc:
                raise InvalidImage("JPEG could not be decoded") from exc
            return self._detect_gray(backend, gray, width, height)

    def detect_raw(self, frame: bytes, width: int, height: int,
                   format: str) -> FacePresence:
        """Handle a raw authenticated StackChan capture region, row-major.

        Only gray8 and big-endian RGB565 are allowed. Bayer/test-pattern modes
        and unexpected header/byte lengths are rejected. The caller must not
        poll the one-shot device endpoint as though it were a video stream.
        """
        self._check_dimensions(width, height)
        if format not in ("gray8", "rgb565be"):
            raise InvalidImage("unsupported raw image format")
        bpp = 1 if format == "gray8" else 2
        if (not isinstance(frame, bytes) or len(frame) > self.max_raw_bytes or
                len(frame) != width * height * bpp):
            raise InvalidImage("raw image length does not match header or exceeds limit")
        with self._lock:
            backend = self._load_backend()
            try:
                np = backend.np
                if format == "gray8":
                    gray = np.frombuffer(frame, dtype=np.uint8).reshape((height, width))
                else:
                    rgb = np.frombuffer(frame, dtype=">u2").reshape((height, width))
                    r = (rgb >> 11) & 31
                    g = (rgb >> 5) & 63
                    b = rgb & 31
                    r = (r << 3) | (r >> 2)
                    g = (g << 2) | (g >> 4)
                    b = (b << 3) | (b >> 2)
                    gray = ((77 * r + 150 * g + 29 * b + 128) >> 8).astype(np.uint8)
            except Exception as exc:
                raise InvalidImage("raw image could not be decoded") from exc
            return self._detect_gray(backend, gray, width, height)
