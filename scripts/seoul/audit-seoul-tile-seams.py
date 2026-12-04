"""Measure horizontal continuity of the ground-level road mesh at shared GLB tile edges."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from shapely import intersection, polygons, union_all
from shapely.geometry import LineString

from _output import write_json
from _tile_mesh import read_glb


SNAP_TOLERANCE_M = .004


def ground_triangles(road):
    if road is None:
        return np.empty((0, 3, 2))
    points, indices = road
    xyz = points[indices]
    flat = np.max(np.abs(xyz[:, :, 1] - .007), axis=1) < .003
    return xyz[flat][:, :, [0, 2]]


def edge_section(triangles, axis, coordinate, span):
    if not len(triangles):
        return LineString()
    along = triangles[:, :, axis]
    near = (
        (along.min(axis=1) <= coordinate + SNAP_TOLERANCE_M)
        & (along.max(axis=1) >= coordinate - SNAP_TOLERANCE_M)
    )
    selected = triangles[near].copy()
    if not len(selected):
        return LineString()
    values = selected[:, :, axis]
    values[np.abs(values - coordinate) <= SNAP_TOLERANCE_M] = coordinate
    edge = LineString([(coordinate, start) if axis == 0 else (start, coordinate) for start in span])
    return union_all(intersection(polygons(selected), edge))


def audit(scene, scratch):
    data = json.loads((scene / "manifest.json").read_text())
    size = data["tile_size_m"]
    sections = {}
    with ExitStack() as stack:
        packs = {name: stack.enter_context(ZipFile(scene / name)) for name in {t["bundle"] for t in data["tiles"]}}
        temporary = scratch / "current.glb"
        for row in data["tiles"]:
            path = row["path"]
            x, y = map(int, Path(path).stem.removeprefix("tile_").split("_"))
            temporary.write_bytes(packs[row["bundle"]].read(path))
            triangles = ground_triangles(read_glb(temporary).get("Road"))
            west, east = x * size, (x + 1) * size
            north, south = -(y + 1) * size, -y * size
            sections[x, y] = {
                "west": edge_section(triangles, 0, west, (north, south)),
                "east": edge_section(triangles, 0, east, (north, south)),
                "north": edge_section(triangles, 1, north, (west, east)),
                "south": edge_section(triangles, 1, south, (west, east)),
            }
    comparisons = []
    for (x, y), tile in sections.items():
        for key, side, opposite in (((x + 1, y), "east", "west"), ((x, y + 1), "north", "south")):
            if key not in sections:
                continue
            a, b = tile[side], sections[key][opposite]
            union = a.union(b).length
            shared = a.intersection(b).length
            comparisons.append({
                "tiles": [[x, y], list(key)], "side": side, "road_edge_m": union,
                "shared_m": shared, "one_side_only_m": max(0., union - shared),
            })
    union = sum(row["road_edge_m"] for row in comparisons)
    shared = sum(row["shared_m"] for row in comparisons)
    if union <= 0:
        raise ValueError("No ground-level road crosses the shared tile edges.")
    return {
        "tile_count": len(sections), "adjacent_tile_pairs": len(comparisons),
        "road_seams": sum(row["road_edge_m"] > 0 for row in comparisons),
        "seams_with_more_than_10cm_unmatched": sum(row["one_side_only_m"] > .1 for row in comparisons),
        "road_edge_m": union, "shared_m": shared, "shared_fraction": shared / union,
        "snap_tolerance_m": SNAP_TOLERANCE_M,
        "worst_20_seams": sorted(comparisons, key=lambda row: -row["one_side_only_m"])[:20],
        "scope": "Ground road XY intersections from the two independently exported GLBs. "
                 "Steering and physical traversal are measured separately.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir=args.scratch) as temporary:
        result = audit(args.scene, Path(temporary))
    write_json(args.output, result)
    print(result["road_seams"], result["shared_fraction"], result["seams_with_more_than_10cm_unmatched"])


if __name__ == "__main__":
    main()
