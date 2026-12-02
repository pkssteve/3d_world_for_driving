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
    minimum = np.full(3, np.inf)
    maximum = np.full(3, -np.inf)
    for tile in tiles:
        # GLB and Recast use the same east/up/south axes and meters.
        layers = read_glb(district / tile["path"])
        for name, area in AREAS.items():
            if name not in layers:
                continue
            vertices, faces = layers[name]
            minimum = np.minimum(minimum, vertices.min(axis=0))
            maximum = np.maximum(maximum, vertices.max(axis=0))
            np.savetxt(stream, vertices, fmt="v %.6f %.6f %.6f")
            stream.write(f"usemtl {area}\n")
            np.savetxt(stream, faces + offset, fmt="f %d %d %d")
            offset += len(vertices)
            counts[name] += len(faces)
    if not counts["Road"] or not counts["Sidewalk"]:
        raise ValueError("The selected navigation extent requires both driving and pedestrian surfaces.")
    return {"tiles": len(tiles), "vertices": offset - 1, "triangles_by_layer": dict(counts),
            "lower_bound_m": minimum.tolist(), "upper_bound_m": maximum.tolist()}


def write_recast_settings(obj, settings, mesh, tile_cells):
    # CARLA RecastBuilder defaults for the agent, voxel size and polygon simplification.
    defaults = (.2, .01, 1.8, .2, .3, 45, 8, 20, 12, 1.3, 6, 3, .5, 0)
    values = (*defaults, *mesh["lower_bound_m"], *mesh["upper_bound_m"], tile_cells)
    with settings.open("x", encoding="utf-8") as output:
        output.write(f"f {obj.resolve()}\ns " + " ".join(map(str, values)) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tile", action="append", default=[], metavar="X_Y",
                        help="Optionally restrict the export to these 600 m tile IDs.")
    parser.add_argument("--recast-tile-cells", type=int,
                        help="Emit a .gset with this many 0.2 m cells per Recast tile edge.")
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix != ".obj":
        parser.error("The output must be a new .obj file.")
    settings = args.output.with_suffix(".gset")
    if args.recast_tile_cells is not None and (settings.exists() or not 64 <= args.recast_tile_cells <= 512):
        parser.error("Choose 64–512 cells and a new .gset output path.")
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
    if args.recast_tile_cells is not None:
        write_recast_settings(args.output, settings, result, args.recast_tile_cells)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
