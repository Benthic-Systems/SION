"""Read an Atlas AssetStorage JSON export and classify possible UI sources."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

MAX_INDEX_BYTES = 64 * 1024 * 1024
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")

# These are search heuristics. A match never establishes sprite identity.
RULES = (
    ("common-ui", "high", re.compile(r"^CommonUI/", re.I),
     "Common UI container may hold shared card graphics or prefab references"),
    ("card-level", "medium", re.compile(r"^CardLevel(?:/|$)", re.I),
     "Card-level container may reference card overlays"),
    ("enhancement-context", "medium",
     re.compile(r"^(?:Combine|GrandServantList|ServantStatus)(?:/|$)", re.I),
     "Servant or combine context may reference enhancement card UI"),
    ("ui-atlas", "medium", re.compile(r"atlas", re.I),
     "Atlas name suggests packed graphics; contents and relevance are unknown"),
    ("ui-skin", "low", re.compile(r"^UISkin/", re.I),
     "UI skin may contain shared interface graphics"),
    ("party-ui", "low", re.compile(r"^PartyOrganization/DownloadPartyOrganization$", re.I),
     "Party organization may reuse servant card graphics"),
    ("grail-name", "low", re.compile(r"grail", re.I),
     "Grail in name; may be unrelated story, audio, or effect content"),
    ("rarity-name", "low", re.compile(r"rarity|(?:^|[/_.@-])rare(?:$|[/_.@0-9-])", re.I),
     "Rarity-related name; visual identity is unverified"),
    ("star-name", "low", re.compile(r"(?:^|[/_.@-])stars?(?:$|[/_.@0-9-]|shine|dust)", re.I),
     "Star-related name; may be an unrelated effect"),
    ("enhance-name", "low", re.compile(r"enhanc|strengthen|level.?up", re.I),
     "Enhancement-related name; visual identity is unverified"),
)
PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def checked_sha256(value: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ValueError("expected SHA-256 must contain exactly 64 hex digits")
    return value.lower()


def read_limited(path: Path, limit: int) -> bytes:
    if not path.is_file():
        raise ValueError("input must be an existing regular file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"input exceeds the {limit}-byte limit")
    return data


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def safe_asset_path(value: object) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return False
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return False
    return all(part not in ("", ".", "..") for part in value.split("/"))


def parse_index(data: bytes) -> tuple[list[dict], int]:
    """Validate records and collapse only byte-equivalent metadata duplicates."""
    try:
        rows = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("invalid UTF-8 JSON index") from exc
    if not isinstance(rows, list):
        raise ValueError("index must be a JSON array")
    unique = {}
    duplicates = 0
    for position, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"row {position}: expected an object")
        if not safe_asset_path(row.get("path")):
            raise ValueError(f"row {position}: unsafe or missing asset path")
        for key in ("first", "required", "folder", "fileName"):
            if not isinstance(row.get(key), str):
                raise ValueError(f"row {position}: {key} must be a string")
        if not row["required"] or not row["fileName"]:
            raise ValueError(f"row {position}: empty storage or filename")
        for key, maximum in (("size", None), ("crc32", 0xFFFFFFFF)):
            value = row.get(key)
            if type(value) is not int or value < 0 or (maximum is not None and value > maximum):
                raise ValueError(f"row {position}: invalid {key}")
        path = row["path"]
        if path in unique:
            if unique[path] != row:
                raise ValueError(f"row {position}: conflicting records for {path!r}")
            duplicates += 1
        else:
            unique[path] = row
    return list(unique.values()), duplicates


def classify(row: dict) -> dict | None:
    matches = [(tag, priority, reason) for tag, priority, pattern, reason in RULES
               if pattern.search(row["path"])]
    if not matches:
        return None
    priority = min((item[1] for item in matches), key=PRIORITY_ORDER.__getitem__)
    return {
        "asset_path": row["path"], "storage": row["required"],
        "size_bytes": row["size"], "crc32": row["crc32"],
        "priority": priority, "tags": [item[0] for item in matches],
        "reasons": [item[2] for item in matches], "status": "unverified_index_candidate",
    }


def validate_source_url(url: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment):
        raise ValueError("source URL must be HTTPS without credentials, query, or fragment")


def new_output_directory(path: Path) -> Path:
    """Create a new directory without following existing symlink/junction parents."""
    if ".." in path.parts:
        raise ValueError("output path must not contain '..'")
    absolute = path.absolute()
    for component in (absolute, *absolute.parents):
        if component.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(component)):
            raise ValueError("output path must not use symlinks or junctions")
    absolute.mkdir(parents=True, exist_ok=False)
    return absolute


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def build_inventory(index: Path, output: Path, *, region: str, source_url: str,
                    game_version: str | None = None, expect_sha256: str | None = None) -> dict:
    validate_source_url(source_url)
    data = read_limited(index, MAX_INDEX_BYTES)
    digest = hashlib.sha256(data).hexdigest()
    if expect_sha256 is not None and digest != checked_sha256(expect_sha256):
        raise ValueError("input SHA-256 does not match the expected pin")
    rows, duplicates = parse_index(data)
    candidates = [candidate for row in rows if (candidate := classify(row)) is not None]
    candidates.sort(key=lambda item: (PRIORITY_ORDER[item["priority"]], item["asset_path"]))
    summary = {
        "schema_version": 1,
        "input": {"kind": "atlas_asset_storage_json_index", "file": str(index.absolute()),
                  "bytes": len(data), "sha256": digest, "reported_source_url": source_url,
                  "region": region, "game_version": game_version},
        "counts": {"source_rows": len(rows) + duplicates, "unique_paths": len(rows),
                   "identical_duplicates": duplicates, "candidates": len(candidates),
                   "by_priority": {p: sum(c["priority"] == p for c in candidates)
                                   for p in PRIORITY_ORDER}},
        "interpretation": "Index metadata only. No bundle contents or UI sprite identities verified.",
    }
    dest = new_output_directory(output)
    with (dest / "candidates.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
        for candidate in candidates:
            stream.write(json.dumps(candidate, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
    write_json(dest / "summary.json", summary)
    return summary
