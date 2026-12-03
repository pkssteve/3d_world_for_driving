"""Build a matched ascent/descent fixture from a fully supported Mapo-gu road."""

import argparse
from hashlib import sha256
from math import ceil
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import carla
import numpy as np

from _opendrive_io import opendrive_elements
from _output import write_json


def isolate_road(source, road_id):
    elements = opendrive_elements(source)
    next(elements)
    header = next(elements)
    road = next((item for item in elements if item.tag == "road" and item.get("id") == str(road_id)), None)
    if header.tag != "header" or road is None or road.get("junction") != "-1":
        raise ValueError("Choose an existing regular road and a georeferenced OpenDRIVE file.")
    for tag in ("link", "signals"):
        if (child := road.find(tag)) is not None:
            road.remove(child)
    sections = road.findall("lanes/laneSection")
    for section, direction in ((sections[0], "predecessor"), (sections[-1], "successor")):
        for link in section.findall("*/lane/link"):
            if (item := link.find(direction)) is not None:
                link.remove(item)
    root = ET.Element("OpenDRIVE")
    root.extend((header, road))
    return root, float(road.get("length"))


def positions(payload, road_id, lane_id, stations):
    network = carla.Map("MapoGradeFixture", payload.decode())
    result = []
    for station in stations:
        waypoint = network.get_waypoint_xodr(road_id, lane_id, float(station))
        if waypoint is None or waypoint.lane_type != carla.LaneType.Driving:
            raise ValueError("Choose a driving lane available along the whole road.")
        location = waypoint.transform.location
        result.append((location.x, location.y, location.z))
    return np.asarray(result)


def make_grade_pair(source, road_id, lane_id, older, newer, output):
    root, length = isolate_road(source, road_id)
    stations = np.linspace(.002, length - .002, ceil(length / 2) + 1)
    baseline = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    original = positions(baseline, road_id, lane_id, stations)
    audit = run_path(str(Path(__file__).with_name("audit-mapo-road-grades.py")))
    grids = [audit["height_lookup"](path) for path in (older, newer)]
    heights = np.array([[grid((x, -y)) for x, y, _ in original] for grid in grids])
    if not np.isfinite(heights).all():
        raise ValueError("Both terrain editions must cover all lane stations for the fixture.")
    slope, intercept = np.polyfit(stations, heights.mean(axis=0), 1)
    drive_direction = -1 if lane_id > 0 else 1
    residual = heights.mean(axis=0) - (slope * stations + intercept)

    variants = {"original": baseline}
    report = {"road_id": road_id, "lane_id": lane_id, "source_length_m": length,
              "native_baseline_elevation_end_minus_start_m": float(original[-1, 2] - original[0, 2]),
              "estimated_grade_percent_from_mean_ground_editions": float(slope * drive_direction * 100),
              "terrain_interedition_p95_difference_m": float(np.quantile(np.abs(heights[1] - heights[0]), .95)),
              "source_ground_profile_fit_rmse_m": float(np.sqrt(np.mean(residual**2))),
              "variants": {}}
    for name, drive_gradient in (("ascent", abs(slope)), ("descent", -abs(slope))):
        gradient = drive_gradient * drive_direction
        changed = ET.fromstring(baseline)
        road = changed.find("road")
        profile = road.find("elevationProfile")
        if profile is None:
            profile = ET.Element("elevationProfile")
            road.insert(list(road).index(road.find("planView")) + 1, profile)
        first = profile.find("elevation")
        start_height = float(first.get("a")) if first is not None else 0.
        for row in list(profile):
            profile.remove(row)
        ET.SubElement(profile, "elevation", s="0", a=f"{start_height:.8f}", b=f"{gradient:.12f}", c="0", d="0")
        payload = ET.tostring(changed, encoding="utf-8", xml_declaration=True)
        xyz = positions(payload, road_id, lane_id, stations)
        difference_xy = np.linalg.norm(xyz[:, :2] - original[:, :2], axis=1)
        grade = np.diff(xyz[:, 2]) / np.diff(stations)
        if float(difference_xy.max()) >= .00005 or np.max(np.abs(grade - gradient)) >= .00005:
            raise ValueError("The derived native geometry did not preserve XY or the requested grade.")
        variants[name] = payload
        drive_grade = drive_direction * grade
        report["variants"][name] = {"sha256": sha256(payload).hexdigest(), "native_verified_samples": len(stations),
                                    "input_grade_percent": float(drive_gradient * 100),
                                    "native_grade_range_percent": [float(drive_grade.min()*100), float(drive_grade.max()*100)],
                                    "max_xy_drift_vs_baseline_m": float(difference_xy.max()),
                                    "native_elevation_gain_m": float(drive_direction * (xyz[-1, 2] - xyz[0, 2]))}

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        written = Path(temporary) / "fixtures"
        written.mkdir()
        for name, payload in variants.items():
            (written / f"Road{road_id}-{name}.xodr").write_bytes(payload)
        write_json(written / "grade-variant-audit.json", report)
        written.rename(output)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opendrive", "older", "newer", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--road-id", type=int, required=True)
    parser.add_argument("--lane-id", type=int, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new folder for the derived fixtures.")
    result = make_grade_pair(args.opendrive, args.road_id, args.lane_id, args.older, args.newer, args.output)
    print(f"Verified ±{abs(result['estimated_grade_percent_from_mean_ground_editions']):.3f}% test road grades.")


if __name__ == "__main__":
    main()
