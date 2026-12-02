"""Measure how closely the visible driving surfaces match CARLA lane samples."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import carla
import numpy as np
from shapely import STRtree, points, polygons
from shapely.prepared import prep

from _district_geo import local_boundary
from _output import write_json
from _tile_mesh import read_glb


def road_heights(vertices, indices, samples):
    faces = vertices[indices].astype(float)
    # GLB stores east, up, south. Use east and south for the horizontal test.
    xy = faces[:, :, [0, 2]]
    index = STRtree(polygons(xy))
    query_indices, face_indices = index.query(points(samples[:, [0, 1]]), predicate="intersects")
    best = np.full(len(samples), np.inf)
    if not len(query_indices):
        return best
    a, b, c = (xy[face_indices, vertex] for vertex in range(3))
    d = b-a
    e = c-a
    displacement = samples[query_indices, :2]-a
    determinant = d[:,0]*e[:,1]-d[:,1]*e[:,0]
    u = (displacement[:,0]*e[:,1]-displacement[:,1]*e[:,0])/determinant
    v = (d[:,0]*displacement[:,1]-d[:,1]*displacement[:,0])/determinant
    heights = faces[face_indices, :, 1]
    height = heights[:,0]+u*(heights[:,1]-heights[:,0])+v*(heights[:,2]-heights[:,0])
    np.minimum.at(best, query_indices, abs(height-samples[query_indices, 2]))
    return best


def audit(district, boundary, spacing):
    info = json.loads((district/"manifest.json").read_text())
    tile_size = info["tile_size_m"]
    coverage = prep(boundary)
    road = carla.Map(info["map"], (district/info["opendrive"]).read_text())
    locations = defaultdict(list)
    for waypoint in road.generate_waypoints(spacing):
        p = waypoint.transform.location
        if coverage.covers(points(p.x,-p.y)):
            locations[(int(p.x//tile_size),int(-p.y//tile_size))].append((p.x,p.y,p.z))
    samples = sum(map(len,locations.values()))
    if not samples:
        raise ValueError("No driving waypoints inside the map extent.")
    by_tile = {}
    all_errors = []
    for (i,j), rows in sorted(locations.items()):
        path = district/"tiles"/f"tile_{i}_{j}.glb"
        errors = np.full(len(rows), np.inf)
        if path.is_file() and (mesh := read_glb(path).get("Road")):
            errors = road_heights(*mesh, np.array(rows))
        visible = np.isfinite(errors)
        by_tile[f"{i}_{j}"] = {"count":len(rows),"misses":int((~visible).sum()),
                              "height_error_over_25cm":int((visible & (errors>.25)).sum())}
        all_errors.append(errors)
    errors = np.concatenate(all_errors)
    visible = np.isfinite(errors)
    return {"spacing_m":spacing,"centerline_samples_in_district":samples,"samples_on_a_road_surface":int(visible.sum()),
            "road_surface_misses":int((~visible).sum()),"height_error_over_25cm":int((visible & (errors>.25)).sum()),
            "height_error_95th_m":float(np.percentile(errors[visible],95)) if visible.any() else None,
            "tiles":by_tile}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district",type=Path,required=True)
    parser.add_argument("--boundary",type=Path,required=True)
    parser.add_argument("--window",type=Path,help="Optional GeoJSON test window used for this build.")
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--spacing-m",type=float,default=5.)
    args=parser.parse_args()
    if not .5 <= args.spacing_m <= 20.:
        parser.error("Use a sampling step between 0.5 and 20 meters.")
    statistics = audit(args.district, local_boundary(args.boundary,args.window), args.spacing_m)
    write_json(args.report, statistics)
    print({key:value for key,value in statistics.items() if key!="tiles"})


if __name__ == "__main__":
    main()
