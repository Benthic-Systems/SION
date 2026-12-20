"""Inspect the embedded UnityFS bundle of an explicitly supplied local APK."""
from __future__ import annotations

import hashlib
from pathlib import Path
import zipfile

from .bundle import MAX_BUNDLE_BYTES, inspect_bundle, validate_unityfs_header
from .inventory import checked_sha256, new_output_directory, write_json

MEMBER = "assets/bin/Data/data.unity3d"
MAX_APK_BYTES = 512 * 1024 * 1024


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_apk(apk: Path, output: Path, *, expected_sha256: str,
                region: str = "UNKNOWN", game_version: str | None = None) -> dict:
    """Read one fixed ZIP member and inspect it. The APK is never modified."""
    expected = checked_sha256(expected_sha256)
    apk = apk.resolve(strict=True)
    if not apk.is_file() or apk.stat().st_size > MAX_APK_BYTES:
        raise ValueError("APK must be a regular file of at most 512 MiB")
    if file_sha256(apk) != expected:
        raise ValueError("APK SHA-256 does not match the expected pin")
    try:
        with zipfile.ZipFile(apk) as archive:
            entries = [entry for entry in archive.infolist() if entry.filename == MEMBER]
            if len(entries) != 1:
                raise ValueError("APK must contain exactly one " + MEMBER)
            entry = entries[0]
            if entry.flag_bits & 1 or entry.file_size > MAX_BUNDLE_BYTES:
                raise ValueError("encrypted or oversized APK member")
            with archive.open(entry) as stream:
                data = stream.read(MAX_BUNDLE_BYTES + 1)
            if len(data) != entry.file_size or len(data) > MAX_BUNDLE_BYTES:
                raise ValueError("APK member size mismatch")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("invalid or unsupported APK ZIP") from exc
    validate_unityfs_header(data)
    member_hash = hashlib.sha256(data).hexdigest()
    destination = new_output_directory(output)
    inputs = destination / "inputs"
    inputs.mkdir()
    bundle_path = inputs / "data.unity3d"
    with bundle_path.open("xb") as stream:
        stream.write(data)
    del data
    report = {
        "schema_version": 1,
        "status": "failed",
        "apk": {"path": str(apk), "bytes": apk.stat().st_size, "sha256": expected},
        "member": MEMBER,
        "member_provenance": {"bytes": entry.file_size, "sha256": member_hash,
                              "zip_crc32": f"{entry.CRC:08x}", "zip_method": entry.compress_type},
        "region": region,
        "reported_game_version": game_version,
        "visual_confirmation": "unverified",
    }
    try:
        result = inspect_bundle(bundle_path, destination / "inspection",
            expected_sha256=member_hash, bundle_id="APK/" + MEMBER,
            region=region, game_version=game_version)
        report["inspection"] = {"graphics_objects": result["graphics_objects"],
                                "parse_failures": result["parse_failures"]}
        if file_sha256(apk) != expected:
            raise ValueError("APK changed during inspection")
        report["status"] = "inspected"
    except Exception as exc:
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        write_json(destination / "apk-provenance.json", report)
    return report
