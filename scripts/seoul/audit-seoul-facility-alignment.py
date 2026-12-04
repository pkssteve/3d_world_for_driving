"""Measure horizontal alignment of surveyed Seoul traffic facilities with the base GLB."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from shapely import STRtree, points

from _output import write_json


HERE = Path(__file__).resolve().parent
MESH = runpy.run_path(str(HERE / "audit-seoul-road-surfaces.py"))
ADMIN = MESH["ADMIN"]
LIMITS = (1, 2, 3, 5, 10, 20)


def facility_groups(rows, districts, resolution):
    names, shapes = list(districts), list(districts.values())
    district_index = STRtree(shapes)
    groups = defaultdict(list)
    for layer, records in rows.items():
        xy = np.array([(row["x"], row["y"]) for row in records], dtype=float)
        assigned = np.full(len(xy), len(names), dtype=int)
        indexes, hits = district_index.query(points(xy), predicate="covered_by")
        np.minimum.at(assigned, indexes, hits)
        for (x, y), district in zip(xy, assigned, strict=True):
            key = int(x // resolution), int(y // resolution)
            label = names[district] if district < len(names) else "district_unassigned"
            groups[key].append((x, -y, (layer, label)))
    return groups


def measure(world, tiles, groups, layer, scratch, overlay=None):
    counts = {}
    for observations, distances, no_tile in MESH["surface_distances"](
        tiles, groups, world, scratch, max(LIMITS), layer=layer, overlay=overlay
    ):
        kinds = {(kind, district) for _, _, (kind, district) in observations}
        for kind, district in kinds:
            use = np.array([tag == (kind, district) for _, _, tag in observations])
            d = distances[use]
            entry = counts.setdefault(kind, {}).setdefault(
                district, dict(samples=0, on_surface=0, missing_tile=0, **{f"within_{r}_m": 0 for r in LIMITS})
            )
            entry["samples"] += len(d)
            entry["on_surface"] += int(np.count_nonzero(d == 0))
            entry["missing_tile"] += len(d) if no_tile else 0
            for limit in LIMITS:
                entry[f"within_{limit}_m"] += int(np.count_nonzero(d <= limit))
    totals = {}
    for key, rows in counts.items():
        totals[key] = {metric: sum(row[metric] for row in rows.values())
                       for metric in next(iter(rows.values()))}
    return {"projected_mesh_layer": layer, "totals": totals, "by_district": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--facilities", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--crosswalk-overlay", type=Path, help="Include a supplemental crosswalk GLB archive.")
    parser.add_argument("--reference-audit", type=Path, help="Reuse the unchanged road audit and compare the crosswalk audit.")
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    with ZipFile(args.facilities) as archive:
        source = json.loads(archive.read("facility-locations.json"))
    if source["projection"] != manifest["projection"]:
        raise ValueError("The traffic facilities and mesh use different coordinate frames.")
    raw = source["municipal_facilities"]
    districts = MESH["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    groups = facility_groups(raw, districts, manifest["tile_size_m"])
    tiles = {tuple(map(int, Path(row["path"]).stem.split("_")[1:])): row for row in manifest["tiles"]}
    reference = json.loads(args.reference_audit.read_text()) if args.reference_audit else None
    if reference and (reference["projection"] != source["projection"] or
                      reference.get("facility_archive_sha256") != ADMIN["sha256"](args.facilities)):
        raise ValueError("Reference measurements use a different facility source.")
    with TemporaryDirectory(dir=args.scratch) as directory:
        scratch = Path(directory) / "tile.glb"
        road = reference["road"] if reference else measure(args.world, tiles, groups, "Road", scratch)
        walk_groups = {key: [row for row in group if row[2][0] != "signal_mounts"] for key, group in groups.items()}
        crosswalk = measure(
            args.world, tiles, {key: rows for key, rows in walk_groups.items() if rows}, "Crosswalk", scratch,
            overlay=args.crosswalk_overlay,
        )
    for kind, rows in raw.items():
        if road["totals"][kind]["samples"] != len(rows):
            raise ValueError(f"Missing source locations for {kind}.")
    report = {
        "district_count": len(districts), "projection": source["projection"], "road": road, "crosswalk": crosswalk,
        "facility_archive_sha256": ADMIN["sha256"](args.facilities),
        "scope": "Nearest projected GLB triangles. Facility offsets can include sidewalks and mount location. "
                 "The audit measures XY alignment. Road-lane bindings and signal schedules require runtime validation.",
    }
    if args.crosswalk_overlay:
        report["crosswalk_overlay_sha256"] = ADMIN["sha256"](args.crosswalk_overlay)
    if reference:
        report["crosswalk_before_after"] = {
            kind: {key: [reference["crosswalk"]["totals"][kind][key], result[key]]
                   for key in ("samples", "on_surface", "within_2_m", "within_5_m", "within_10_m")}
            for kind, result in crosswalk["totals"].items()
        }
    write_json(args.output, report)
    print("Road", road["totals"])
    print("Crosswalk", crosswalk["totals"])


if __name__ == "__main__":
    main()
