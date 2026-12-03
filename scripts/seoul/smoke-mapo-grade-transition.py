"""Measure matched chassis response at a World Cup Buk-ro grade transition."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent
from shapely.geometry import Point

from _mapo_route_occupancy import PlannedLaneOccupancy
from _mapo_runtime import linked_lane_plan, read_vehicle, road_lengths, same_lane
from _output import write_json


STEP = .05


def drive(world, network, route, handoff, expected):
    origin, plan, transitions = linked_lane_plan(network, route)
    footprint = PlannedLaneOccupancy(network, route['planner_road_lanes'])
    lengths = road_lengths(network)
    road, connector, lane = (handoff[key] for key in ('incoming_road','connector_road','lane_id'))
    a = network.get_waypoint_xodr(road,lane,lengths[road]-.001)
    b = network.get_waypoint_xodr(connector,lane,.001)
    pitch_delta = abs(a.transform.rotation.pitch-b.transform.rotation.pitch)
    if abs(pitch_delta-expected['expected_native_join_pitch_delta_deg']) > .015:
        raise ValueError('The native connector profile does not match the selected experiment.')
    join = footprint.centerline.project(Point(b.transform.location.x,b.transform.location.y))
    origin.location.z += .30
    library = world.get_blueprint_library()
    vehicle = world.spawn_actor(library.find('vehicle.tesla.model3'), origin)
    sensor = None
    contacts = []
    rows = []
    try:
        physics = vehicle.get_physics_control()
        names = ('tire_friction','radius','damping_rate','max_brake_torque','max_steer_angle')
        wheels = [{k:getattr(w,k) for k in names} for w in physics.wheels]
        vehicle.apply_control(carla.VehicleControl(hand_brake=True))
        for _ in range(18):
            world.tick()
        sensor = world.spawn_actor(library.find('sensor.other.collision'),carla.Transform(),attach_to=vehicle)
        sensor.listen(lambda event: contacts.append({'frame':event.frame,'type':event.other_actor.type_id,
                                                     'normal_impulse':event.normal_impulse.length()}))
        agent=BasicAgent(vehicle,target_speed=17,map_inst=network,opt_dict={'base_min_distance':.65})
        agent.set_global_plan(plan)
        reached=False
        for tick in range(1,701):
            command=agent.run_step()
            vehicle.apply_control(command)
            frame=world.tick()
            row=read_vehicle(vehicle,network,command)
            pose=vehicle.get_transform()
            progress=footprint.measure(pose,vehicle.bounding_box,row['road_lane_s'][:2])
            rows.append({'tick':tick,'frame':frame,'relative_progress_m':progress['progress_m']-join,
                         'chassis_pitch_deg':pose.rotation.pitch,'vertical_acceleration_mps2':vehicle.get_acceleration().z,**row})
            if same_lane(row['road_lane_s'],route['goal']) and row['road_lane_s'][2]>=route['goal']['s_m']-2.:
                reached=True
                break
        sleep(.1)
    finally:
        if sensor:
            sensor.stop()
            sensor.destroy()
        vehicle.destroy()
        world.tick()
    region = [row for row in rows if -1. <= row['relative_progress_m'] <= 7.5]
    upstream = [row['speed_mps'] for row in rows if -8. <= row['relative_progress_m'] <= -2.]
    accel = sorted(abs(row['vertical_acceleration_mps2']) for row in region)
    pitch_rates = sorted(abs(b['chassis_pitch_deg']-a['chassis_pitch_deg'])/STEP for a,b in zip(region,region[1:]))
    return {'native_connector_line_pitch_delta_deg':pitch_delta,'linked_native_lanes':transitions,'contacts':contacts,
            'samples':rows,'wheel_configuration':wheels,'mass_kg':physics.mass,'target_speed_kph':17,
            'reached':reached,'lane_occupancy':footprint.summary(),'upstream_speed_mps':sum(upstream)/len(upstream) if upstream else None,
            'evaluated_join_samples':len(region),'join_vertical_acceleration_max_mps2':accel[-1] if accel else None,
            'join_vertical_acceleration_p95_mps2':accel[round(.95*(len(accel)-1))] if accel else None,
            'join_pitch_rate_max_deg_s':pitch_rates[-1] if pitch_rates else None,
            'join_pitch_rate_p95_deg_s':pitch_rates[round(.95*(len(pitch_rates)-1))] if pitch_rates else None,
            'passed':reached and not contacts and footprint.outside_ticks==0 and len(region)>=15 and bool(upstream)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--label',choices=('before','after'),required=True)
    for key in ('cache','opendrive','fixture','report'):
        parser.add_argument(f'--{key}',type=Path,required=True)
    args=parser.parse_args()
    data=json.loads(args.fixture.read_text())
    expected=data['roles'][args.label]
    if sha256(args.opendrive.read_bytes()).hexdigest()!=expected['fixture_sha256']:
        raise ValueError('The OpenDRIVE source must match the chosen reference role.')
    client=carla.Client('127.0.0.1',args.port)
    client.set_timeout(15)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError('CARLA rejected the isolated cache.')
    world=client.get_world()
    settings=world.get_settings()
    if not (settings.synchronous_mode and settings.no_rendering_mode and abs(settings.fixed_delta_seconds-STEP)<.0001):
        raise ValueError('Use the fixed-step isolated comparison world.')
    report=drive(world,world.get_map(),data['route'],data['changed_join'],expected)
    report.update({'label':args.label,'source_fixture_sha256':expected['fixture_sha256']})
    write_json(args.report,report)
    if not report['passed']:
        raise SystemExit(2)


if __name__=='__main__': main()
