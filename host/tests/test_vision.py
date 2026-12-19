from __future__ import annotations

import importlib.util
import unittest
from unittest.mock import Mock, patch

from champion.vision import (FacePresence, FacePresenceDetector, InvalidImage,
                             VisionUnavailable, _Backend, _jpeg_dimensions)


def jpeg_header(width=320, height=240, *, marker=0xC0):
    # Tiny synthetic pre-scan JPEG header for parser tests; the fake decoder
    # handles the rest. No photos or identifying images are used in tests.
    sof = bytes([8]) + height.to_bytes(2, "big") + width.to_bytes(2, "big")
    sof += b"\x01\x01\x11\x00"  # one component ID / sampling / table
    sof = b"\xff" + bytes([marker]) + (len(sof) + 2).to_bytes(2, "big") + sof
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + sof + sos + b"\x00\xff\xd9"


class FakeGray:
    def __init__(self, height, width):
        self.shape = (height, width)


class VisionTests(unittest.TestCase):
    def backend(self, *, faces=(), gray=None):
        cv = Mock(IMREAD_GRAYSCALE=0, IMREAD_IGNORE_ORIENTATION=128, INTER_AREA=3)
        cv.imdecode.return_value = gray if gray is not None else FakeGray(240, 320)
        cv.resize.side_effect = lambda _image, size, **kwargs: FakeGray(size[1], size[0])
        np = Mock(uint8="u8")
        np.frombuffer.side_effect = lambda jpeg, dtype: (len(jpeg), dtype)
        cascade = Mock()
        cascade.detectMultiScale.return_value = faces
        detector = FacePresenceDetector()
        detector._backend = _Backend(cv, np, cascade)
        return detector, cv, cascade

    def test_jpeg_parser_baseline_and_progressive(self):
        self.assertEqual(_jpeg_dimensions(jpeg_header()), (320, 240))
        self.assertEqual(_jpeg_dimensions(jpeg_header(100, 50, marker=0xC2)), (100, 50))
        # A marker-looking payload inside an APP segment is ignored.
        jpeg = jpeg_header()
        modified = jpeg[:2] + b"\xff\xe1\x00\x06\xff\xc0\x00\x01" + jpeg[2:]
        self.assertEqual(_jpeg_dimensions(modified), (320, 240))

    def test_malformed_header_rejected_before_backend(self):
        detector = FacePresenceDetector()
        for malformed in (b"", b"not jpeg", jpeg_header()[:-2],
                          b"\xff\xd8\xff\xe1\xff\xff\xff\xd9",
                          b"\xff\xd8\xff\xda\x00\x02\xff\xd9"):
            with self.subTest(malformed=malformed[:10]):
                with patch.object(detector, "_load_backend") as load:
                    with self.assertRaises(InvalidImage):
                        detector.detect(malformed)
                    load.assert_not_called()

    def test_resource_limits_checked_before_backend(self):
        detector = FacePresenceDetector(max_bytes=100, max_pixels=100_000)
        for image in (jpeg_header(1000, 1000), jpeg_header(0, 240),
                      jpeg_header(4097, 1), jpeg_header() + b"x" * 100):
            with patch.object(detector, "_load_backend") as load:
                with self.assertRaises(InvalidImage):
                    detector.detect(image)
                load.assert_not_called()

    def test_no_faces_is_successful_sample(self):
        detector, _cv, cascade = self.backend()
        self.assertEqual(detector.detect(jpeg_header()), FacePresence(False, 0))
        cascade.detectMultiScale.assert_called_once()

    def test_multiple_faces_only_count_not_boxes_or_identity(self):
        detector, _cv, _cascade = self.backend(faces=((10, 10, 30, 30), (40, 50, 40, 40)))
        self.assertEqual(detector.detect(jpeg_header()), FacePresence(True, 2))
        self.assertIsNone(detector.detect(jpeg_header()).confidence)

    def test_tiny_frame_is_not_absence(self):
        detector, _cv, cascade = self.backend(gray=FakeGray(10, 10))
        with self.assertRaises(InvalidImage):
            detector.detect(jpeg_header(10, 10))
        cascade.detectMultiScale.assert_not_called()

    def test_native_mismatch_and_error_are_not_absence(self):
        detector, cv, cascade = self.backend(gray=FakeGray(10, 10))
        with self.assertRaises(InvalidImage):
            detector.detect(jpeg_header())
        cv.imdecode.return_value = None
        with self.assertRaises(InvalidImage):
            detector.detect(jpeg_header())
        cv.imdecode.return_value = FakeGray(240, 320)
        cascade.detectMultiScale.side_effect = RuntimeError("failed")
        with self.assertRaises(VisionUnavailable):
            detector.detect(jpeg_header())

    def test_detection_downscale_bounds_work(self):
        detector, cv, cascade = self.backend(gray=FakeGray(720, 1280))
        detector.detect(jpeg_header(1280, 720))
        cv.resize.assert_called_once()
        self.assertEqual(cv.resize.call_args.args[1], (640, 360))
        self.assertEqual(cascade.detectMultiScale.call_args.args[0].shape, (360, 640))

    def test_optional_libs_load_only_when_needed(self):
        with patch("champion.vision.importlib.import_module", side_effect=ImportError("cv2")) as load:
            detector = FacePresenceDetector()
            with self.assertRaises(InvalidImage):
                detector.detect(b"not jpeg")
            load.assert_not_called()
            with self.assertRaises(VisionUnavailable):
                detector.detect(jpeg_header())
            load.assert_called_once()

    def test_raw_rejects_bad_dimensions_formats_and_lengths(self):
        detector = FacePresenceDetector(max_raw_bytes=100)
        for frame, w, h, fmt in ((b"\0" * 12, 4, 3, "bayer8-rggb"),
                                  (b"\0" * 11, 4, 3, "gray8"),
                                  (b"\0" * 25, 4, 3, "rgb565be"),
                                  (b"\0" * 104, 13, 8, "gray8"),
                                  (b"", -1, 0, "gray8")):
            with patch.object(detector, "_load_backend") as load:
                with self.assertRaises(InvalidImage):
                    detector.detect_raw(frame, w, h, fmt)
                load.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional numpy not installed")
    def test_raw_rgb565_big_endian_conversion(self):
        import numpy as np
        detector, cv, cascade = self.backend(faces=((0, 0, 24, 24),))
        detector._backend = _Backend(cv, np, cascade)
        # Equal-size blocks: black, red, green, blue, white.
        frame = b"\x00\x00\xf8\x00\x07\xe0\x00\x1f\xff\xff" * (30 * 25 // 5)
        self.assertEqual(detector.detect_raw(frame, 30, 25, "rgb565be"), FacePresence(True, 1))
        inferred = cascade.detectMultiScale.call_args.args[0]
        self.assertEqual(inferred.shape, (25, 30))
        self.assertEqual(inferred[0, :5].tolist(), [0, 77, 149, 29, 255])

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "optional numpy not installed")
    def test_raw_gray8_conversion(self):
        import numpy as np
        detector, cv, cascade = self.backend()
        detector._backend = _Backend(cv, np, cascade)
        frame = bytes([128]) * (40 * 30)
        self.assertEqual(detector.detect_raw(frame, 40, 30, "gray8"), FacePresence(False, 0))
        self.assertTrue((cascade.detectMultiScale.call_args.args[0] == 128).all())

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "optional OpenCV not installed")
    def test_real_opencv_synthetic_blank_frame(self):
        import cv2
        import numpy as np
        source = np.zeros((240, 320), dtype=np.uint8)
        ok, jpg = cv2.imencode(".jpg", source)
        self.assertTrue(ok)
        detector = FacePresenceDetector()
        self.assertEqual(detector.detect(jpg.tobytes()), FacePresence(False, 0))


if __name__ == "__main__":
    unittest.main()
