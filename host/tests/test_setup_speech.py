"""Integrity regression tests for optional downloads (no real network)."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.setup_speech import SetupError, download, verify


class FakeResponse(io.BytesIO):
    def geturl(self):
        return "https://example.test/asset"


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / "file.bin"
        self.data = b"trusted bytes"
        self.size = len(self.data)
        self.checksum = hashlib.sha256(self.data).hexdigest()

    def test_verify_requires_size_and_hash(self):
        self.assertFalse(verify(self.destination, self.size, self.checksum))
        self.destination.write_bytes(self.data)
        self.assertTrue(verify(self.destination, self.size, self.checksum))
        self.destination.write_bytes(b"corrupt bytes")
        self.assertFalse(verify(self.destination, self.size, self.checksum))

    @patch("scripts.setup_speech.urllib.request.urlopen")
    def test_download_writes_verified_file_and_reuses_it(self, request):
        request.return_value = FakeResponse(self.data)
        path = download("https://example.test/asset", self.destination, self.size, self.checksum)
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(download("https://example.test/asset", self.destination, self.size, self.checksum), path)
        request.assert_called_once()
        self.assertEqual(list(self.root.iterdir()), [self.destination])

    @patch("scripts.setup_speech.urllib.request.urlopen")
    def test_bad_checksum_never_publishes_partial(self, request):
        request.return_value = FakeResponse(self.data)
        with self.assertRaises(SetupError):
            download("https://example.test/asset", self.destination, self.size, "0" * 64)
        self.assertEqual(list(self.root.iterdir()), [])

    @patch("scripts.setup_speech.urllib.request.urlopen")
    def test_bad_existing_file_preserved_without_network(self, request):
        self.destination.write_bytes(b"wrong")
        with self.assertRaises(SetupError):
            download("https://example.test/asset", self.destination, self.size, self.checksum)
        self.assertEqual(self.destination.read_bytes(), b"wrong")
        request.assert_not_called()

    @patch("scripts.setup_speech.urllib.request.urlopen")
    def test_bounded_download_rejects_oversize(self, request):
        request.return_value = FakeResponse(self.data + b"!")
        with self.assertRaises(SetupError):
            download("https://example.test/asset", self.destination, self.size, self.checksum)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
