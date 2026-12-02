"""Inspect requested and actual destination lanes without changing the source map."""

import argparse
from collections import Counter, defaultdict
from itertools import groupby
import json
from math import cos, pi, sin
from pathlib import Path

import carla
from agents.navigation.global_route_planner import GlobalRoutePlanner, RoadOption
from networkx import NetworkXException
from pyproj import Transformer
from shapely import intersects_xy

from _district_geo import local_boundary
from _output import write_json

LOCATIONS = {
    "sangam_dmc": (126.88925, 37.57930),
    "world_cup_stadium": (126.90038, 37.56703),
    "hongik_university_station": (126.92370, 37.55720),
    "gongdeok": (126.95150, 37.54350),
}


def lane(waypoint):
    return (waypoint.road_id, waypoint.section_id, waypoint.lane_id)


def point(waypoint):
    return waypoint.transform.location


def summary(waypoint):
    pos = point(waypoint)
    return {'road_section_lane': list(lane(waypoint)), 's_m': waypoint.s,
            'xyz_m': [pos.x, pos.y, pos.z]}


def reset(planner):
    planner._previous_decision = RoadOption.VOID
    planner._intersection_end_node = -1


def measure(planner, origin, destination, requested, district):
    reset(planner)
    path = planner.trace_route(origin, destination)
    if len(path) < 2:
        raise ValueError('Native trace returned fewer than two waypoints.')
    positions = [point(wp) for wp, _ in path]
    gaps = [first.distance(second) for first, second in zip(positions, positions[1:])]
    lanes_at_end = [list(key) for key, _ in groupby(lane(wp) for wp, _ in path)][-8:]
    return {'waypoints': len(path), 'lanes_at_end': lanes_at_end,
            'actual_end': summary(path[-1][0]), 'actual_end_to_requested_m': positions[-1].distance(requested),
            'actual_end_to_target_m': positions[-1].distance(destination),
            'closest_path_sample_to_requested_m': min(pos.distance(requested) for pos in positions),
            'largest_trace_step_m': max(gaps), 'trace_steps_above_20m': sum(gap > 20 for gap in gaps),
            'samples_outside_district': int((~intersects_xy(district, [pos.x for pos in positions],
                                                           [-pos.y for pos in positions])).sum())}


def locate_alternatives(network, raw):
    samples = [raw]
    for radius in (4, 9, 17, 26):
        for step in range(12):
            angle = step * pi / 6
            samples.append(raw + carla.Location(x=radius*cos(angle), y=radius*sin(angle), z=0))
    distinct = {}
    for pos in samples:
        wp = network.get_waypoint(pos)
        nearest_distance = point(wp).distance(raw)
        if nearest_distance > 28:
            continue
        key = lane(wp)
        if key not in distinct or nearest_distance < distinct[key][0]:
            distinct[key] = (nearest_distance, wp)
    return sorted(distinct.values(), key=lambda pair: pair[0])


def audit(args):
    manifest = json.loads((args.district/'manifest.json').read_text())
    source = args.district / manifest['opendrive']
    native = carla.Map(manifest['map'], source.read_text())
    print('Native Mapo map loaded.', flush=True)
    planner = GlobalRoutePlanner(native, 4.)
    print('Native directed planner prepared.', flush=True)
    district = local_boundary(args.boundary).buffer(.05)
    projection = Transformer.from_crs(4326, manifest['projection'], always_xy=True)
    names = {}
    for tag, lonlat in LOCATIONS.items():
        x, y = projection.transform(*lonlat)
        names[tag] = carla.Location(x=x, y=-y, z=0.)
    edge_lanes = defaultdict(list)
    for road, sections in planner._road_id_to_edge.items():
        for section, lanes in sections.items():
            for lane_id, edge in lanes.items():
                edge_lanes[edge].append([road, section, lane_id])
    main_plan = json.loads(args.routes.read_text())
    cases = []
    for row in main_plan['routes']:
        start, goal = (names[row[name]] for name in ('origin', 'destination'))
        wp = native.get_waypoint(goal)
        bound = planner._localize(goal)
        edge = planner._graph.edges[bound]
        edge_lanes_sampled = Counter(lane(waypoint) for waypoint in edge['path'])
        case = {'origin': row['origin'], 'destination': row['destination'],
                'snapped_destination': summary(wp), 'snapped_destination_offset_m': point(wp).distance(goal),
                'expected_final_edge': {
                    'nodes': bound, 'mapped_lanes': edge_lanes[bound], 'type': str(edge['type']),
                    'entry': summary(edge['entry_waypoint']), 'exit': summary(edge['exit_waypoint']),
                    'distinct_waypoint_lanes': [[*key, count] for key, count in edge_lanes_sampled.items()],
                }}
        case['unchanged_coordinates'] = measure(planner, start, goal, goal, district)
        if case['unchanged_coordinates']['actual_end_to_requested_m'] > 30:
            case['alternative_lane_targets'] = []
            for shift, candidate in locate_alternatives(native, goal):
                try:
                    check = measure(planner, start, point(candidate), goal, district)
                except (NetworkXException, ValueError, IndexError, KeyError, TypeError) as error:
                    check = {'error': str(error)}
                check.update({'waypoint': summary(candidate), 'requested_coordinate_offset_m': shift})
                case['alternative_lane_targets'].append(check)
        print(case['origin'], case['destination'], case['unchanged_coordinates']['actual_end_to_requested_m'], flush=True)
        cases.append(case)
    write_json(args.output, {'cases': cases, 'scope': 'Native planner audit with source and trace lanes.'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--district', type=Path, required=True)
    parser.add_argument('--boundary', type=Path, required=True)
    parser.add_argument('--routes', type=Path, required=True, help='Report defining the origin and destination pairs.')
    parser.add_argument('--output', type=Path, required=True)
    audit(parser.parse_args())
