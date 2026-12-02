"""Drive a standalone CARLA corridor and record signal states where the vehicle stops."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

import carla
from agents.navigation.basic_agent import BasicAgent
from shapely.geometry import LineString, Point

from _district_geo import local_boundary
from _output import write_json


def get_light(light):
    if not light:
        return None
    return {"actor_id": light.id, "opendrive_id": light.get_opendrive_id(),
            "state": str(light.get_state()), "frozen": light.is_frozen(),
            "elapsed_s": light.get_elapsed_time()}


def drive(world, network, route, region, all_green):
    library = world.get_blueprint_library()
    pose = route[0][0].transform
    pose.location.z += .35
    ego = world.spawn_actor(library.find("vehicle.tesla.model3"), pose)
    collision = None
    events = []
    samples = []
    stationary = 0
    maximum_ticks = 5600
    locations = [waypoint.transform.location for waypoint, _ in route]
    polyline = LineString([(position.x, position.y) for position in locations])
    try:
        collision = world.spawn_actor(library.find("sensor.other.collision"), carla.Transform(), attach_to=ego)
        for _ in range(8):
            world.tick()
        collision.listen(lambda event: events.append({"frame": event.frame, "actor": event.other_actor.type_id}))
        agent = BasicAgent(ego, target_speed=23., opt_dict={"sampling_resolution": 2.5}, map_inst=network)
        agent.set_global_plan(route)
        for tick in range(maximum_ticks):
            control = agent.run_step()
            ego.apply_control(control)
            world.tick()
            if tick % 20 == 0 or agent.done():
                p = ego.get_location()
                point = Point(p.x, p.y)
                if samples and point.distance(Point(samples[-1]["xyz_m"][:2])) < .02:
                    stationary += 1
                else:
                    stationary = 0
                lane = network.get_waypoint(p, project_to_road=False, lane_type=carla.LaneType.Driving)
                samples.append({"tick": tick, "xyz_m": [p.x, p.y, p.z], "inside_window": region.covers(Point(p.x, -p.y)),
                                "driving_lane": lane is not None, "route_error_m": polyline.distance(point),
                                "throttle": control.throttle, "brake": control.brake,
                                "vehicle_signal": get_light(ego.get_traffic_light()),
                                "agent_signal": get_light(agent._last_traffic_light)})
            if tick % 400 == 0:
                print(f"{'All green' if all_green else 'Default signals'}, tick {tick}, "
                      f"stationary {stationary}s", flush=True)
            if agent.done() or stationary >= 90 or len(events) > 8:
                break
        traveled = sum(Point(a["xyz_m"][:2]).distance(Point(b["xyz_m"][:2]))
                       for a,b in zip(samples[:-1], samples[1:], strict=True))
        endpoint_error = ego.get_location().distance(route[-1][0].transform.location)
        outside = sum(not row["inside_window"] for row in samples)
        return {"passed": agent.done() and endpoint_error < 12 and not events and outside == 0,
                "all_green": all_green, "ticks": tick+1, "physics_time_s": .05*(tick+1),
                "distance_driven_m": traveled, "endpoint_error_m": endpoint_error,
                "stationary_seconds_at_finish": stationary, "outside_samples": outside,
                "samples_on_driving_lane": sum(row["driving_lane"] for row in samples),
                "sample_count": len(samples), "collision_events": events,
                "maximum_route_error_m": max(row["route_error_m"] for row in samples), "samples": samples}
    finally:
        if collision is not None:
            collision.stop()
            collision.destroy()
        ego.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--window", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--opendrive", type=Path, help="Use a different OpenDRIVE with the same corridor geometry.")
    parser.add_argument("--try-all-green", action="store_true",
                        help="After a failed traversal, repeat the diagnostic with every simulated light green.")
    args = parser.parse_args()
    manifest = json.loads((args.scene / "manifest.json").read_text())
    config = json.loads(args.window.read_text())["properties"]
    functions = runpy.run_path(str(Path(__file__).with_name("audit-mapo-corridor.py")))
    region = local_boundary(args.boundary, args.window).buffer(.25)

    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(180.)
    args.cache.mkdir(parents=True, exist_ok=True)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise RuntimeError(f"Could not set CARLA cache to {args.cache}.")
    initial = client.get_world()
    settings = initial.get_settings()
    settings.no_rendering_mode = True
    initial.apply_settings(settings)
    parameters = carla.OpendriveGenerationParameters(vertex_distance=2., max_road_length=70., wall_height=0.,
                                                      smooth_junctions=False, enable_mesh_visibility=False)
    print("Generating the standalone CARLA road world", flush=True)
    source = args.opendrive or args.scene / manifest["opendrive"]
    source_bytes = source.read_bytes()
    source_digest = sha256(source_bytes).hexdigest()
    world = client.generate_opendrive_world(source_bytes.decode("utf-8"), parameters, reset_settings=False)
    network = world.get_map()
    settings = world.get_settings()
    settings.synchronous_mode = True
    settings.no_rendering_mode = True
    settings.fixed_delta_seconds = .05
    world.apply_settings(settings)
    route, _, _ = functions["route_for"](network, config["anchor_lon_lat"], manifest["projection"], 2.5)
    lights = world.get_actors().filter("traffic.traffic_light*")
    default = drive(world, network, route, region, all_green=False)
    report = {"map": network.name, "corridor": config["name"], "traffic_lights": len(lights),
              "opendrive_sha256": source_digest, "default": default, "scope": "Standalone OpenDRIVE road physics"}
    write_json(args.report, report)
    print("Default", {key:value for key,value in default.items() if key != "samples"}, flush=True)
    if default["passed"]:
        return
    if not args.try_all_green:
        raise SystemExit(2)
    for light in lights:
        light.freeze(True)
    for light in lights:
        light.set_state(carla.TrafficLightState.Green)
    world.tick()
    report["forced_green_lights"] = sum(light.get_state() == carla.TrafficLightState.Green for light in lights)
    if report["forced_green_lights"] != len(lights):
        write_json(args.report, report)
        raise RuntimeError("The controlled comparison needs every simulated light to be green.")
    report["all_green"] = drive(world, network, route, region, all_green=True)
    write_json(args.report, report)
    print("All green", {key:value for key,value in report["all_green"].items() if key != "samples"}, flush=True)
    if not report["all_green"]["passed"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
