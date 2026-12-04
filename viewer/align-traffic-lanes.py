"""Refine nominal car routes between pairs of surveyed lane markings."""

import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import runpy

import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point

HERE = Path(__file__).resolve().parent
MARKINGS = runpy.run_path(str(HERE / "build-road-paint.py"))
ROUTES = MARKINGS["PAVE"]


def vector_along(line, station, reach):
    a = np.array(line.interpolate(max(0., station - reach)).coords[0])
    b = np.array(line.interpolate(min(line.length, station + reach)).coords[0])
    out = b - a
    length = np.linalg.norm(out)
    return out / max(.001, length)


def measured_offset(xy, tangent, normal, tree):
    across = LineString([xy - normal * 3.65, xy + normal * 3.65])
    side_a, side_b = -np.inf, np.inf
    for index in tree.query(across, predicate="intersects"):
        trace = tree.geometries[index]
        hit = across.intersection(trace)
        if hit.geom_type != "Point":
            continue
        alignment = abs(vector_along(trace, trace.project(hit), 1.6) @ tangent)
        if alignment < .96:
            continue
        shift = (np.array(hit.coords[0]) - xy) @ normal
        if shift < -.4:
            side_a = max(side_a, shift)
        elif shift > .4:
            side_b = min(side_b, shift)
    if 2.4 <= side_b - side_a <= 4.25 and abs(side_a + side_b) <= 2.35:
        return (side_a + side_b) / 2
    return np.nan


def curve_between_marks(path, tree):
    line = LineString([(x, -z) for x, z in path])
    old_stations = np.linspace(0., line.length, int(line.length / 1.8) + 1)
    positions = np.array([line.interpolate(at).coords[0] for at in old_stations])
    offsets = np.full(len(positions) - 1, np.nan)
    normals = np.zeros_like(positions[:-1])
    for i, at in enumerate(old_stations[:-1]):
        if at < 4. or at > line.length - 4.:
            continue
        approach = vector_along(line, at - 1.7, 1.2)
        departure = vector_along(line, at + 1.7, 1.2)
        if approach @ departure < .98:
            continue
        tangent = vector_along(line, at, 1.7)
        normal = tangent[::-1] * [1., -1.]
        offsets[i] = measured_offset(positions[i], tangent, normal, tree)
        normals[i] = normal
    # An isolated survey hit is not enough to pull a vehicle off its lane.
    reliable = np.isfinite(offsets)
    strong = reliable & np.roll(reliable, 1) & np.roll(reliable, -1)
    if np.count_nonzero(strong) < 5:
        return None
    offsets = np.where(strong, offsets, 0.)
    smoothing = np.array([1, 2, 3, 4, 3, 2, 1]) / 16
    adapted = sum(weight * np.roll(offsets, index - 3) for index, weight in enumerate(smoothing))
    adjusted = positions[:-1] + adapted[:, None] * normals
    adjusted = np.vstack([adjusted, adjusted[0]])
    # Include original vertices near the loop seam and at every sharp turn.
    old_vertices = np.array([line.project(Point(v)) for v in list(line.coords)[:-1]])
    restore = np.abs(np.interp(old_vertices, old_stations, np.r_[adapted, adapted[0]])) < .03
    original = np.asarray(line.coords)[:-1][restore]
    ordered_stations = np.r_[old_stations, old_vertices[restore]]
    order = np.argsort(ordered_stations, kind="stable")
    samples = np.vstack([adjusted, original])[order]
    sorted_stations = ordered_stations[order]
    keep = np.r_[True, np.linalg.norm(np.diff(samples, axis=0), axis=1) > .008]
    candidate = LineString(samples[keep])
    if not candidate.is_ring or abs(candidate.length - line.length) > 5.:
        return None
    new_stations = np.r_[0, np.cumsum(np.linalg.norm(np.diff(samples[keep], axis=0), axis=1))]
    correction = np.abs(offsets[strong])
    return candidate, sorted_stations[keep], new_stations, correction, float(np.max(np.abs(adapted)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "traffic", "survey", "output", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    districts = ROUTES["SURVEY"]["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    tree, _, _ = MARKINGS["paint_source"](args.survey, union_all(list(districts.values())), manifest["projection"])
    sites = json.loads(args.traffic.read_text())
    counts = Counter()
    offset_peak = 0.
    with ExitStack() as stack:
        tiles = ROUTES["SurfaceTiles"](args.world, stack)
        for site in sites:
            center = Point(site["center"][0], -site["center"][1])
            surfaces = None
            for route in site["vehicleRoutes"]:
                if route["maneuver"] == "uturn":
                    continue
                counts["routes_checked"] += 1
                fit = curve_between_marks(route["path"], tree)
                if fit is None:
                    continue
                lane, before, after, samples, peak = fit
                if surfaces is None:
                    surfaces = tiles.around(center, 415.)
                    surface = surfaces["Road"].buffer(.08)
                    obstacles = union_all([surfaces[name] for name in ("Buildings", "Water", "Rail")])
                if not ROUTES["supported_road"](surface, lane, obstacles):
                    counts["original_paths_retained"] += 1
                    continue
                counts["survey_adjusted_routes"] += 1
                counts["survey_paired_samples"] += len(samples)
                offset_peak = max(offset_peak, peak)
                route["path"] = ROUTES["pack_line"](lane)
                for gate in route["gates"]:
                    for field in ("stop", "clear"):
                        gate[field] = round(float(np.interp(gate[field], before, after)), 2)
    result = {**counts, "maximum_lateral_adjustment_m": round(offset_peak, 3), "sample_spacing_m_approx": 1.8}
    print(json.dumps(result), flush=True)
    args.output.write_text(json.dumps(sites, ensure_ascii=False, separators=(",", ":")) + "\n")
    args.report.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
