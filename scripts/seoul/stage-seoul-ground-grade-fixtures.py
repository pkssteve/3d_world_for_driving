"""Stage and validate isolated CARLA road grades from the Seoul FABDEM reference."""

import argparse
from hashlib import sha256
import json
from math import hypot, radians, tan
from pathlib import Path
import runpy
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import numpy as np

from _output import write_json


HERE = Path(__file__).resolve().parent
SOURCES = {
    "fabdem_doi": "https://doi.org/10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn",
    "fabdem_license": "CC BY-NC-SA 4.0",
}


def source_ways(archive_path, targets):
    selected = {}
    with ZipFile(archive_path) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            row = json.loads(raw)
            if row["id"] in targets:
                selected[row["id"]] = row
                if selected.keys() == targets:
                    break
    if selected.keys() != targets:
        raise ValueError("A verified OSM fixture source is absent from the road graph.")
    return selected


def sample_centers(source, spacing):
    xy = np.array(source["xy_m"], dtype=float)
    distances = np.r_[0., np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))]
    stations = np.linspace(0., distances[-1], max(2, int(np.ceil(distances[-1] / spacing)) + 1))
    return np.column_stack([np.interp(stations, distances, xy[:, axis]) for axis in (0, 1)])


def bilinear_at(raster, xy):
    from osgeo import gdal

    inverse = gdal.InvGeoTransform(raster.GetGeoTransform())
    col, row = [inverse[i] + xy @ np.array(inverse[i + 1:i + 3]) - .5 for i in (0, 3)]
    left, top = np.floor(col).astype(int), np.floor(row).astype(int)
    grid = raster.ReadAsArray()
    valid = (left >= 0) & (top >= 0) & (left + 1 < grid.shape[1]) & (top + 1 < grid.shape[0])
    output = np.full(len(xy), np.nan)
    ids = np.flatnonzero(valid)
    nodata = raster.GetRasterBand(1).GetNoDataValue()
    for i in ids:
        cells = grid[top[i]:top[i] + 2, left[i]:left[i] + 2]
        if not np.all(np.isfinite(cells) & (cells != nodata)):
            continue
        east, south = col[i] - left[i], row[i] - top[i]
        output[i] = np.array([1. - south, south]) @ cells @ np.array([1. - east, east])
    return output


def fit_grade(samples, terrain):
    begin, finish = samples[0], samples[-1]
    axis = finish - begin
    length = np.linalg.norm(axis)
    if length < 30.:
        return None
    axis = axis / length
    distances = (samples - begin) @ axis
    finite = np.isfinite(terrain)
    if finite.sum() < 4:
        return None
    x, z = distances[finite], terrain[finite]
    delta = x[None, :] - x[:, None]
    rise = z[None, :] - z[:, None]
    long_pairs = delta >= 30.
    if not np.any(long_pairs):
        return None
    grade = float(np.median(rise[long_pairs] / delta[long_pairs]))
    level = float(np.median(z - grade * x))
    mae_flat = float(np.mean(np.abs(z - np.median(z))))
    mae_grade = float(np.mean(np.abs(z - (level + grade * x))))
    return axis, begin, {
        "valid_samples": int(finite.sum()), "samples": len(samples), "projected_grade_percent": grade * 100,
        "reference_height_at_origin_m": level, "flat_fit_mae_m": mae_flat, "grade_fit_mae_m": mae_grade,
    }


