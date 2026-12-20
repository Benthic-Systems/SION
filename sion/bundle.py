"""Read-only UnityFS graphics inspection and selective export."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import platform
import re
import struct
from importlib import metadata
from pathlib import Path

from . import __version__
from .inventory import checked_sha256, new_output_directory, read_limited, safe_asset_path, write_json

READER_VERSION = "1.25.4"
MAX_BUNDLE_BYTES = 256 * 1024 * 1024
OBJECT_TYPES = {"Sprite", "Texture2D", "SpriteAtlas"}


def validate_unityfs_header(data: bytes) -> None:
    """Reject truncated or inconsistent containers before invoking the reader."""
    if len(data) < 12 or not data.startswith(b"UnityFS\x00"):
        raise ValueError("invalid UnityFS signature or truncated header")
    version = struct.unpack_from(">I", data, 8)[0]
    if not 6 <= version <= 100:
        raise ValueError("unsupported UnityFS format version")
    offset = 12
    versions = []
    for _ in range(2):
        end = data.find(b"\x00", offset, min(offset + 256, len(data)))
        if end < 0:
            raise ValueError("unterminated UnityFS version string")
        versions.append(data[offset:end])
        offset = end + 1
    if len(data) - offset < 20:
        raise ValueError("truncated UnityFS size header")
    declared, packed, unpacked, flags = struct.unpack_from(">qIII", data, offset)
    start = offset + 20
    if version >= 7:
        start = (start + 15) & ~15
    if declared != len(data) or start > len(data):
        raise ValueError("UnityFS declared size does not match input")
    if not packed or not unpacked or packed > len(data) - start or unpacked > 16 * 1024 * 1024:
        raise ValueError("invalid or oversized UnityFS block-info size")
    engine = re.match(rb"(\d+)\.(\d+)\.(\d+)", versions[1])
    if engine:
        major, minor, patch = map(int, engine.groups())
        old_flags = (major < 2020 or (major == 2020 and (minor, patch) < (3, 34))
                     or (major == 2021 and (minor, patch) < (3, 2))
                     or (major == 2022 and (minor, patch) < (1, 1)))
    else:
        old_flags = True
    if flags & 0x1400 or (old_flags and flags & 0x200):
        raise ValueError("encrypted UnityFS bundles are unsupported")


def load_unityfs(data: bytes):
    """Load only supplied bytes. Missing dependencies cannot be found on disk or network."""
    try:
        version = metadata.version("UnityPy")
    except metadata.PackageNotFoundError as exc:
        raise ValueError("UnityPy is not installed; review the reader before using it") from exc
    if version != READER_VERSION:
        raise ValueError(f"UnityPy {READER_VERSION} required, found {version}")
    validate_unityfs_header(data)
    import UnityPy
    from fsspec.spec import AbstractFileSystem

    class NoExternalFiles(AbstractFileSystem):
        def exists(self, path, **kwargs):
            return False

        def isfile(self, path):
            return False

        def open(self, path, *args, **kwargs):
            raise FileNotFoundError("external files are disabled")

        def walk(self, path, *args, **kwargs):
            return iter(())

    class IsolatedEnvironment(UnityPy.Environment):
        def load_file(self, file, *args, **kwargs):
            # UnityPy's normal string-path branch can probe the host filesystem
            # directly, independently of its filesystem object.
            if isinstance(file, (str, os.PathLike)):
                cab = self.get_cab(os.fspath(file))
                if cab is None:
                    raise FileNotFoundError("external bundle dependencies are disabled")
                return cab
            return super().load_file(file, *args, **kwargs)

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            environment = IsolatedEnvironment(data, fs=NoExternalFiles(), path="")
        if not any(getattr(item, "files", None) for item in environment.files.values()):
            raise ValueError("UnityFS contains no readable entries")
        return environment
    except Exception as exc:
        raise ValueError(f"invalid or unsupported UnityFS bundle ({type(exc).__name__})") from exc


def read_bundle(path: Path, expected_sha256: str, bundle_id: str) -> tuple[bytes, str]:
    if not safe_asset_path(bundle_id):
        raise ValueError("bundle ID must be a safe logical asset path")
    data = read_limited(path, MAX_BUNDLE_BYTES)
    digest = hashlib.sha256(data).hexdigest()
    if digest != checked_sha256(expected_sha256):
        raise ValueError("bundle SHA-256 does not match the expected pin")
    if not data.startswith(b"UnityFS\x00"):
        raise ValueError("input is not an unencrypted UnityFS bundle")
    return data, digest


def object_key(serialized_file: str, path_id: int) -> str:
    encoded = json.dumps([serialized_file, path_id], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def pointer(value):
    if value is None:
        return None
    file_id, path_id = getattr(value, "m_FileID", None), getattr(value, "m_PathID", None)
    if file_id is None or path_id is None:
        return None
    return {"file_id": int(file_id), "path_id": int(path_id)}


def structured_key(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [structured_key(part) for part in value]
    fields = getattr(type(value), "__attrs_attrs__", ())
    if fields:
        return {field.name: structured_key(getattr(value, field.name)) for field in fields}
    return None


def rectangle(value):
    if value is None:
        return None
    result = {name: float(getattr(value, name)) for name in ("x", "y", "width", "height")}
    if not all(math.isfinite(number) for number in result.values()):
        raise ValueError("non-finite rectangle")
    return result


def render_data(value):
    if value is None:
        return None
    return {"texture": pointer(getattr(value, "texture", None)),
            "alpha_texture": pointer(getattr(value, "alphaTexture", None)),
            "texture_rect": rectangle(getattr(value, "textureRect", None))}


def collect_objects(environment) -> tuple[list[dict], dict]:
    """Inspect only graphics types, retaining parse failures as evidence."""
    records, readers = [], {}
    for obj in environment.objects:
        kind = obj.type.name
        if kind not in OBJECT_TYPES:
            continue
        filename = str(obj.assets_file.name)
        path_id = int(obj.path_id)
        key = object_key(filename, path_id)
        if key in readers:
            raise ValueError("duplicate serialized-file/path-ID pair; object identity is ambiguous")
        readers[key] = obj
        record = {"object_key": key, "serialized_file": filename, "path_id": path_id, "type": kind}
        try:
            item = obj.parse_as_object()
            record["name"] = str(item.m_Name)
            if kind == "Texture2D":
                record["width"] = int(item.m_Width)
                record["height"] = int(item.m_Height)
            elif kind == "Sprite":
                record["rect"] = rectangle(getattr(item, "m_Rect", None))
                record["atlas_pointer"] = pointer(getattr(item, "m_SpriteAtlas", None))
                record["atlas_tags"] = list(getattr(item, "m_AtlasTags", None) or [])
                record["render_key"] = structured_key(getattr(item, "m_RenderDataKey", None))
                record["direct_render_data"] = render_data(getattr(item, "m_RD", None))
            else:
                record["packed_sprites"] = [pointer(p) for p in (getattr(item, "m_PackedSprites", None) or [])]
                record["render_data"] = [
                    {"key": structured_key(k), "data": render_data(v)}
                    for k, v in (getattr(item, "m_RenderDataMap", None) or [])
                ]
            record["status"] = "inspected"
        except Exception as exc:
            record["status"] = "parse_failed"
            record["error_type"] = type(exc).__name__
        records.append(record)
    return sorted(records, key=lambda r: (r["serialized_file"], r["path_id"])), readers


def provenance(path: Path, digest: str, bundle_id: str, region: str, game_version: str | None) -> dict:
    packages = {}
    for package in ("UnityPy", "Pillow", "lz4", "brotli", "texture2ddecoder", "etcpak",
                    "astc-encoder-py", "fmod-toolkit", "fsspec", "attrs", "tpk-ar"):
        try:
            packages[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            packages[package] = None
    return {"schema_version": 1, "input_kind": "unityfs_bundle", "input_file": str(path.absolute()),
            "input_sha256": digest, "reported_bundle_id": bundle_id, "region": region,
            "game_version": game_version, "tool": "sion", "tool_version": __version__,
            "python_version": platform.python_version(), "reader": "UnityPy", "reader_version": READER_VERSION,
            "installed_packages": packages}


def inspect_bundle(path: Path, output: Path, *, expected_sha256: str, bundle_id: str,
                   region: str, game_version: str | None = None, loader=load_unityfs) -> dict:
    data, digest = read_bundle(path, expected_sha256, bundle_id)
    records, _ = collect_objects(loader(data))
    summary = {"provenance": provenance(path, digest, bundle_id, region, game_version),
               "graphics_objects": len(records),
               "parse_failures": sum(r["status"] == "parse_failed" for r in records),
               "visual_confirmation": "unverified"}
    dest = new_output_directory(output)
    write_json(dest / "objects.json", records)
    write_json(dest / "summary.json", summary)
    return summary


def export_candidate(path: Path, output: Path, *, expected_sha256: str, bundle_id: str,
                     region: str, object_key_value: str, reason: str,
                     game_version: str | None = None, loader=load_unityfs) -> dict:
    key = checked_sha256(object_key_value)
    if not reason.strip():
        raise ValueError("a candidate selection reason is required")
    data, digest = read_bundle(path, expected_sha256, bundle_id)
    records, readers = collect_objects(loader(data))
    record = next((r for r in records if r["object_key"] == key), None)
    if record is None or record["type"] not in {"Sprite", "Texture2D"} or record["status"] != "inspected":
        raise ValueError("object key must identify an inspected Sprite or Texture2D")
    try:
        image = readers[key].parse_as_object().image
        width, height = map(int, image.size)
        if width <= 0 or height <= 0 or width * height > 64_000_000:
            raise ValueError("invalid or oversized image dimensions")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        png = buffer.getvalue()
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("decoder did not produce PNG")
    except Exception as exc:
        raise ValueError(f"image decoding failed ({type(exc).__name__}); check bundle dependencies") from exc
    manifest = {"provenance": provenance(path, digest, bundle_id, region, game_version),
                "object": record, "reason": reason.strip(), "status": "unverified_candidate",
                "image": {"file": "images/candidate.png", "width": width, "height": height,
                          "sha256": hashlib.sha256(png).hexdigest()}}
    dest = new_output_directory(output)
    (dest / "images").mkdir()
    with (dest / "images" / "candidate.png").open("xb") as stream:
        stream.write(png)
    write_json(dest / "manifest.json", manifest)
    return manifest
