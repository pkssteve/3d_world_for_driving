"""Find above-ground road corridors supported by two terrain reference grids."""

import argparse
import gzip
from math import ceil, floor
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString

from _district_geo import PROJECTION, local_boundary
from _output import write_json


ROAD_TYPES = {"primary", "secondary", "tertiary", "residential", "unclassified"}
MINIMUM_LENGTH_M = 140.
STATION_SPACING_M = 10.


def osm_items(source):
    opener = gzip.open if source.suffix == ".gz" else open
    with opener(source, "rb") as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        _, root = next(events)
        level = 1
        for event, element in events:
            if event == "start":
                level += 1
                continue
            if level == 2:
                yield element
                root.remove(element)
            level -= 1


def road_ways(source):
    road_refs = {}
    for element in osm_items(source):
        if element.tag != "way":
            continue
        tags = {node.get("k"): node.get("v") for node in element.findall("tag")}
        if (tags.get("highway") not in ROAD_TYPES or tags.get("layer", "0") != "0"
                or any(tags.get(field, "no") != "no" for field in ("bridge", "tunnel", "covered"))):
            continue
        refs = [node.get("ref") for node in element.findall("nd")]
        if len(refs) >= 2:
            road_refs[element.get("id")] = (refs, tags)
    needed = {ref for refs, _ in road_refs.values() for ref in refs}
    coordinates = {}
    project = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    for node in osm_items(source):
        if node.tag != "node":
            break
        identity = node.get("id")
        if identity in needed:
            coordinates[identity] = project.transform(float(node.get("lon")), float(node.get("lat")))
    for identity, (refs, tags) in road_refs.items():
        if all(ref in coordinates for ref in refs):
            yield identity, tags, LineString([coordinates[ref] for ref in refs])


def height_lookup(path):
    with np.load(path, allow_pickle=False) as data:
        if data["projection"].item() != PROJECTION:
            raise ValueError("The terrain grid does not use the Mapo-gu metric projection.")
        elevations = data["elevation_m"][::-1]
        east, north = data["x_east_m"], data["y_north_m"][::-1]
    dx, dy = east[1] - east[0], north[1] - north[0]

    def sample(point):
        x, y = (point[0] - east[0]) / dx, (point[1] - north[0]) / dy
        if not (0 <= x < len(east) - 1 and 0 <= y < len(north) - 1):
            return np.nan
        col, row = floor(x), floor(y)
        u, v = x - col, y - row
        corners = elevations[row:row + 2, col:col + 2]
        if not np.all(np.isfinite(corners)):
            return np.nan
        return float((corners @ np.array([1 - u, u])) @ np.array([1 - v, v]))

    return sample


def supported_segments(road, lookup):
    stations = np.linspace(0., road.length, ceil(road.length / STATION_SPACING_M) + 1)
    points = np.asarray([road.interpolate(float(s)).coords[0] for s in stations])
    tangent = np.diff(points, axis=0, prepend=points[:1])
    tangent[0] = tangent[1]
    norms = np.linalg.norm(tangent, axis=1)
    if np.any(norms == 0):
        return
    normal = np.stack([-tangent[:, 1], tangent[:, 0]], axis=1) / norms[:, None]
    elevations = np.asarray([[lookup(point) for point in points + shift * normal] for shift in (-5., 0., 5.)])
    supported = np.all(np.isfinite(elevations), axis=0)
    breaks = np.flatnonzero(np.diff(np.r_[False, supported, False]))
    for a, b in zip(breaks[::2], breaks[1::2], strict=True):
        if stations[b-1] - stations[a] < MINIMUM_LENGTH_M:
            continue
        local = stations[a:b] - stations[a]
        profile = elevations[:, a:b]
        slope, intercept = np.polyfit(local, profile.T, 1)
        center = profile[1]
        gain = center[-1] - center[0]
        residual = ((center - (intercept[1] + slope[1] * local))**2).sum()
        r2 = 1 - residual / max(1.e-9, ((center - center.mean())**2).sum())
        if abs(gain) >= 8. and abs(slope[1]) >= .03 and r2 >= .8 and np.ptp(slope) <= .018:
            yield local, points[a:b], center, gain, slope[1], r2


def audit(source, boundary, older, newer):
    district = local_boundary(boundary)
    previous, current = height_lookup(older), height_lookup(newer)
    inverse = Transformer.from_crs(PROJECTION, 4326, always_xy=True)
    considered = supported = nominal = 0
    accepted = []
    for identity, tags, road in road_ways(source):
        if road.length < MINIMUM_LENGTH_M or not district.intersects(road):
            continue
        considered += 1
        for stations, points, current_heights, gain, slope, r2 in supported_segments(road, current):
            supported += 1
            if abs(slope) > .12 or any(tags.get(tag) in ("no", "private") for tag in ("access", "motor_vehicle")):
                continue
            nominal += 1
            previous_heights = np.asarray([previous(point) for point in points])
            if not np.all(np.isfinite(previous_heights)):
                continue
            pair = np.stack([previous_heights, current_heights])
            left, right = np.triu_indices(len(stations), k=1)
            grades = 100 * np.median((pair[:, right] - pair[:, left]) / (stations[right] - stations[left]), axis=1)
            difference = abs(float(grades[1] - grades[0]))
            error95 = float(np.quantile(np.abs(pair[1] - pair[0]), .95))
            if difference > .6 or error95 > 2.:
                continue
            accepted.append({"name": tags.get("name"), "osm_way_id": identity, "highway": tags["highway"],
                             "length_m": float(stations[-1]), "station_m": stations.tolist(),
                             "start_wgs84": inverse.transform(*points[0]), "finish_wgs84": inverse.transform(*points[-1]),
                             "dem_elevation_by_edition_m": pair.tolist(), "grade_percent_each_edition": grades.tolist(),
                             "grade_agreement_percentage_points": difference, "profile_error_p95_m": error95,
                             "grade_center_fit_r2": float(r2), "newest_elevation_gain_m": float(gain)})
    accepted.sort(key=lambda row: (row["name"] is None, -row["length_m"], row["profile_error_p95_m"]))
    return {"scope": "Road-adjacent ground reference profiles supported by two editions.",
            "first_pass_segments": [considered, supported],
            "segments_with_nominal_grade_below_12_percent_and_driving_access": nominal,
            "fully_supported_consistent_segments": len(accepted), "segments": accepted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("osm", "boundary", "older", "newer", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    report = audit(args.osm, args.boundary, args.older, args.newer)
    write_json(args.report, report)
    print(f"Found {report['fully_supported_consistent_segments']} supported road-grade reference profiles.")


if __name__ == "__main__":
    main()
