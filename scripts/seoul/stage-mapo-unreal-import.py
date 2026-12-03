"""Prepare a clean CARLA 0.9.15 Mapo-gu import directory from verified assets."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from _output import write_json


IMPORT_FILES = ("MapoGu.fbx", "MapoGu.xodr", "MapoGu.json")
NAVIGATION_FILE = "Nav/MapoGu.bin"


def digest(path):
    result = sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            result.update(chunk)
    return result.hexdigest()


def versions(assets, compatibility):
    if compatibility is None:
        return None
    details = json.loads((compatibility / "MapoGu.signal-id-map.json").read_text())
    derivative = compatibility / "MapoGu.runtime.xodr"
    if details["source_sha256"] != digest(assets / "MapoGu.xodr") or details["runtime_sha256"] != digest(derivative):
        raise ValueError("Use the runtime derivative made from these exact Mapo-gu source assets.")
    return derivative


def stage(assets, compatibility, output):
    expected = {}
    for row in (assets / "SHA256SUMS").read_text().splitlines():
        checksum, filename = row.split("  ", 1)
        expected[filename] = checksum
    for filename in (*IMPORT_FILES, NAVIGATION_FILE):
        if digest(assets / filename) != expected.get(filename):
            raise ValueError(f"The extracted asset differs from SHA256SUMS: {filename}")
    manifest = json.loads((assets / "MapoGu.json").read_text())
    maps = manifest["maps"]
    if len(maps) != 1 or manifest["props"] != []:
        raise ValueError("Expected the Mapo-gu single map import manifest.")
    entry = maps[0]
    if (entry.get("name"), entry.get("source"), entry.get("xodr")) != ("MapoGu", "MapoGu.fbx", "MapoGu.xodr"):
        raise ValueError("The import manifest must refer to the exact verified Mapo-gu filenames.")

    derivative = versions(assets, compatibility)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / "stage"
        package = staged / "Import" / "MapoGu"
        package.mkdir(parents=True)
        destinations = {f"Import/MapoGu/{name}": assets / name for name in IMPORT_FILES}
        destinations[NAVIGATION_FILE] = assets / NAVIGATION_FILE
        if derivative is not None:
            destinations["Import/MapoGu/MapoGu.xodr"] = derivative
        checksums = {}
        for name, source in destinations.items():
            target = staged / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, target)
            checksums[name] = digest(target)
            if checksums[name] != digest(source):
                raise ValueError(f"The staged file does not match its source: {name}")
        report = {"map": "MapoGu", "use_signal_aliases": derivative is not None, "staged_sha256": checksums,
                  "navigation_install_path": "Unreal/CarlaUE4/Content/MapoGu/Maps/MapoGu/Nav/MapoGu.bin"}
        write_json(staged / "staging-verification.json", report)
        staged.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True, help="Extracted mapo-gu-corrected-world-kit.zip.")
    parser.add_argument("--signal-compatibility", type=Path, help="Extracted mapo-gu-signal-id-compatibility.zip.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new staging directory.")
    stage(args.assets, args.signal_compatibility, args.output)
    print(f"Prepared the verified Mapo-gu import files in {args.output / 'Import'}.")


if __name__ == "__main__":
    main()
