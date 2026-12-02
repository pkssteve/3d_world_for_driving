"""Connect OpenDRIVE traffic lights to junctions supported by Seoul mount locations."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import carla
import numpy as np
from pyproj import Transformer

from _output import write_json


def match_mounts(network, features, projection, radius):
    project = Transformer.from_crs(4326, projection, always_xy=True)
    junctions = [waypoint for waypoint in network.generate_waypoints(2.) if waypoint.is_junction]
    if not junctions:
        raise ValueError('The map contains no sampled driving junctions.')
    locations = np.asarray([(wp.transform.location.x, wp.transform.location.y) for wp in junctions])
    matches = defaultdict(dict)
    for feature in features:
        x, north = project.transform(*feature['geometry']['coordinates'])
        distance = np.linalg.norm(locations - (x, -north), axis=1)
        nearest = distance.argmin()
        if distance[nearest] <= radius:
            key = round(x, 1), round(north, 1)
            matches[junctions[nearest].junction_id][key] = feature['properties']['id']
    return matches


def incoming_lanes(junction):
    approaches = defaultdict(set)
    for connection in junction.findall('connection'):
        road_id = int(connection.get('incomingRoad'))
        for link in connection.findall('laneLink'):
            lane = int(link.get('from'))
            if lane:
                approaches[road_id, lane < 0].add(lane)
    return approaches


def attach(root, network, matches, minimum):
    roads = {int(road.get('id')): road for road in root.findall('road')}
    plan = []
    existing = {element.get('id') for element in root.findall('.//signal')}
    controller_ids = {element.get('id') for element in root.findall('controller')}
    junctions = root.findall('junction')
    controller_start = list(root).index(junctions[0]) if junctions else len(root)
    for junction in junctions:
        junction_id = int(junction.get('id'))
        witnesses = matches.get(junction_id, {})
        if len(witnesses) < minimum:
            continue
        signals = []
        for (road_id, toward_end), lanes in sorted(incoming_lanes(junction).items()):
            road = roads[road_id]
            end = road.find('link/successor' if toward_end else 'link/predecessor')
            if end is None or end.get('elementType') != 'junction' or end.get('elementId') != str(junction_id):
                continue
            length = float(road.get('length'))
            inset = min(2.5, length / 2)
            position = length - inset if toward_end else inset
            waypoints = {lane: network.get_waypoint_xodr(road_id, lane, position) for lane in lanes}
            waypoints = {lane: wp for lane, wp in waypoints.items() if wp is not None
                         and wp.lane_type == carla.LaneType.Driving}
            if not waypoints:
                continue
            container = road.find('signals')
            if container is None:
                container = ET.SubElement(road, 'signals')
            signal_id = str(1000000 + len(plan) * 100 + len(signals))
            if signal_id in existing:
                raise ValueError(f'The generated signal ID {signal_id} already exists.')
            existing.add(signal_id)
            controller_id = str(int(signal_id) + 1000000)
            if controller_id in controller_ids:
                raise ValueError(f'The generated controller ID {controller_id} already exists.')
            controller_ids.add(controller_id)
            side = -1 if toward_end else 1
            lateral = side * (sum(wp.lane_width for wp in waypoints.values()) + .7)
            signal = ET.SubElement(container, 'signal', {
                'id': signal_id, 'name': 'SangamSimulatedSignal', 'country': 'OpenDRIVE', 'dynamic': 'yes',
                'orientation': '+' if toward_end else '-', 'type': '1000001', 'subtype': '-1', 'value': '-1',
                's': f'{position:.6f}', 't': f'{lateral:.6f}', 'zOffset': '1.0', 'hOffset': '0',
                'height': '0.8', 'width': '0.3', 'pitch': '0', 'roll': '0',
            })
            for lane in sorted(waypoints):
                ET.SubElement(signal, 'validity', {'fromLane': str(lane), 'toLane': str(lane)})
            order = str(len(signals))
            controller = ET.Element('controller', {'id': controller_id, 'name': 'SangamPhase', 'sequence': order})
            ET.SubElement(controller, 'control', {'signalId': signal_id, 'type': ''})
            root.insert(controller_start, controller)
            controller_start += 1
            ET.SubElement(junction, 'controller', {'id': controller_id, 'type': '0', 'sequence': order})
            reference = next(iter(waypoints.values())).transform
            signals.append({'id': signal_id, 'road_id': road_id, 'lanes': sorted(waypoints), 's': position,
                            'yaw_deg': reference.rotation.yaw})
        if signals:
            plan.append({'junction_id': junction_id, 'supporting_mount_ids': list(witnesses.values()),
                         'approaches': signals})
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('xodr', 'manifest', 'mounts', 'output', 'plan'):
        parser.add_argument(f'--{key}', type=Path, required=True)
    parser.add_argument('--radius-m', type=float, default=16.)
    parser.add_argument('--minimum-mounts', type=int, default=4)
    args = parser.parse_args()
    if args.radius_m <= 0 or args.minimum_mounts < 1:
        parser.error('Use positive mount matching parameters.')
    text = args.xodr.read_text()
    road = ET.fromstring(text)
    network = carla.Map('SangamDMC', text)
    features = json.loads(args.mounts.read_text())['features']
    projection = json.loads(args.manifest.read_text())['projection']
    matches = match_mounts(network, features, projection, args.radius_m)
    plan = attach(road, network, matches, args.minimum_mounts)
    if not plan:
        raise RuntimeError('No supported junction could be attached to its incoming driving approaches.')
    xml = ET.tostring(road, encoding='unicode')
    check = carla.Map('SangamDMCSignals', xml)
    expected = {approach['id'] for row in plan for approach in row['approaches']}
    declared = {signal.id for signal in check.get_all_landmarks() if signal.type == '1000001'}
    if not expected <= declared:
        raise RuntimeError('The CARLA parser did not recognize every generated signal.')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(xml + '\n')
    write_json(args.plan, {'signal_locations': 'simulated approaches selected from mapped Seoul mount locations',
                           'phase_timing': 'simulation defaults', 'junctions': plan, 'signals': len(expected)})
    print(f'{len(plan)} junctions, {len(expected)} approach signals')


if __name__ == '__main__':
    main()
