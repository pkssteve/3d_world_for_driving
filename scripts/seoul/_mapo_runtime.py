"""Native CARLA waypoint, vehicle and signal inventory helpers."""

from collections import Counter
from itertools import groupby
from math import ceil, hypot
import xml.etree.ElementTree as ET

import carla
from agents.navigation.local_planner import RoadOption


def waypoint(network, anchor):
    wp = network.get_waypoint_xodr(anchor["road_id"], anchor["lane_id"], anchor["s_m"])
    if wp is None:
        raise ValueError(f"Fixture does not contain the requested waypoint {anchor}.")
    return wp


def read_vehicle(vehicle, network, control):
    pose = vehicle.get_transform()
    forward = pose.get_forward_vector()
    offset = vehicle.bounding_box.location.x + vehicle.bounding_box.extent.x
    front = pose.location + carla.Location(x=offset * forward.x, y=offset * forward.y, z=offset * forward.z)
    position = network.get_waypoint(pose.location, lane_type=carla.LaneType.Driving)
    front_position = network.get_waypoint(front, lane_type=carla.LaneType.Driving)
    signal = vehicle.get_traffic_light()
    return {"xyz_m": [pose.location.x, pose.location.y, pose.location.z], "front_xyz_m": [front.x, front.y, front.z],
            "road_lane_s": [position.road_id, position.lane_id, position.s],
            "front_road_lane_s": [front_position.road_id, front_position.lane_id, front_position.s],
            "speed_mps": vehicle.get_velocity().length(), "signal": signal.get_opendrive_id() if signal else None,
            "signal_state": str(vehicle.get_traffic_light_state()), "steering": control.steer,
            "throttle": control.throttle, "brake": control.brake}


def same_lane(position, anchor):
    return position[:2] == [anchor["road_id"], anchor["lane_id"]]


def trace_plan(planner, network, route):
    start, goal = (waypoint(network, route[name]) for name in ("start", "goal"))
    path = planner.trace_route(start.transform.location, goal.transform.location)
    observed = [[road, lane] for (road, lane), _ in groupby((wp.road_id, wp.lane_id) for wp, _ in path)]
    if observed != route["planner_road_lanes"]:
        raise ValueError(f"Native route for {route['role']} changed to {observed}.")
    return start.transform, path


def road_lengths(network):
    return {int(row.get("id")): float(row.get("length"))
            for row in ET.fromstring(network.to_opendrive()).findall("road")}


def linked_lane_plan(network, route):
    """Sample a named lane itinerary after each native forward transition resolves."""
    lengths = road_lengths(network)
    keys = route["planner_road_lanes"]
    first, last = route["start"], route["goal"]
    if (keys[0] != [first["road_id"], first["lane_id"]]
            or keys[-1] != [last["road_id"], last["lane_id"]] or any(lane >= 0 for _, lane in keys)):
        raise ValueError("This fixture needs the specified negative-ID through lanes and matching endpoints.")
    path = []
    checks = []
    for index, (road, lane) in enumerate(keys):
        start_s = first["s_m"] if index == 0 else .001
        end_s = last["s_m"] if index + 1 == len(keys) else lengths[road] - .001
        if not 0. <= start_s < end_s < lengths[road]:
            raise ValueError("A lane itinerary anchor is outside its source road.")
        num_steps = ceil((end_s - start_s) / 1.5)
        for step in range(num_steps + 1):
            s = start_s + (end_s - start_s) * step / num_steps
            wp = waypoint(network, {"road_id": road, "lane_id": lane, "s_m": s})
            path.append((wp, RoadOption.LANEFOLLOW))
        if index + 1 == len(keys):
            continue
        destination = keys[index + 1]
        choices = [[row.road_id, row.lane_id] for row in wp.next(.15)]
        if destination not in choices:
            raise ValueError(f"Native lane {road}/{lane} does not link forward to {destination}.")
        target = waypoint(network, {"road_id": destination[0], "lane_id": destination[1], "s_m": .001})
        a, b = wp.transform.location, target.transform.location
        gap = hypot(a.x - b.x, a.y - b.y)
        if gap > .20:
            raise ValueError(f"Kept lane link {road}/{lane} to {destination} has a {gap:.3f} m gap.")
        checks.append({"source": [road, lane], "target": destination,
                       "native_forward_choices": choices, "endpoint_gap_xy_m": gap})
    return path[0][0].transform, path, checks


def signal_inventory(world, network, source, inventory):
    samples = []
    previous = 0
    for ticks in (0, 1, 2, 5, 10, 25):
        for _ in range(ticks - previous):
            world.tick()
        previous = ticks
        actors = list(world.get_actors().filter("traffic.traffic_light*"))
        counts = Counter(light.get_opendrive_id() for light in actors)
        samples.append({"ticks_since_connection": ticks, "frame": world.get_snapshot().frame,
                        "actor_count": len(actors), "unique_id_count": len(counts),
                        "observed_id_counts": dict(sorted(counts.items()))})
    landmarks = {mark.id for mark in network.get_all_landmarks() if mark.id in inventory}
    good = set(counts) == set(inventory) and all(value == 1 for value in counts.values())
    lights = {light.get_opendrive_id(): light for light in actors} if good else {}
    associations = []
    groups = source.get("junctions")
    if groups is None:
        groups = [{"junction_id": source["junction_id"], "signal_ids": list(inventory)}]
    group_results = []
    for group in groups:
        junction_id = group["junction_id"]
        members = world.get_traffic_lights_in_junction(int(junction_id))
        observed = sorted(actor.get_opendrive_id() for actor in members)
        expected = sorted(group["signal_ids"])
        group_results.append({"junction_id": junction_id, "actor_ids": sorted(actor.id for actor in members),
                              "expected_signal_ids": expected, "observed_signal_ids": observed,
                              "matched": expected == observed})
    for identity, actor in sorted(lights.items()):
        row = inventory[identity]
        observed = sorted({(wp.road_id, wp.lane_id) for wp in actor.get_affected_lane_waypoints() if wp is not None})
        expected = sorted({(row["road_id"], number) for pair in row["lane_validity"]
                           for number in range(min(pair), max(pair) + 1) if number})
        stops = [wp for wp in actor.get_stop_waypoints() if wp is not None]
        associations.append({"actor_id": actor.id, "id": identity, "source_id": row.get("source_id", identity),
                             "expected_road_lanes": expected, "observed_road_lanes": observed,
                             "stop_waypoints": [[wp.road_id, wp.lane_id, wp.s] for wp in stops],
                             "matched": expected == observed})
    checked = good and landmarks == set(inventory) and all(row["matched"] for row in associations)
    group_actor_ids = sorted(actor_id for row in group_results for actor_id in row["actor_ids"])
    checked = (checked and group_actor_ids == sorted(actor.id for actor in actors)
               and all(row["matched"] for row in group_results))
    report = {"samples": samples, "expected_signal_ids": sorted(inventory), "native_landmark_ids": sorted(landmarks),
              "junction_actor_ids": group_actor_ids, "junction_groups": group_results,
              "associations": associations, "passed": checked}
    return report, lights
