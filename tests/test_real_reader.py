import hashlib
from importlib import metadata
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from sion.apk import MEMBER, inspect_apk
from sion.bundle import export_candidate, load_unityfs
from tests.synthetic_unityfs import unityfs


def reader_available():
    try:
        return metadata.version("UnityPy") == "1.25.4"
    except metadata.PackageNotFoundError:
        return False


@unittest.skipUnless(reader_available(), "requires UnityPy 1.25.4")
class RealReaderTests(unittest.TestCase):
    def test_synthetic_apk_and_texture_export(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            apk = root / "synthetic.apk"
            raw = unityfs()
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr(MEMBER, raw)
            result = inspect_apk(apk, root / "inspection",
                                 expected_sha256=hashlib.sha256(apk.read_bytes()).hexdigest())
            self.assertEqual(result["inspection"], {"graphics_objects": 1, "parse_failures": 0})
            records = json.loads((root / "inspection/inspection/objects.json").read_text())
            exported = export_candidate(root / "inspection/inputs/data.unity3d", root / "export",
                expected_sha256=hashlib.sha256(raw).hexdigest(), bundle_id="Synthetic/Texture",
                region="UNKNOWN", object_key_value=records[0]["object_key"],
                reason="Synthetic texture smoke test")
            self.assertEqual(exported["image"]["width"], 2)
            with Image.open(root / "export/images/candidate.png") as image:
                self.assertEqual(list(image.getdata()), [
                    (0, 0, 255, 255), (255, 255, 0, 255),
                    (255, 0, 0, 255), (0, 255, 0, 255)])

    def test_external_paths_and_streams_are_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            sentinel = Path(folder) / "outside.resS"
            sentinel.write_bytes(b"external data")
            env = load_unityfs(unityfs())
            self.assertFalse(env.fs.exists(str(sentinel)))
            with self.assertRaises(FileNotFoundError):
                env.load_file(str(sentinel))
            with self.assertRaises(FileNotFoundError):
                env.fs.open(str(sentinel), "rb")
            raw = unityfs(str(sentinel))
            bundle = Path(folder) / "stream.unity3d"
            bundle.write_bytes(raw)
            from sion.bundle import collect_objects
            records, _ = collect_objects(load_unityfs(raw))
            with self.assertRaises(ValueError):
                export_candidate(bundle, Path(folder) / "export",
                    expected_sha256=hashlib.sha256(raw).hexdigest(), bundle_id="Synthetic/Stream",
                    region="UNKNOWN", object_key_value=records[0]["object_key"], reason="Isolation test")
            self.assertFalse((Path(folder) / "export").exists())


if __name__ == "__main__":
    unittest.main()
