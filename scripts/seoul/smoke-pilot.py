"""Exercise the Sangam road physics in standalone and imported CARLA maps."""

import argparse
from contextlib import suppress
import json
import math
import os
from pathlib import Path

import carla

from _output import write_json


def find_start(network):
    waypoints = network.generate_waypoints(4.)
    for start in sorted(waypoints, key=lambda point: point.transform.location.distance(carla.Location())):
        if start.is_junction:
            continue
        ahead = [point for point in start.next(24.) if point.road_id == start.road_id
                 and point.lane_id == start.lane_id and not point.is_junction]
        if len(ahead) == 1:
            tangent = start.transform.get_forward_vector()
            if tangent.dot(ahead[0].transform.get_forward_vector()) > .985:
                return start, len(waypoints)
    raise RuntimeError('No straight, connected driving lane near the pilot center.')


def check_signals(world, plan):
    actors = {actor.get_opendrive_id(): actor for actor in world.get_actors().filter('traffic.traffic_light*')}
    groups = [{approach['id'] for approach in junction['approaches']} for junction in plan['junctions']]
    expected = set().union(*groups)
    verified = expected.intersection(actors)
    if not expected or verified != expected:
        return {'expected': len(expected), 'found': len(verified), 'passed': False}
    lights = [actors[min(group)] for group in groups]
    coordinated = sum({actor.get_opendrive_id() for actor in light.get_group_traffic_lights()} == group
                      for light, group in zip(lights, groups, strict=True))
    lane_bindings = {}
    for junction in plan['junctions']:
        for approach in junction['approaches']:
            expected_lanes = {(approach['road_id'], lane) for lane in approach['lanes']}
            light = actors[approach['id']]
            affected_lanes = {(point.road_id, point.lane_id) for point in light.get_affected_lane_waypoints()
                              if point is not None and point.lane_type == carla.LaneType.Driving}
            stop_lanes = {(point.road_id, point.lane_id) for point in light.get_stop_waypoints()}
            lane_bindings[approach['id']] = {'declared': sorted(expected_lanes), 'affected': sorted(affected_lanes),
                                             'stop': sorted(stop_lanes),
                                             'passed': affected_lanes == expected_lanes and expected_lanes <= stop_lanes}
    original = [(light, light.get_state(), light.is_frozen()) for light in lights]
    try:
        for light in lights:
            light.freeze(True)
        states = []
        for state in (carla.TrafficLightState.Red, carla.TrafficLightState.Green):
            for light in lights:
                light.set_state(state)
            world.tick()
            states.append(all(light.get_state() == state for light in lights))
    finally:
        for light, state, frozen in original:
            light.set_state(state)
            light.freeze(frozen)
    return {'expected': len(expected), 'found': len(verified), 'verified_groups': coordinated,
            'lane_bindings': lane_bindings, 'red_green_verified': all(states),
            'passed': coordinated == len(groups) and all(states)
            and all(binding['passed'] for binding in lane_bindings.values())}


def run(world, signal_plan=None):
    network = world.get_map()
    start, samples = find_start(network)
    original = world.get_settings()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.fixed_delta_seconds = .05
    settings.no_rendering_mode = True
    actors = []
    try:
        world.apply_settings(settings)
        signals = check_signals(world, signal_plan) if signal_plan else None
        library = world.get_blueprint_library()
        transform = start.transform
        transform.location.z += .45
        vehicle = world.spawn_actor(library.find('vehicle.tesla.model3'), transform)
        actors.append(vehicle)
        position = vehicle.get_location()
        front = transform.get_forward_vector()
        right = transform.get_right_vector()
        pedestrian_position = carla.Location(position.x+10.*front.x+4.*right.x,
                                            position.y+10.*front.y+4.*right.y, position.z)
        footway = network.get_waypoint(pedestrian_position, project_to_road=True)
        if footway is None:
            raise RuntimeError('No surface near the pedestrian spawn point.')
        pedestrian_position = footway.transform.location
        pedestrian_position.z += .35
        walker_bps = sorted(library.filter('walker.pedestrian.*'), key=lambda bp: bp.id)
        walker = world.try_spawn_actor(walker_bps[0], carla.Transform(pedestrian_position))
        if walker is None:
            raise RuntimeError('Could not spawn the pedestrian near the smoke-test lane.')
        actors.append(walker)
        for _ in range(8):
            world.tick()
        vehicle_start = vehicle.get_location()
        walker_start = walker.get_location()
        vehicle.apply_control(carla.VehicleControl(throttle=.32))
        walker.apply_control(carla.WalkerControl(direction=carla.Vector3D(front.x,front.y,0.), speed=1.1))
        for _ in range(50):
            world.tick()
        end = vehicle.get_location()
        walker_end = walker.get_location()
        displacement = math.hypot(end.x-vehicle_start.x, end.y-vehicle_start.y)
        walking = math.hypot(walker_end.x-walker_start.x, walker_end.y-walker_start.y)
        origin = network.transform_to_geolocation(carla.Location())
        return {'carla_map':network.name, 'topology_edges':len(network.get_topology()), 'waypoints_sampled':samples,
                'spawn_points':len(network.get_spawn_points()), 'origin_wgs84':[origin.longitude,origin.latitude],
                'vehicle_model':vehicle.type_id, 'walker_model':walker.type_id,
                'tested_road_id':start.road_id, 'tested_lane_id':start.lane_id, 'physics_ticks':50,
                'vehicle_displacement_m':displacement, 'pedestrian_displacement_m':walking,
                'opendrive_traffic_lights':len(world.get_actors().filter('traffic.traffic_light*')),
                'signal_validation': signals, 'passed': displacement > .5 and walking > .25
                and (signals is None or signals['passed'])}
    finally:
        for actor in reversed(actors):
            with suppress(RuntimeError):
                actor.destroy()
        with suppress(RuntimeError):
            world.apply_settings(original)


