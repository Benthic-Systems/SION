# SION

SION is an offline CLI for inspecting local FGO asset indexes and UnityFS
graphics. It can inspect the embedded UnityFS member of a local APK and export
one selected Texture2D or Sprite as a PNG with provenance.

SION does not download game assets, launch the game, access accounts or devices,
or modify the input. It does not extract the whole game.

## Install

Python 3.10 or newer is required. From a checkout, install the CLI with the
optional UnityFS reader.

```sh
python -m pip install -e ".[unity]"
sion --version
```

The index commands need only the standard library. The optional reader is
pinned to UnityPy 1.25.4. For an offline installation, provide the dependencies
from a trusted local wheel directory using pip's `--no-index` and
`--find-links` options.

## Inspect a local APK

Replace `APK_SHA256` with the SHA-256 of your authorized file. The output
directory must be new.

```sh
sion apk-inspect --apk game.apk --expect-sha256 APK_SHA256 --out output/apk-run
```

This reads only `assets/bin/Data/data.unity3d` from a base APK. It saves the
member in `inputs/`, a graphics inventory in `inspection/`, and a provenance
record in `apk-provenance.json`. Split APKs and downloadable game data are
outside this command's scope. The APK is limited to 512 MiB and the member to
256 MiB. The supplied region and version are recorded as operator-reported.

To compute a file hash with Python:

```sh
python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('game.apk').read_bytes()).hexdigest())"
```

## Inspect and export a bundle

Use the member SHA-256 from `apk-provenance.json`, or the hash of another
authorized unencrypted UnityFS file. Select an `object_key` from
`inspection/objects.json`.

```sh
sion bundle-inspect --bundle output/apk-run/inputs/data.unity3d --bundle-id APK/assets/bin/Data/data.unity3d --expect-sha256 BUNDLE_SHA256 --region UNKNOWN --out output/bundle-inspection
sion bundle-export --bundle output/apk-run/inputs/data.unity3d --bundle-id APK/assets/bin/Data/data.unity3d --expect-sha256 BUNDLE_SHA256 --region UNKNOWN --object-key OBJECT_KEY --reason "Selected UI candidate" --out output/candidate
```

Exports include a PNG and a manifest with the input hash, object identifier,
tool versions and selection reason. Sprite decoding depends on available
in-bundle references. Encrypted bundles, external streams, audio, models and
bulk export are unsupported. A texture may be an atlas. Candidate identity
requires visual comparison with the intended UI.

## Interpreting atlas results

A Texture2D can contain many unrelated UI elements. Its name or a material's
texture scale and offset cannot establish the identity of an individual
sprite. Inspect the Sprite or SpriteAtlas records for available texture
pointers and rectangle metadata. The CLI does not trace material or custom
UI component references and cannot establish runtime draw order.

PNG crops normally use a top-left origin. Unity rectangle metadata commonly
uses a bottom-left origin. For an unrotated, untrimmed texture of height H,
a PNG box (left, top, right, bottom) maps to the Unity rectangle
(left, H - bottom, right - left, bottom - top). Packed rotation, trimming,
separate alpha and UI scaling can affect the displayed result. Verify the
relevant sprite metadata and intended UI before treating a crop as confirmed.

## Search a local Atlas index

```sh
sion inventory --index asset_storage.json --region JP --source-url https://api.atlasacademy.io/export/JP/asset_storage.json --out output/index
sion search --inventory output/index/candidates.jsonl --priority high
```

The source URL is recorded as metadata and is never fetched. Index matches
are name-based leads. The inventory does not establish the contents of a bundle.

## Credits and license

SION is available under the [MIT License](LICENSE). Game assets and
third-party data retain their respective rights.

The asset inventory workflow was informed by
[FGOAssetsModifyTool](https://github.com/hexstr/FGOAssetsModifyTool) by hexstr.
The local index format comes from the
[Atlas Academy API](https://api.atlasacademy.io/docs). SION uses
[UnityPy](https://github.com/K0lb3/UnityPy) for optional UnityFS reading.
See [NOTICE.md](NOTICE.md) for attribution and scope.

## Tests

```sh
python -m unittest discover -s tests -t . -v
```

Tests use synthetic data. Real-reader tests run when UnityPy 1.25.4 is
installed and otherwise skip. No game files are included or needed.

See [SECURITY.md](SECURITY.md) for handling untrusted inputs and outputs.
