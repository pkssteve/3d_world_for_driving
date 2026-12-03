"""Sample original straight lane connections for audited Seoul C-ITS junctions."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import carla

from _output import write_json


def observe_connection(network, roads, incoming, connector, outgoing, link, max_angle):
    from_lane, internal_lane = (int(link.get(key)) for key in ("from", "to"))
    lane = roads[connector].find(f"lanes/laneSection/right/lane[@id='{internal_lane}']/link/successor")
    if from_lane >= 0 or internal_lane >= 0 or lane is None:
        return None
    outgoing_lane = int(lane.get("id"))
    lengths = {key: float(roads[key].get("length")) for key in (incoming, connector, outgoing)}
    positions = ((incoming, from_lane, max(.001, lengths[incoming] - .2)),
                 (connector, internal_lane, lengths[connector] / 2.),
                 (outgoing, outgoing_lane, min(lengths[outgoing] / 2., .2)))
    samples = [network.get_waypoint_xodr(road, lane_id, s) for road, lane_id, s in positions]
    if outgoing_lane >= 0 or any(wp is None or wp.lane_type != carla.LaneType.Driving for wp in samples):
        return None
    entry, leave = (wp.transform.rotation.yaw for wp in (samples[0], samples[-1]))
    bend = (leave - entry + 180.) % 360. - 180.
    if abs(bend) > max_angle:
        return None
    return [[road, lane_id] for road, lane_id, _ in positions], bend


def discover(payload, coverage, max_angle):
    public = {row["nearest_eligible_junction_id"]: row["intersection_id"] for row in coverage["public_coverage"]
              if row["unique_unbound_geometry_candidate"]}
    root = ET.fromstring(payload)
    network = carla.Map("MapoPublicCandidates", payload.decode())
    roads = {int(road.get("id")): road for road in root.findall("road")}
    anchors = []
    checked = []
    for node in root.findall("junction"):
        junction = node.get("id")
        if junction not in public:
            continue
        checked.append(junction)
        for movement in node.findall("connection"):
            incoming, connector = (int(movement.get(field)) for field in ("incomingRoad", "connectingRoad"))
            forward = roads[connector].find("link/successor")
            if forward is None or movement.get("contactPoint") != "start" or forward.get("contactPoint") != "start":
                continue
            outgoing = int(forward.get("elementId"))
            for lane in movement.findall("laneLink"):
                observation = observe_connection(network, roads, incoming, connector, outgoing, lane, max_angle)
                if observation is None:
                    continue
                path, angle = observation
                anchors.append({"junction_id": junction, "public_id": public[junction], "road_id": incoming,
                    "lane_id": path[0][1], "path": path, "turn_deg_yaw": angle})
    return {"fixture_sha256": sha256(payload).hexdigest(), "maximum_turn_difference_for_straight_deg": max_angle,
            "checked_junction_ids": checked, "straight_connection_count_by_public_id": dict(Counter(
                row["public_id"] for row in anchors)), "stops": anchors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--coverage-audit", type=Path, required=True)
    parser.add_argument("--maximum-angle", type=float, default=30.)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 0. < args.maximum_angle <= 35.:
        parser.error("Choose a positive straight-through deviation up to 35 degrees.")
    result = discover(args.fixture.read_bytes(), json.loads(args.coverage_audit.read_text()), args.maximum_angle)
    write_json(args.output, result)
    print(f"Sampled {len(result['stops'])} original straight lane connections in {len(result['checked_junction_ids'])} candidates.")


if __name__ == "__main__":
    main()
