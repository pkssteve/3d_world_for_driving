"""Screen horizontal overlaps between driving surfaces, route footprints and building bases."""

import argparse
import json
from pathlib import Path

import numpy as np
from shapely import STRtree, points, polygons, union_all

from _output import write_json
from _tile_mesh import read_glb


def footprint_index(district, tiles, ceiling):
    projected = []
    for tile in tiles:
        meshes = read_glb(district / tile["path"])
        if "Buildings" not in meshes:
            continue
        vertices, faces = meshes["Buildings"]
        xyz = vertices[faces].astype(float)
        normal = np.cross(xyz[:,1]-xyz[:,0], xyz[:,2]-xyz[:,0])[:,1]
        floors = (normal < 0) & (np.ptp(xyz[:,:,1], axis=1) < .001) & (xyz[:,0,1] < ceiling)
        projected.extend(polygons(xyz[floors][:,:,[0,2]]))
    return STRtree(projected)


def road_overlap(district, tiles, buildings, ground_band):
    entries = []
    for tile in tiles:
        relative = tile["path"]
        meshes = read_glb(district / relative)
        if "Road" not in meshes:
            continue
        vertices, faces = meshes["Road"]
        xyz = vertices[faces].astype(float)
        ground = xyz[np.max(np.abs(xyz[:,:,1]), axis=1) < ground_band]
        if not len(ground):
            continue
        surface = union_all(polygons(ground[:,:,[0,2]]))
        contacting = buildings.query(surface, predicate="intersects")
        overlap = surface.intersection(union_all(buildings.geometries[contacting])).area
        entries.append({"tile": relative, "ground_road_area_m2": surface.area,
                        "projected_footprint_overlap_m2": overlap})
    return {"ground_road_area_m2": sum(row["ground_road_area_m2"] for row in entries),
            "projected_footprint_overlap_m2": sum(row["projected_footprint_overlap_m2"] for row in entries),
            "tiles_with_overlap_over_one_m2": sum(row["projected_footprint_overlap_m2"] > 1 for row in entries),
            "tiles": sorted(entries, key=lambda row: row["projected_footprint_overlap_m2"], reverse=True)}


def route_overlap(route, buildings, length, width):
    coords = np.asarray(route["resampled_track_xyz_m"], dtype=float)
    if coords.ndim != 2 or coords.shape[1] != 3 or len(coords) < 2 or not np.isfinite(coords).all():
        raise ValueError("A route requires at least two finite three-dimensional poses.")
    center = coords[:,:2]
    steps = np.diff(center, axis=0)
    forward = np.concatenate([steps, steps[-1:]])
    magnitudes = np.linalg.norm(forward, axis=1)
    valid = np.flatnonzero(magnitudes > 1e-7)
    if not len(valid):
        raise ValueError("The route has no direction in the horizontal plane.")
    nearest_forward = valid[np.searchsorted(valid, np.arange(len(forward))).clip(max=len(valid)-1)]
    directions = forward[nearest_forward] / magnitudes[nearest_forward,None]
    lateral = np.column_stack((-directions[:,1], directions[:,0]))
    leading, side = directions * (length/2), lateral * (width/2)
    rectangles = polygons(np.stack([center+leading+side, center-leading+side,
                                   center-leading-side, center+leading-side], axis=1))
    overlaps, _ = buildings.query(rectangles, predicate="intersects")
    flagged = np.unique(overlaps)
    _, distances = buildings.query_nearest(points(center), return_distance=True, all_matches=False)
    return {"pose_count":len(coords), "overlap_samples":len(flagged),
            "min_center_to_footprint_m":float(distances.min()) if len(distances) else None,
            "overlap_xyz_m":coords[flagged].tolist()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--routes", type=Path, help="Optional output from audit-mapo-corridor.py.")
    parser.add_argument("--vehicle-length-m", type=float, default=4.7)
    parser.add_argument("--vehicle-width-m", type=float, default=1.92)
    parser.add_argument("--building-base-ceiling-m", type=float, default=2.5)
    parser.add_argument("--ground-road-band-m", type=float, default=.05)
    args = parser.parse_args()
    if not all(np.isfinite(value) and value > 0 for value in
               (args.vehicle_length_m, args.vehicle_width_m, args.building_base_ceiling_m, args.ground_road_band_m)):
        parser.error("The clearance dimensions must be positive and finite.")
    manifest = json.loads((args.district / "manifest.json").read_text())
    tiles = manifest["tiles"]
    buildings = footprint_index(args.district, tiles, args.building_base_ceiling_m)
    result = {"ground_road_band_m": args.ground_road_band_m,
              "building_base_ceiling_m": args.building_base_ceiling_m,
              **road_overlap(args.district, tiles, buildings, args.ground_road_band_m)}
    if args.routes:
        traces = json.loads(args.routes.read_text())["routes"]
        result["vehicle_box_dimensions_m"] = [args.vehicle_length_m, args.vehicle_width_m]
        result["routes"] = [route_overlap(row, buildings, args.vehicle_length_m, args.vehicle_width_m) for row in traces]
    write_json(args.report, result)
    print({key:value for key,value in result.items() if key!="tiles"})


if __name__ == "__main__":
    main()
