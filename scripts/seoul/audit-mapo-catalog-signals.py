"""Check the four verified World Cup Park and Mangwon signals in the catalog map."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import xml.etree.ElementTree as ET
from zipfile import ZipFile

import carla

from _output import write_json


HERE = Path(__file__).resolve().parent
ENVELOPE = 'mapo-native-411-route-envelope.zip'
TRIALS = (
    ('mapo-worldcup9-native-seam-trial.zip', 'fixture/trimmed-3083-runtime.xodr',
     'fixture/trimmed-3083-route.json'),
    ('mapo-mangwon-native-through-trial.zip', 'mangwon-aligned-runtime.xodr', 'mangwon-aligned-route.json'),
    ('mapo-worldcup7-worldcup9-historical-through.zip', 'fixture/worldcup7-worldcup9-runtime.xodr',
     'fixture/worldcup7-worldcup9-retry-route.json'),
)


def signature(node):
    if node is None:
        return None
    return node.tag, sorted(node.attrib.items()), [signature(child) for child in node]


def lane_geometry(road, lane_id):
    lanes = [(section.get('s'), lane.get('type'), lane.get('level'),
              [signature(child) for child in lane if child.tag not in ('link', 'userData')])
             for section in road.findall('lanes/laneSection') for lane in section.findall('*/lane')
             if lane.get('id') == str(lane_id)]
    if not lanes:
        raise ValueError(f'No lane {lane_id} on road {road.get("id")}')
    offsets = [signature(offset) for offset in road.findall('lanes/laneOffset')]
    profiles = tuple(signature(road.find(tag)) for tag in ('planView', 'elevationProfile', 'lateralProfile'))
    return road.get('length'), profiles, offsets, lanes


def identify(archives, combined):
    localized, expected, comparisons = {}, {}, {}
    for archive, xodr, itinerary in TRIALS:
        with ZipFile(archives / archive) as source:
            fixture = source.read(xodr)
            route = json.loads(source.read(itinerary))
        if sha256(fixture).hexdigest() != route['fixture_sha256']:
            raise ValueError(f'Trial route hash does not match {archive}')
        roads = {int(r.get('id')): r for r in ET.fromstring(fixture).findall('road')}
        for road_id, lane_id in route['planner_road_lanes']:
            if lane_geometry(roads[road_id], lane_id) != lane_geometry(combined[road_id], lane_id):
                raise ValueError(f'Lane geometry differs in {archive}: {road_id}/{lane_id}')
        for stop in route['stops']:
            road_id, lane_id = stop['road_id'], stop['lane_id']
            signal_id = stop.get('source_signal_id') or f"cits_{stop['public_id']}_{stop['official_group']}_{road_id}"
            signal, = [item for item in roads[road_id].findall('signals/signal') if item.get('id') == signal_id]
            validity = sorted((int(x.get('fromLane')), int(x.get('toLane'))) for x in signal.findall('validity'))
            if not any(min(start, end) <= lane_id <= max(start, end) for start, end in validity):
                raise ValueError(f'Trial lane omitted from validity in {signal_id}')
            if signal_id in localized and signature(localized[signal_id]) != signature(signal):
                raise ValueError(f'Trial fixtures disagree on {signal_id}')
            localized[signal_id] = signal
            expected[signal_id] = (road_id, float(signal.get('s')), validity)
        comparisons[archive] = {'route_road_lane_entries_compared': len(route['planner_road_lanes']),
                                 'stop_references': len(route['stops'])}
    return localized, expected, comparisons


def audit(archives):
    with ZipFile(archives / ENVELOPE) as archive:
        stock = gzip.decompress(archive.read('all-411-joint-envelope.xodr.gz'))
        catalog = json.loads(archive.read('all-411-catalog.json'))
    root = ET.fromstring(stock)
    combined = {int(r.get('id')): r for r in root.findall('road')}
    original = carla.Map('mapo-active-catalog-before', stock.decode()).get_all_landmarks()
    if original:
        raise ValueError('Use the geometry-only catalog fixture.')
    signals, expected, comparisons = identify(archives, combined)
    for signal_id, node in signals.items():
        parent = combined[expected[signal_id][0]]
        section = parent.find('signals')
        if section is None:
            section = ET.SubElement(parent, 'signals')
        section.append(node)
    updated = ET.tostring(root)
    observed = carla.Map('mapo-active-catalog-after', updated.decode()).get_all_landmarks()
    if len(observed) != len(expected) or {entry.id for entry in observed} != expected.keys():
        raise ValueError('CARLA landmark IDs differ from the source trials.')
    readback = {}
    for entry in observed:
        road_id, station, lanes = expected[entry.id]
        matches = entry.road_id == road_id and sorted(entry.get_lane_validities()) == lanes and abs(entry.s - station) < .00002
        if not matches:
            raise ValueError(f'CARLA signal readback changed {entry.id}')
        readback[entry.id] = {'road_id': road_id, 'source_station_m': station, 'native_station_m': entry.s,
                              'lane_validity': lanes}
    native_audit = run_path(str(HERE / 'audit-mapo-native-lane-routes.py'))['audit']
    connectivity = native_audit(updated, catalog, .20)
    if connectivity['native_routes_passed'] != 411 or connectivity['passed_lane_transitions'] != 1260:
        raise ValueError('Signal additions changed the existing route catalog coverage.')
    report = {'scope': 'In-memory CARLA map with the road geometry from the verified trials and four signal landmarks.',
            'source_xodr_sha256': sha256(stock).hexdigest(), 'staged_xodr_sha256': sha256(updated).hexdigest(),
            'trial_geometry_matches': comparisons,
            'landmarks_before': len(original), 'landmarks_after': len(observed), 'native_readback': readback,
            'native_routes_passed': connectivity['native_routes_passed'],
            'passed_lane_transitions': connectivity['passed_lane_transitions'],
            'signal_actors_simulated': False, 'vehicles_simulated': False}
    return updated, report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archives', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--fixture-output', type=Path, help='Write a separate gzip-compressed OpenDRIVE fixture.')
    args = parser.parse_args()
    outputs = [args.report, *([args.fixture_output] if args.fixture_output else [])]
    if len({path.resolve() for path in outputs}) != len(outputs) or any(path.exists() for path in outputs):
        raise FileExistsError('Use distinct, new destinations.')
    fixture, report = audit(args.archives)
    if args.fixture_output:
        with args.fixture_output.open('xb') as output:
            output.write(gzip.compress(fixture, mtime=0))
    write_json(args.report, report)
