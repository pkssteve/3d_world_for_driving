"""Measure a CARLA reference vehicle at red, green, and yellow on the Yanghwa fixture."""

import argparse
from pathlib import Path
from time import sleep

import carla
from agents.navigation.basic_agent import BasicAgent

from _output import write_json


APPROACH_ROAD = 9108
APPROACH_LANE = -1
SIGNAL_ID = "13238587322_5"
EXIT_ROADS = {9515, 9109}


def set_state(world, lights, state):
    for light in lights:
        light.set_state(state)
    return world.tick()


def sample_vehicle(vehicle, network, control, agent, frame, tick):
    pose = vehicle.get_transform()
    forward = pose.get_forward_vector()
    front_offset = vehicle.bounding_box.location.x + vehicle.bounding_box.extent.x
    front = pose.location + carla.Location(x=front_offset * forward.x, y=front_offset * forward.y,
                                           z=front_offset * forward.z)
    lane = network.get_waypoint(front, lane_type=carla.LaneType.Driving)
    native_light = vehicle.get_traffic_light()
    agent_light = agent._last_traffic_light
    return {"frame": frame, "phase_time_s": .05 * (tick + 1), "speed_mps": vehicle.get_velocity().length(),
            "front_xyz_m": [front.x, front.y, front.z], "road_id": lane.road_id if lane else None,
            "lane_id": lane.lane_id if lane else None, "front_s_m": lane.s if lane else None,
            "native_light": native_light.get_opendrive_id() if native_light else None,
            "native_light_state": str(vehicle.get_traffic_light_state()),
            "agent_light": agent_light.get_opendrive_id() if agent_light else None,
            "brake": control.brake, "throttle": control.throttle, "steering": control.steer}


def cross_stop(row, stop_s):
    return row["lane_id"] == APPROACH_LANE and (
        row["road_id"] in EXIT_ROADS or (row["road_id"] == APPROACH_ROAD and row["front_s_m"] >= stop_s))


def drive_phase(world, vehicle, network, agent, stop_s, state):
    initial = sample_vehicle(vehicle, network, vehicle.get_control(), agent, world.get_snapshot().frame, -1)
    already_crossed = cross_stop(initial, stop_s)
    samples = []
    moving = False
    stationary = 0
    first_agent_signal = first_native_signal = crossing = None
    stopped = False
    for tick in range(360):
        control = agent.run_step()
        vehicle.apply_control(control)
        frame = world.tick()
        row = sample_vehicle(vehicle, network, control, agent, frame, tick)
        moving |= row["speed_mps"] >= .5
        stationary = stationary + 1 if moving and row["speed_mps"] < .15 else 0
        if first_agent_signal is None and row["agent_light"]:
            first_agent_signal = row
        if first_native_signal is None and row["native_light"]:
            first_native_signal = row
        crossing = row if not already_crossed and cross_stop(row, stop_s) else None
        stopped = (state == "Red" and first_agent_signal is not None and stationary >= 20
                   and row["road_id"] == APPROACH_ROAD and row["lane_id"] == APPROACH_LANE and not crossing)
        if tick % 5 == 0 or crossing or stopped or tick == 359:
            samples.append(row)
        if crossing or stopped:
            break
    return {"commanded_state": state, "initial_pose": initial, "started_beyond_stop_line": already_crossed,
            "stopped_for_one_second": stopped,
            "crossed_stop_line": crossing, "first_agent_signal": first_agent_signal,
            "first_native_signal": first_native_signal, "final_pose": row, "samples": samples}


def spawn_reference(world, network):
    start = network.get_waypoint_xodr(APPROACH_ROAD, APPROACH_LANE, 82.)
    target = network.get_waypoint_xodr(9109, APPROACH_LANE, 14.)
    if start is None or target is None:
        raise ValueError("Use the Yanghwa signal fixture with its original approach and exit lanes.")
    pose = start.transform
    pose.location.z += .35
    library = world.get_blueprint_library()
    vehicle = world.spawn_actor(library.find("vehicle.tesla.model3"), pose)
    return vehicle, target.transform.location, library.find("sensor.other.collision")


def trial(world, network, lights, stop_s, states):
    vehicle, target, collision_blueprint = spawn_reference(world, network)
    collision = None
    phases = []
    events = []
    try:
        for _ in range(8):
            world.tick()
        collision = world.spawn_actor(collision_blueprint, carla.Transform(), attach_to=vehicle)
        collision.listen(lambda event: events.append({"frame": event.frame, "actor": event.other_actor.type_id}))
        agent = BasicAgent(vehicle, target_speed=12., map_inst=network)
        agent.set_destination(target)
        for state in states:
            command_frame = set_state(world, lights, state)
            observed = {light.get_opendrive_id(): str(light.get_state()) for light in lights}
            if set(observed.values()) != {str(state)}:
                raise ValueError("The isolated fixture did not enter the requested signal state.")
            phases.append({"command_frame": command_frame, "observed_signal_states": observed,
                           **drive_phase(world, vehicle, network, agent, stop_s, str(state))})
        sleep(.15)
        return {"phases": phases, "contact_events": events}
    finally:
        if collision is not None:
            collision.stop()
            collision.destroy()
        vehicle.destroy()
        world.tick()


def check(client, report_path):
    world = client.get_world()
    network = world.get_map()
    settings = world.get_settings()
    if (not network.name.endswith("/OpenDriveMap") or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - .05) > .0001):
        raise ValueError("Generate the isolated synchronous signal fixture before running this probe.")
    world.tick()
    lights = world.get_actors().filter("traffic.traffic_light*")
    expected = {f"13238587322_{index}" for index in range(6)}
    if {light.get_opendrive_id() for light in lights} != expected:
        raise ValueError("The reference trial needs all six original Yanghwa signal actors.")
    target_signal, = [light for light in lights if light.get_opendrive_id() == SIGNAL_ID]
    stop, = [waypoint for waypoint in target_signal.get_stop_waypoints()
             if (waypoint.road_id, waypoint.lane_id) == (APPROACH_ROAD, APPROACH_LANE)]
    report = {"scope": "CARLA BasicAgent vehicle and native signal observations on an isolated three-road fixture.",
              "signal_id": SIGNAL_ID, "road_id": APPROACH_ROAD, "lane_id": APPROACH_LANE, "stop_s_m": stop.s}
    prior = [(light, light.get_state()) for light in lights]
    frozen = lights[0].is_frozen()
    target_signal.freeze(True)
    try:
        report["red_then_green"] = trial(world, network, lights, stop.s,
                                         (carla.TrafficLightState.Red, carla.TrafficLightState.Green))
        write_json(report_path, report)
        report["yellow_approach"] = trial(world, network, lights, stop.s, (carla.TrafficLightState.Yellow,))
    finally:
        for light, state in prior:
            light.set_state(state)
        target_signal.freeze(frozen)
        world.tick()
    red, green = report["red_then_green"]["phases"]
    report["red_stop_green_crossing"] = (red["stopped_for_one_second"] and green["crossed_stop_line"] is not None
                                         and not report["red_then_green"]["contact_events"])
    write_json(report_path, report)
    return report["red_stop_green_crossing"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(10.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    if not check(client, args.report):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
