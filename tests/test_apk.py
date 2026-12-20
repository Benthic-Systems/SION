import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from sion.apk import MEMBER, inspect_apk
from tests.synthetic_unityfs import unityfs


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ApkTests(unittest.TestCase):
    def make_apk(self, root, *, duplicate=False):
        path = root / "test.apk"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(MEMBER, unityfs())
                archive.writestr("../outside.txt", b"ignored")
                if duplicate:
                    archive.writestr(MEMBER, unityfs())
        return path

    def test_inspect_preserves_source_and_records_provenance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            apk = self.make_apk(root)
            pin = digest(apk)
            with patch("sion.apk.inspect_bundle", return_value={"graphics_objects": 1, "parse_failures": 0}):
                result = inspect_apk(apk, root / "output", expected_sha256=pin)
            self.assertEqual(result["status"], "inspected")
            self.assertEqual(digest(apk), pin)
            self.assertEqual((root / "output/inputs/data.unity3d").read_bytes(), unityfs())
            self.assertFalse((root / "outside.txt").exists())
            saved = json.loads((root / "output/apk-provenance.json").read_text())
            self.assertEqual(saved["apk"]["sha256"], pin)
            self.assertEqual(saved["member_provenance"]["sha256"], hashlib.sha256(unityfs()).hexdigest())

    def test_wrong_pin_and_duplicate_member_fail_before_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            apk = self.make_apk(root, duplicate=True)
            for pin in ("0" * 64, digest(apk)):
                with self.subTest(pin=pin), self.assertRaises(ValueError):
                    inspect_apk(apk, root / "output", expected_sha256=pin)
                self.assertFalse((root / "output").exists())

    def test_invalid_zip_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            apk = root / "invalid.apk"
            apk.write_bytes(b"not a zip")
            with self.assertRaisesRegex(ValueError, "APK ZIP"):
                inspect_apk(apk, root / "output", expected_sha256=digest(apk))
            self.assertFalse((root / "output").exists())


if __name__ == "__main__":
    unittest.main()
