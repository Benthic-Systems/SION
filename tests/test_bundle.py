import hashlib
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from sion import bundle


def png_bytes():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\xd0\x00\xff")) + chunk(b"IEND", b""))


class FakeImage:
    size = (1, 1)

    def save(self, stream, format):
        assert format == "PNG"
        stream.write(png_bytes())


class FakeObject:
    def __init__(self, kind, path_id, item, filename="CAB-test"):
        self.type = NS(name=kind)
        self.path_id = path_id
        self.assets_file = NS(name=filename)
        self.item = item

    def parse_as_object(self):
        if isinstance(self.item, Exception):
            raise self.item
        return self.item


def fake_environment():
    rect = NS(x=0, y=0, width=1, height=1)
    ptr = NS(m_FileID=0, m_PathID=12)
    data = NS(texture=ptr, alphaTexture=None, textureRect=rect)
    sprite = NS(m_Name="star", m_Rect=rect, m_SpriteAtlas=NS(m_FileID=1, m_PathID=9),
                m_AtlasTags=[], m_RenderDataKey=(1, 2), m_RD=data, image=FakeImage())
    atlas = NS(m_Name="atlas", m_PackedSprites=[NS(m_FileID=0, m_PathID=1)],
               m_RenderDataMap=[((1, 2), data)])
    texture = NS(m_Name="texture", m_Width=1, m_Height=1, image=FakeImage())
    return NS(objects=[FakeObject("TextAsset", 4, RuntimeError("must never parse")),
                       FakeObject("Sprite", 1, sprite), FakeObject("SpriteAtlas", 9, atlas),
                       FakeObject("Texture2D", 12, texture), FakeObject("Sprite", 13, ValueError())])


class BundleTests(unittest.TestCase):
    def test_graphics_only_and_references(self):
        records, readers = bundle.collect_objects(fake_environment())
        self.assertEqual(len(records), 4)
        self.assertEqual(len(readers), 4)
        sprite, atlas, _, failed = records
        self.assertEqual(sprite["atlas_pointer"], {"file_id": 1, "path_id": 9})
        self.assertEqual(sprite["direct_render_data"]["texture"]["path_id"], 12)
        self.assertEqual(atlas["render_data"][0]["key"], [1, 2])
        self.assertEqual(atlas["packed_sprites"][0]["path_id"], 1)
        self.assertEqual(failed["status"], "parse_failed")

    def test_ambiguous_object_keys_fail(self):
        obj = FakeObject("Sprite", 1, NS(m_Name="one"))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            bundle.collect_objects(NS(objects=[obj, obj]))

    def test_inspect_and_export_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "sample.unity3d"
            content = b"UnityFS\x00synthetic test only"
            source.write_bytes(content)
            pin = hashlib.sha256(content).hexdigest()
            common = dict(expected_sha256=pin, bundle_id="CommonUI/DownloadCommonUI", region="JP",
                          loader=lambda data: fake_environment())
            summary = bundle.inspect_bundle(source, root / "inspect", **common)
            self.assertEqual(summary["parse_failures"], 1)
            manifest = bundle.export_candidate(source, root / "export", object_key_value=bundle.object_key("CAB-test", 1),
                                               reason="Synthetic star test", **common)
            image = (root / "export" / "images" / "candidate.png").read_bytes()
            self.assertEqual(image, png_bytes())
            self.assertEqual(manifest["image"]["sha256"], hashlib.sha256(image).hexdigest())
            self.assertEqual(manifest["provenance"]["input_sha256"], pin)
            self.assertIsNone(manifest["provenance"]["game_version"])
            self.assertEqual(manifest["status"], "unverified_candidate")
            self.assertEqual(source.read_bytes(), content)

    def test_rejects_wrong_input_before_loading(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "index.json"
            source.write_bytes(b"[]")
            pin = hashlib.sha256(b"[]").hexdigest()
            def fail_loader(data):
                self.fail("reader must not run")
            args = dict(expected_sha256=pin, bundle_id="CommonUI/DownloadCommonUI", region="JP", loader=fail_loader)
            with self.assertRaisesRegex(ValueError, "UnityFS"):
                bundle.inspect_bundle(source, Path(temp) / "out", **args)
            args["expected_sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                bundle.inspect_bundle(source, Path(temp) / "out", **args)
            self.assertFalse((Path(temp) / "out").exists())
            with self.assertRaisesRegex(ValueError, "logical asset path"):
                bundle.read_bundle(source, pin, "../escape")

    def test_export_rejects_atlas_unknown_and_empty_reason(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "sample"
            content = b"UnityFS\x00test"
            source.write_bytes(content)
            args = dict(expected_sha256=hashlib.sha256(content).hexdigest(), bundle_id="CommonUI/Prefabs",
                        region="JP", loader=lambda data: fake_environment())
            for key, reason in ((bundle.object_key("CAB-test", 9), "atlas"), ("0" * 64, "unknown"),
                                (bundle.object_key("CAB-test", 1), " ")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    bundle.export_candidate(source, Path(temp) / "out", object_key_value=key, reason=reason, **args)
            self.assertFalse((Path(temp) / "out").exists())

    def test_reader_version_gate_before_import(self):
        with patch.object(bundle.metadata, "version", return_value="0.0"):
            with self.assertRaisesRegex(ValueError, "1.25.4 required"):
                bundle.load_unityfs(b"unused")

    def test_reader_wrapper_blocks_external_paths(self):
        class FakeEnvironment:
            def __init__(self, data, fs, path):
                self.data, self.fs, self.path = data, fs, path
                self.files = {"bundle": NS(files={"cab": 1})}

            def get_cab(self, name):
                return "internal" if name == "known" else None

            def load_file(self, file, *args, **kwargs):
                return file

        class FakeFileSystem:
            pass

        modules = {"UnityPy": NS(Environment=FakeEnvironment), "fsspec": NS(),
                   "fsspec.spec": NS(AbstractFileSystem=FakeFileSystem)}
        with patch.dict(sys.modules, modules), patch.object(bundle.metadata, "version", return_value="1.25.4"):
            prefix = b"UnityFS\x00" + struct.pack(">I", 7) + b"5.x.x\x00" + b"2019.4.40f1\x00"
            header_size = (len(prefix) + 20 + 15) & ~15
            header = prefix + struct.pack(">qIII", header_size + 1, 1, 1, 0x40)
            data = header + bytes(header_size - len(header)) + bytes(1)
            env = bundle.load_unityfs(data)
            self.assertEqual(env.path, "")
            self.assertFalse(env.fs.exists("anywhere"))
            with self.assertRaises(FileNotFoundError):
                env.load_file("C:/outside/file")
            self.assertEqual(env.load_file("known"), "internal")
            self.assertEqual(env.load_file(b"inside"), b"inside")


if __name__ == "__main__":
    unittest.main()
