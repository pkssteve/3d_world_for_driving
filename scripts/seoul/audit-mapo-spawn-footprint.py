"""Check static vehicle spawn footprints on the first native lane of Mapo route fixtures."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
from shapely.geometry import Polygon

from _mapo_route_occupancy import INTERVAL_M, LANE_BUFFER_M, ground_footprint
from _output import write_json


MODEL3_CENTER = (.029218414798378944,-.000004843771421292331,.7358605265617371)
MODEL3_EXTENTS = (2.3958897590637207,1.081725001335144,.7438300251960754)
STARTS_M = (1.5,3.,5.)
CASE_OFFSETS = {"center":(0.,0.),"left_0_55_yaw_3":(-.55,-3.),"right_0_55_yaw_3":(.55,3.),
                "left_0_55_straight":(-.55,0.),"right_0_55_straight":(.55,0.),
                "left_0_40_yaw_3":(-.40,-3.),"right_0_40_yaw_3":(.40,3.)}


def waypoint(network, road, lane, length, distance):
    station = distance if lane < 0 else length-distance
    return network.get_waypoint_xodr(road,lane,station)


def entrance_ribbon(network, road, lane, length):
    cutoff = min(length-.001,max(STARTS_M)+4.)
    if cutoff <= .001:
        return None
    steps = ceil((cutoff-.001)/INTERVAL_M)
    left,right = [],[]
    for i in range(steps+1):
        distance = .001+(cutoff-.001)*i/steps
        wp = waypoint(network,road,lane,length,distance)
        if wp is None:
            return None
        center = wp.transform.location
        width = wp.lane_width*.5
        lateral = wp.transform.get_right_vector()
        left.append((center.x-width*lateral.x,center.y-width*lateral.y))
        right.append((center.x+width*lateral.x,center.y+width*lateral.y))
    polygon = Polygon(left+right[::-1])
    return polygon.buffer(LANE_BUFFER_M) if polygon.is_valid and not polygon.is_empty else None


def sample_cases(network, road, lane, length, box):
    ground = entrance_ribbon(network,road,lane,length) if length and lane else None
    results = {}
    for distance in STARTS_M:
        base = waypoint(network,road,lane,length,distance) if ground is not None and distance < length else None
        scenarios = {}
        for case,(lateral,yaw) in CASE_OFFSETS.items():
            area = None
            if base is not None:
                transform = base.transform
                center = transform.location + lateral*transform.get_right_vector()
                angles = transform.rotation
                pose = carla.Transform(center,carla.Rotation(pitch=angles.pitch,yaw=angles.yaw+yaw,roll=angles.roll))
                area = ground_footprint(pose,box).difference(ground).area
            scenarios[case] = {"outside_area_m2":area,"passed":area is not None and area <= 1.e-5}
        results[str(distance)] = scenarios
    return results


def audit(payload,catalog):
    network = carla.Map("MapoSpawnFootprint",payload.decode())
    lengths = {int(row.get("id")):float(row.get("length")) for row in ET.fromstring(payload).findall("road")}
    box = carla.BoundingBox(carla.Location(*MODEL3_CENTER),carla.Vector3D(*MODEL3_EXTENTS))
    entries = {}
    counts = Counter(tuple(row["road_lane_path"][0]) for row in catalog["lane_connected_routes"])
    for road,lane in sorted(counts):
        entries[road,lane] = {"road_lane":[road,lane],"lane_length_m":lengths.get(road),
            "route_pairs":counts[road,lane],"starts":sample_cases(network,road,lane,lengths.get(road),box)}
    results = {}
    for start in map(str,STARTS_M):
        results[start] = {case:{"distinct_entries_passing":sum(row["starts"][start][case]["passed"] for row in entries.values()),
            "route_pairs_passing":sum(row["route_pairs"] for row in entries.values() if row["starts"][start][case]["passed"])}
            for case in CASE_OFFSETS}
    return {"scope":"Static initial projected footprint on each isolated route's first lane. No vehicle controller or motion.",
            "fixture_sha256":sha256(payload).hexdigest(),"reference_vehicle":"CARLA Tesla Model 3 bounding box",
            "reference_vehicle_extents_m":MODEL3_EXTENTS,"reference_vehicle_box_center_m":MODEL3_CENTER,
            "centerline_station_m_from_first_lane_entry":STARTS_M,
            "test_lateral_offsets_m_and_heading_offsets_deg":CASE_OFFSETS,
            "lane_sample_interval_max_m":INTERVAL_M,"lane_edge_buffer_m":LANE_BUFFER_M,
            "distinct_entries":len(entries),"route_pairs":sum(counts.values()),"results":results,
            "entrance_footprints":list(entries.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture","catalog","output"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    payload = args.fixture.read_bytes()
    if args.fixture.suffix == ".gz":
        payload = gzip.decompress(payload)
    catalog = args.catalog.read_bytes()
    report = audit(payload,json.loads(catalog))
    report["catalog_sha256"] = sha256(catalog).hexdigest()
    write_json(args.output,report)
    print(f"Checked {report['distinct_entries']} entrance lanes for {report['route_pairs']} route pairs.")


if __name__ == "__main__":
    main()
