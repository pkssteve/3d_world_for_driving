"""Stream district mesh surfaces into CARLA RecastBuilder's OBJ coordinates."""

import argparse
from collections import Counter
import json
import math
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


def write_obj(stream, district, tiles, clip=None):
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
            if clip is not None:
                low, high = clip
                triangles = vertices[faces]
                keep = (np.all(triangles.max(axis=1) >= low, axis=1) &
                        np.all(triangles.min(axis=1) <= high, axis=1))
                faces = faces[keep]
                if not len(faces):
                    continue
                used, remapped = np.unique(faces, return_inverse=True)
                vertices, faces = vertices[used], remapped.reshape(-1, 3)
            minimum = np.minimum(minimum, vertices.min(axis=0))
            maximum = np.maximum(maximum, vertices.max(axis=0))
            np.savetxt(stream, vertices, fmt="v %.6f %.6f %.6f")
            stream.write(f"usemtl {area}\n")
            np.savetxt(stream, faces + offset, fmt="f %d %d %d")
            offset += len(vertices)
            counts[name] += len(faces)
    if not counts["Road"] or not counts["Sidewalk"]:
        raise ValueError("The selected navigation extent requires both driving and pedestrian surfaces.")
    if clip is not None:
        minimum, maximum = clip
    return {"tiles": len(tiles), "vertices": offset - 1, "triangles_by_layer": dict(counts),
            "lower_bound_m": minimum.tolist(), "upper_bound_m": maximum.tolist()}


def write_recast_settings(obj, settings, mesh, tile_cells, partition=0, spacing=.6, error=.005):
    # CARLA RecastBuilder defaults for the agent, voxel size and polygon simplification.
    voxel_size, voxel_height = .2, .01
    defaults = (voxel_size, voxel_height, 1.8, .2, .3, 45, 8, 20, 12, 1.3, 6)
    detail = (spacing/voxel_size, error/voxel_height, partition)
    values = (*defaults, *detail, *mesh["lower_bound_m"], *mesh["upper_bound_m"], tile_cells)
    with settings.open("x", encoding="utf-8") as output:
        output.write(f"f {obj.resolve()}\ns " + " ".join(map(str, values)) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tile", action="append", default=[], metavar="X_Y",
                        help="Optionally restrict the export to these 600 m tile IDs.")
    parser.add_argument("--clip-min", nargs=3, type=float, metavar=("EAST", "UP", "SOUTH"),
                        help="Set the lower local Recast bound in meters.")
    parser.add_argument("--clip-max", nargs=3, type=float, metavar=("EAST", "UP", "SOUTH"),
                        help="Set the upper local Recast bound in meters.")
    parser.add_argument("--recast-tile-cells", type=int,
                        help="Emit a .gset with this many 0.2 m cells per Recast tile edge.")
    parser.add_argument("--recast-monotone", action="store_true", help="Use monotone Recast partitions.")
    parser.add_argument("--recast-detail-spacing-m", type=float, default=None,
                        help="Sample walkable-polygon detail at this spacing, in meters.")
    parser.add_argument("--recast-detail-error-m", type=float, default=None,
                        help="Allowed height variation while simplifying Recast detail, in meters.")
    args = parser.parse_args()
    if args.output.exists() or args.output.suffix != ".obj":
        parser.error("The output must be a new .obj file.")
    if (args.clip_min is None) != (args.clip_max is None):
        parser.error("Provide both --clip-min and --clip-max.")
    clip = None if args.clip_min is None else np.array([args.clip_min, args.clip_max])
    if clip is not None and (not np.isfinite(clip).all() or not np.all(clip[0] < clip[1])):
        parser.error("Clip bounds must be finite and lower than the corresponding upper bounds.")
    settings = args.output.with_suffix(".gset")
    tile_cells = 256 if args.recast_tile_cells is None else args.recast_tile_cells
    custom_settings = clip is not None or args.recast_monotone or any(value is not None for value in
                          (args.recast_tile_cells, args.recast_detail_spacing_m, args.recast_detail_error_m))
    if custom_settings and (settings.exists() or not 64 <= tile_cells <= 512):
        parser.error("Choose 64–512 cells and a new .gset output path.")
    spacing = .6 if args.recast_detail_spacing_m is None else args.recast_detail_spacing_m
    error = .005 if args.recast_detail_error_m is None else args.recast_detail_error_m
    if not (math.isfinite(spacing) and spacing >= .18 and math.isfinite(error) and error > 0):
        parser.error("Choose at least 0.18 m detail spacing and a positive detail height tolerance.")
    manifest = json.loads((args.district / "manifest.json").read_text())
    by_id = {Path(tile["path"]).stem.removeprefix("tile_"): tile for tile in manifest["tiles"]}
    missing = set(args.tile) - by_id.keys()
    if missing:
        parser.error(f"Tile IDs absent from the district: {', '.join(sorted(missing))}.")
    tiles = [tile for key, tile in by_id.items() if not args.tile or key in args.tile]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="ascii", dir=args.output.parent) as temporary:
        result = write_obj(temporary, args.district, tiles, clip)
        temporary.flush()
        os.link(temporary.name, args.output)
    if custom_settings:
        write_recast_settings(args.output, settings, result, tile_cells, int(args.recast_monotone), spacing, error)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
