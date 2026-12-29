import base64
import os
import tempfile
import threading
import unittest
from pathlib import Path

from airivers.secure_storage import DPAPISecureStorage


class StubbedStorage(DPAPISecureStorage):
    """The real file handling with the Windows-only encryption calls replaced."""

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()

    def _protect(self, value):
        return base64.b64encode(value).decode("ascii")

    def _unprotect(self, value):
        return base64.b64decode(value)


class SecureStorageTests(unittest.TestCase):
    def test_two_processes_see_and_keep_each_others_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "store.json"
            first, second = StubbedStorage(path), StubbedStorage(path)
            self.assertIsNone(first.get_text("code"))
            second.set_text("code", "123")
            self.assertEqual(first.get_text("code"), "123")
            first.set_text("other", "x")
            self.assertEqual(second.get_text("code"), "123")
            second.delete("code")
            self.assertIsNone(first.get_text("code"))
            self.assertEqual(first.get_text("other"), "x")

    @unittest.skipUnless(os.name == "nt", "DPAPI only exists on Windows")
    def test_real_windows_encryption_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "store.json"
            DPAPISecureStorage(path).set_text("key", "sk-secret")
            self.assertEqual(DPAPISecureStorage(path).get_text("key"), "sk-secret")
            self.assertNotIn("sk-secret", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
