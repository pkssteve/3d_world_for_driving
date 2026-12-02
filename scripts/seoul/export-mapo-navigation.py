"""Stream district mesh surfaces into CARLA RecastBuilder's OBJ coordinates."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from _tile_mesh import read_glb


AREAS = {
    "Ground": "block",
    "Water": "block",
    "Vegetation": "grass",
    "Buildings": "block",
    "Road": "road",
    "Sidewalk": "sidewalk",
    "Crosswalk": "crosswalk",
    "Poles": "block",
    "MunicipalMounts": "block",
    "MunicipalPedestrianSignals": "block",
}


def write_obj(stream, district, tiles):
    offset = 1
    counts = Counter()
    for tile in tiles:
        # GLB and Recast use the same east/up/south axes and meters.
        layers = read_glb(district / tile["path"])
        for name, area in AREAS.items():
            if name not in layers:
                continue
            vertices, faces = layers[name]
            np.savetxt(stream, vertices, fmt="v %.6f %.6f %.6f")
            stream.write(f"usemtl {area}\n")
            np.savetxt(stream, faces + offset, fmt="f %d %d %d")
            offset += len(vertices)
            counts[name] += len(faces)
    if not counts["Road"] or not counts["Sidewalk"]:
        raise ValueError("The selected navigation extent requires both driving and pedestrian surfaces.")
    return {"tiles": len(tiles), "vertices": offset - 1, "triangles_by_layer": dict(counts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tile", action="append", default=[], metavar="X_Y",
                        help="Optionally restrict the export to these 600 m tile IDs.")
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix != ".obj":
        parser.error("The output must be a new .obj file.")
    manifest = json.loads((args.district / "manifest.json").read_text())
    by_id = {Path(tile["path"]).stem.removeprefix("tile_"): tile for tile in manifest["tiles"]}
    missing = set(args.tile) - by_id.keys()
    if missing:
        parser.error(f"Tile IDs absent from the district: {', '.join(sorted(missing))}.")
    tiles = [tile for key, tile in by_id.items() if not args.tile or key in args.tile]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="ascii", dir=args.output.parent) as temporary:
        result = write_obj(temporary, args.district, tiles)
        temporary.flush()
        os.link(temporary.name, args.output)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