def check_imported_assets(world):
    layer_names = ('Roads', 'RoadLines', 'Sidewalks', 'Terrain', 'Buildings', 'Poles')
    present = {name: len(world.get_environment_objects(getattr(carla.CityObjectLabel, name)))
               for name in layer_names}
    return {'objects_by_layer': present, 'passed': all(present.values())}


def check_pedestrian_navigation(client, world):
    points = [world.get_random_location_from_navigation() for _ in range(16)]
    positions = [[p.x, p.y, p.z] for p in points if p is not None and all(map(math.isfinite, (p.x, p.y, p.z)))]
    assets = client.get_required_files('Nav', False)
    return {'assets': assets, 'positions_m': positions,
            'passed': bool(assets) and len(positions) == len(points) and len(set(map(tuple, positions))) > 1}


def connect(port, cache):
    client = carla.Client('127.0.0.1', port)
    client.set_timeout(180)
    if not client.set_files_base_folder(str(cache)):
        raise RuntimeError(f'Could not use the CARLA cache at {cache}.')
    return client


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=2000)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--xodr', type=Path, help='Generate a standalone map from OpenDRIVE.')
    source.add_argument('--map-name', help='Load the map compiled by CARLA’s asset importer.')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--signal-plan', type=Path, help='Verify the loaded signals against this approach plan.')
    parser.add_argument('--visible', action='store_true', help='Keep the generated road mesh visible.')
    parser.add_argument('--check-pedestrian-nav', action='store_true',
                        help='Require CARLA to sample walkable locations from a staged navigation asset.')
    args = parser.parse_args()
    cache = Path(os.environ.get('AV_CARLA_CACHE', '.runtime/carla-cache')).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    client = connect(args.port, cache)
    if args.map_name:
        world = client.load_world(args.map_name)
    else:
        world = client.get_world()
        settings = world.get_settings()
        settings.no_rendering_mode = True
        world.apply_settings(settings)
        parameters = carla.OpendriveGenerationParameters(vertex_distance=2., max_road_length=70., wall_height=0.,
                                                           smooth_junctions=False, enable_mesh_visibility=args.visible)
        print(f'Loading {args.xodr}', flush=True)
        world = client.generate_opendrive_world(args.xodr.read_text(), parameters, reset_settings=False)
    print(f'Loaded {world.get_map().name}', flush=True)
    signals = json.loads(args.signal_plan.read_text()) if args.signal_plan else None
    report = run(world, signals)
    if args.map_name:
        report['imported_assets'] = check_imported_assets(world)
        report['passed'] &= report['imported_assets']['passed']
    if args.map_name or args.check_pedestrian_nav:
        # Navigation is cached per client. Initialize it after loading the requested map.
        nav_client = connect(args.port, cache)
        nav_world = nav_client.get_world()
        if nav_world.id != world.id:
            raise RuntimeError('The CARLA world changed during the navigation check.')
        report['pedestrian_navigation'] = check_pedestrian_navigation(nav_client, nav_world)
        report['passed'] &= report['pedestrian_navigation']['passed']
    write_json(args.output, report)
    print(report, flush=True)
    if not report['passed']:
        raise SystemExit('The pilot did not pass all requested checks.')


if __name__ == '__main__':
    main()
