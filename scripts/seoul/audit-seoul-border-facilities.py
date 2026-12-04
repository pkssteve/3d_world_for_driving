"""Compare successfully driven CARLA boundary routes with Seoul traffic facility points."""

import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from shapely import STRtree, points
from shapely.geometry import LineString

from _district_geo import PROJECTION
from _output import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-report", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, action="append", required=True)
    parser.add_argument("--facilities", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--radius", type=float, default=20.)
    args = parser.parse_args()
    if args.radius <= 0:
        parser.error("--radius must be positive")
    index = {row["osm_way"]: row for row in json.loads(args.static_report.read_text())["cases"]}
    with ZipFile(args.facilities) as archive:
        source = json.loads(archive.read("facility-locations.json"))
    if source["projection"] != PROJECTION:
        raise ValueError("Facility points do not use the common Seoul projection.")
    layers = {}
    for kind, rows in source["municipal_facilities"].items():
        xy = points([(row["x"], row["y"]) for row in rows])
        layers[kind] = (rows, xy, STRtree(xy))
    audited = {}
    for path in args.runtime:
        for case in json.loads(path.read_text())["cases"]:
            way = case["osm_way"]
            fixture = ET.parse(args.static_report.parent / index[way]["fixture"])
            signals = sum(node.get("dynamic") == "yes" for node in fixture.findall(".//signal"))
            for origin, measured in case["directions"].items():
                if not measured["passed"]:
                    continue
                key = (way, origin)
                if key in audited:
                    raise ValueError(f"Multiple successful runs selected for {key}.")
                route = LineString([(x, -y) for x, y, _ in (row["xyz_m"] for row in measured["samples"])])
                nearby = {}
                for kind, (facilities, xy, tree) in layers.items():
                    indices = tree.query(route, predicate="dwithin", distance=args.radius)
                    nearby[kind] = sorted(
                        ({"id": facilities[i]["id"], "distance_m": round(route.distance(xy[i]), 3)} for i in indices),
                        key=lambda row: (row["distance_m"], row["id"]),
                    )
                audited[key] = {"osm_way": way, "origin": origin, "target": measured["target"],
                                "distance_driven_m": measured["distance_driven_m"],
                                "fixture_dynamic_signals": signals, "nearby_facilities": nearby}
    write_json(args.output, {
        "projection": PROJECTION, "radius_m": args.radius, "routes": list(audited.values()),
        "scope": "Survey facilities near sampled vehicle paths in XY. Proximity does not bind a signal to the driven lane.",
    })


if __name__ == "__main__":
    main()
