"""Command-line entry point for offline inventory and optional bundle inspection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import apk, bundle, inventory
from . import __version__


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline FGO asset inspection")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    apk_cmd = commands.add_parser("apk-inspect", help="inspect the embedded UnityFS member of a local APK")
    apk_cmd.add_argument("--apk", type=Path, required=True)
    apk_cmd.add_argument("--expect-sha256", required=True)
    apk_cmd.add_argument("--region", choices=("JP", "NA", "CN", "KR", "TW", "UNKNOWN"), default="UNKNOWN")
    apk_cmd.add_argument("--game-version")
    apk_cmd.add_argument("--out", type=Path, required=True)
    make = commands.add_parser("inventory", help="classify an existing Atlas JSON index")
    make.add_argument("--index", type=Path, required=True)
    make.add_argument("--out", type=Path, required=True, help="new output directory")
    make.add_argument("--region", choices=("JP", "NA", "CN", "KR", "TW", "UNKNOWN"), required=True)
    make.add_argument("--source-url", required=True, help="reported source; never fetched")
    make.add_argument("--game-version")
    make.add_argument("--expect-sha256")
    search = commands.add_parser("search", help="search a generated candidate inventory")
    search.add_argument("--inventory", type=Path, required=True)
    search.add_argument("--text", default="")
    search.add_argument("--tag")
    search.add_argument("--priority", choices=tuple(inventory.PRIORITY_ORDER))
    for name in ("bundle-inspect", "bundle-export"):
        cmd = commands.add_parser(name, help="inspect an explicitly authorized unencrypted UnityFS file")
        cmd.add_argument("--bundle", type=Path, required=True)
        cmd.add_argument("--bundle-id", required=True, help="logical ID reported by the operator")
        cmd.add_argument("--expect-sha256", required=True)
        cmd.add_argument("--region", choices=("JP", "NA", "CN", "KR", "TW", "UNKNOWN"), required=True)
        cmd.add_argument("--game-version")
        cmd.add_argument("--out", type=Path, required=True, help="new output directory")
        if name == "bundle-export":
            cmd.add_argument("--object-key", required=True)
            cmd.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "apk-inspect":
            result = apk.inspect_apk(args.apk, args.out, expected_sha256=args.expect_sha256,
                                     region=args.region, game_version=args.game_version)
            print(json.dumps(result["inspection"], sort_keys=True))
        elif args.command == "inventory":
            result = inventory.build_inventory(args.index, args.out, region=args.region,
                source_url=args.source_url, game_version=args.game_version, expect_sha256=args.expect_sha256)
            print(json.dumps(result["counts"], sort_keys=True))
        elif args.command == "search":
            data = inventory.read_limited(args.inventory, inventory.MAX_INDEX_BYTES).decode("utf-8")
            for line in data.splitlines():
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get("tags"), list):
                    raise ValueError("invalid candidate inventory row")
                if args.priority and row.get("priority") != args.priority:
                    continue
                if args.tag and args.tag not in row["tags"]:
                    continue
                if args.text.casefold() not in json.dumps(row, ensure_ascii=False).casefold():
                    continue
                print(json.dumps(row, ensure_ascii=False, sort_keys=True))
        else:
            common = dict(expected_sha256=args.expect_sha256, bundle_id=args.bundle_id,
                          region=args.region, game_version=args.game_version)
            if args.command == "bundle-inspect":
                result = bundle.inspect_bundle(args.bundle, args.out, **common)
                print(json.dumps({"graphics_objects": result["graphics_objects"],
                                  "parse_failures": result["parse_failures"]}, sort_keys=True))
            else:
                bundle.export_candidate(args.bundle, args.out, object_key_value=args.object_key,
                                        reason=args.reason, **common)
                print("Unverified candidate exported.")
    except (ValueError, OSError, UnicodeError, ImportError, RecursionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
