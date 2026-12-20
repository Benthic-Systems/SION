import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sion import inventory
from sion.__main__ import main


def row(path="CommonUI/DownloadCommonUI", **changes):
    result = {"first": "1", "required": "SYSTEM", "size": 123, "crc32": 42,
              "path": path, "folder": path.rpartition("/")[0], "fileName": path.rpartition("/")[2]}
    result.update(changes)
    return result


def encoded(rows):
    return json.dumps(rows, ensure_ascii=False).encode("utf-8")


class InventoryTests(unittest.TestCase):
    def test_classification_and_reasons(self):
        common = inventory.classify(row())
        self.assertEqual(common["priority"], "high")
        self.assertEqual(common["status"], "unverified_index_candidate")
        atlas = inventory.classify(row("UISkin/UISkin01CommonBG1Atlas"))
        self.assertEqual(atlas["tags"], ["ui-atlas", "ui-skin"])
        self.assertEqual(atlas["priority"], "medium")
        self.assertIn("grail-name", inventory.classify(row("Image/cut_Grail"))["tags"])
        self.assertIsNone(inventory.classify(row("Battle/Start/1")))
        self.assertIsNone(inventory.classify(row("Servants/1234567")))

    def test_identical_duplicates_and_conflicts(self):
        rows, count = inventory.parse_index(encoded([row(), row()]))
        self.assertEqual((len(rows), count), (1, 1))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            inventory.parse_index(encoded([row(), row(size=124)]))

    def test_invalid_json_and_schema(self):
        cases = [b"{", b"{}", b"[null]", b'[{"path":"a","path":"b"}]', b"\xff",
                 encoded([row(size=True)]), encoded([row(crc32=-1)]),
                 encoded([row(crc32=2**32)]), encoded([row(required="")]),
                 encoded([row(fileName=None)])]
        for data in cases:
            with self.subTest(data=data[:50]), self.assertRaises(ValueError):
                inventory.parse_index(data)

    def test_unsafe_asset_paths(self):
        for path in ("", "/absolute", "a/../b", "./a", "a//b", "a\\b", "C:/x", "a/\x00b", "a/\nb"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                inventory.parse_index(encoded([row(path)]))
        self.assertTrue(inventory.safe_asset_path("UISkin/名前"))

    def test_source_url_and_pin_validation(self):
        for url in ("http://example.com", "https://user@example.com", "https://example.com/?token=x",
                    "https://example.com/#x", "file:///x"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                inventory.validate_source_url(url)
        self.assertEqual(inventory.checked_sha256("A" * 64), "a" * 64)
        for pin in ("abc", "z" * 64, "a" * 65):
            with self.assertRaises(ValueError):
                inventory.checked_sha256(pin)

    def test_deterministic_build_search_and_source_preservation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "index.json"
            original = encoded([row("Image/Grail"), row(), row("CardLevel/DownloadCardLevel"), row()])
            source.write_bytes(original)
            pin = hashlib.sha256(original).hexdigest()
            kwargs = dict(region="JP", source_url="https://example.org/index.json", expect_sha256=pin)
            a = inventory.build_inventory(source, root / "a", **kwargs)
            b = inventory.build_inventory(source, root / "b", **kwargs)
            self.assertEqual(a, b)
            self.assertEqual(a["counts"]["source_rows"], 4)
            self.assertEqual((root / "a" / "candidates.jsonl").read_bytes(),
                             (root / "b" / "candidates.jsonl").read_bytes())
            self.assertEqual((root / "a" / "summary.json").read_bytes(),
                             (root / "b" / "summary.json").read_bytes())
            self.assertEqual(source.read_bytes(), original)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main(["search", "--inventory", str(root / "a" / "candidates.jsonl"),
                               "--tag", "common-ui", "--text", "commonui"])
            self.assertEqual(status, 0)
            self.assertEqual(len(out.getvalue().splitlines()), 1)

    def test_wrong_pin_and_existing_output_fail_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "index.json"
            source.write_bytes(encoded([row()]))
            kwargs = dict(region="JP", source_url="https://example.org/index.json")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                inventory.build_inventory(source, root / "new", expect_sha256="0" * 64, **kwargs)
            self.assertFalse((root / "new").exists())
            (root / "existing").mkdir()
            marker = root / "existing" / "marker"
            marker.write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                inventory.build_inventory(source, root / "existing", **kwargs)
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_output_traversal_and_size_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "input"
            source.write_bytes(b"12345")
            with self.assertRaises(ValueError):
                inventory.read_limited(source, 4)
            with self.assertRaises(ValueError):
                inventory.new_output_directory(root / "x" / ".." / "escape")

    def test_symlink_output_rejected_when_supported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "target").mkdir()
            try:
                (root / "link").symlink_to(root / "target", target_is_directory=True)
            except OSError:
                self.skipTest("symlinks unavailable")
            with self.assertRaises(ValueError):
                inventory.new_output_directory(root / "link" / "child")
            self.assertFalse((root / "target" / "child").exists())

    def test_symlink_parent_check_without_host_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            link = Path(temp) / "link"
            with patch.object(Path, "is_symlink", lambda path: path == link):
                with self.assertRaisesRegex(ValueError, "symlinks"):
                    inventory.new_output_directory(link / "child")


if __name__ == "__main__":
    unittest.main()