def blocked_reference_errors(samples, terrain):
    indices = np.flatnonzero(np.isfinite(terrain))
    if len(indices) < 6:
        return None
    flat_errors, grade_errors = [], []
    for held_out in np.array_split(indices, len(indices) // 2):
        training = terrain.copy()
        training[held_out] = np.nan
        result = fit_grade(samples, training)
        if result is None:
            return None
        axis, origin, stats = result
        estimated = (stats["reference_height_at_origin_m"]
                     + ((samples[held_out] - origin) @ axis) * stats["projected_grade_percent"] / 100.)
        flat_errors.extend(np.abs(terrain[held_out] - np.nanmedian(training)))
        grade_errors.extend(np.abs(terrain[held_out] - estimated))
    return {"evaluated_cells": len(indices), "flat_mae_m": float(np.mean(flat_errors)),
            "grade_mae_m": float(np.mean(grade_errors))}


def reference_xy(road, stations):
    geometries = road.findall("./planView/geometry")
    starts = np.array([float(row.get("s")) for row in geometries])
    output = []
    for station in stations:
        geom = geometries[max(0, np.searchsorted(starts, station, side="right") - 1)]
        origin = np.array([float(geom.get("x")), float(geom.get("y"))])
        heading = float(geom.get("hdg"))
        along = station - float(geom.get("s"))
        primitive = geom[0]
        if primitive.tag == "line":
            local = np.array([along, 0.])
        elif primitive.tag == "paramPoly3":
            parameter = along / float(geom.get("length")) if primitive.get("pRange") == "normalized" else along
            local = np.array([np.polyval([float(primitive.get(f"{k}{axis}")) for k in "dcba"], parameter)
                              for axis in ("U", "V")])
        else:
            raise ValueError(f"Unsupported experimental plan-view primitive: {primitive.tag}")
        c, s = np.cos(heading), np.sin(heading)
        output.append(origin + np.array([[c, -s], [s, c]]) @ local)
    return np.array(output)


def add_profile(road, axis, origin, grade):
    length = float(road.get("length"))
    stations = np.linspace(0., length, max(3, int(np.ceil(length / 5.)) + 1))
    z = ((reference_xy(road, stations) - origin) @ axis) * grade
    slope = np.gradient(z, stations)
    profile = road.find("elevationProfile")
    if profile is None:
        profile = ET.SubElement(road, "elevationProfile")
    profile.clear()
    for i, (s, end) in enumerate(zip(stations[:-1], stations[1:], strict=True)):
        width = end - s
        chord = (z[i+1] - z[i]) / width
        a, b = z[i], slope[i]
        c = (3 * chord - 2 * b - slope[i+1]) / width
        d = (b + slope[i+1] - 2 * chord) / width**2
        ET.SubElement(profile, "elevation", {k: f"{v:.12f}" for k, v in zip("sabcd", (s, a, b, c, d), strict=True)})
    return {"road_id": int(road.get("id")), "length_m": length,
            "z_min_m": float(z.min()), "z_max_m": float(z.max())}


def stage(args):
    from osgeo import gdal

    gdal.UseExceptions()
    report = json.loads(args.static.read_text())
    targets = {row["osm_way"] for row in report["cases"] if row.get("fixture")}
    ways = source_ways(args.graph, targets)
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    with gdal.Open(str(args.terrain)) as raster:
        for case in report["cases"]:
            if not case.get("fixture"):
                continue
            source = ways[case["osm_way"]]
            tags = source["tags"]
            row = {"districts": case["districts"], "osm_way": case["osm_way"], "base_fixture": case["fixture"]}
            rows.append(row)
            if tags.get("bridge") not in (None, "no") or tags.get("tunnel") not in (None, "no"):
                row["status"] = "retained_bridge_or_tunnel_profile"
                continue
            samples = sample_centers(source, 30.)
            terrain = bilinear_at(raster, samples)
            fit = fit_grade(samples, terrain)
            if fit is None:
                row["status"] = "insufficient_ground_reference"
                continue
            axis, origin, stats = fit
            row["fit"] = stats
            row["held_out_reference_blocks"] = blocked_reference_errors(samples, terrain)
            if stats["grade_fit_mae_m"] >= stats["flat_fit_mae_m"]:
                row["status"] = "constant_height_fit_is_closer"
                continue
            root = ET.parse(args.static.parent / case["fixture"])
            grade = stats["projected_grade_percent"] / 100
            row["roads"] = [add_profile(road, axis, origin, grade) for road in root.getroot().findall("road")]
            name = f"grade-{source['id']}.xodr"
            target = args.output / name
            root.write(target, encoding="utf-8", xml_declaration=True)
            row.update(status="staged_ground_grade_candidate", candidate=name,
                       sha256=sha256(target.read_bytes()).hexdigest())
    write_json(args.output / "staging.json", {
        **SOURCES, "cases": rows, "terrain": str(args.terrain),
        "scope": "Research fixture grades estimated from a 30 m ground elevation reference. "
                 "Source OpenDRIVE, bridge and tunnel elevations are retained separately.",
    })


def elevation_seams(road):
    parts = [[float(node.get(k)) for k in "sabcd"] for node in road.findall("./elevationProfile/elevation")]
    height_jump = slope_jump = 0.
    for first, second in zip(parts, parts[1:]):
        s, a, b, c, d = first
        offset = second[0] - s
        height_jump = max(height_jump, abs(a + offset * (b + offset * (c + offset * d)) - second[1]))
        slope_jump = max(slope_jump, abs(b + offset * (2 * c + 3 * offset * d) - second[2]))
    return height_jump, slope_jump


def verify(args):
    import carla

    old = {row["osm_way"]: row for row in json.loads(args.static.read_text())["cases"] if row.get("fixture")}
    staged = json.loads((args.output / "staging.json").read_text())["cases"]
    cases = [row for row in staged if row["status"] == "staged_ground_grade_candidate"]
    ways = source_ways(args.graph, {row["osm_way"] for row in cases})
    checks = runpy.run_path(str(HERE / "verify-seoul-district-links.py"))
    shapes = checks["districts"](args.verify_boundaries)
    results = []
    for case in cases:
        way = case["osm_way"]
        baseline = (args.static.parent / case["base_fixture"]).read_text()
        candidate = (args.output / case["candidate"]).read_bytes()
        if sha256(candidate).hexdigest() != case["sha256"]:
            raise ValueError(f"Staged candidate checksum mismatched for way {way}")
        maps = [carla.Map(name, document) for name, document in
                (("Flat", baseline), ("Grade", candidate.decode("utf-8")))]
        topology = [{(a.road_id, a.lane_id, b.road_id, b.lane_id) for a, b in world.get_topology()}
                    for world in maps]
        roots = [ET.fromstring(document) for document in (baseline, candidate)]
        roads = roots[1].findall("road")
        seams = np.array([elevation_seams(road) for road in roads])
        sampled, missing = 0, 0
        xy_delta, z_change, grade = 0., 0., 0.
        for road in roads:
            road_id, length = int(road.get("id")), float(road.get("length"))
            stations = np.linspace(.1, length - .1, int(np.ceil(length / 5.)) + 1)
            for lane_id in {int(lane.get("id")) for lane in road.findall(".//lane[@type='driving']")}:
                for s in stations:
                    a, b = (world.get_waypoint_xodr(road_id, lane_id, float(s)) for world in maps)
                    if (a is None) != (b is None):
                        missing += 1
                    if a is None or b is None:
                        continue
                    sampled += 1
                    p, q = a.transform.location, b.transform.location
                    xy_delta = max(xy_delta, hypot(p.x - q.x, p.y - q.y))
                    z_change = max(z_change, abs(p.z - q.z))
                    grade = max(grade, abs(tan(radians(b.transform.rotation.pitch))) * 100)
        for root in roots:
            for road in root.findall("road"):
                profile = road.find("elevationProfile")
                if profile is not None:
                    road.remove(profile)
        geometry_unchanged = ET.tostring(roots[0]) == ET.tostring(roots[1])
        wanted = set(old[way]["directions"])
        directions = checks["route_crossing"](maps[1], ways[way], shapes, case["districts"])
        results.append({
            "districts": case["districts"], "osm_way": way, "sampled_waypoints": sampled,
            "unmatched_waypoints": missing, "max_xy_change_m": xy_delta, "max_z_change_m": z_change,
            "max_waypoint_grade_percent": grade, "max_height_seam_m": float(seams[:, 0].max()),
            "max_slope_seam": float(seams[:, 1].max()), "topology_unchanged": topology[0] == topology[1],
            "non_elevation_xml_unchanged": geometry_unchanged,
            "baseline_origins": sorted(wanted), "candidate_origins": sorted(directions),
            "static_validation_pass": bool(sampled and not missing and xy_delta < .01 and z_change > 0
                                           and np.max(seams) < 1e-6 and geometry_unchanged
                                           and topology[0] == topology[1] and wanted <= directions.keys()),
        })
    write_json(args.output / "static-verification.json", {"cases": results, "scope": "CARLA offline map API"})
    return 0 if results and all(row["static_validation_pass"] for row in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static", type=Path, required=True)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--terrain", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-boundaries", type=Path, help="Verify an already staged directory in CARLA.")
    args = parser.parse_args()
    if args.verify_boundaries:
        return verify(args)
    if args.terrain is None:
        parser.error("--terrain is required when staging new profiles")
    stage(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
