"""Measure matched accelerator-release trials in an isolated Mapo grade comparison."""

import argparse
from hashlib import sha256
import inspect
import json
from pathlib import Path
from time import sleep

import carla
from seoul_driving_env.longitudinal import blend_pedals

from _output import write_json


DT = .05
INITIAL_SPEED_MPS = 8.
MEASUREMENT_TICKS = 40
BLUEPRINT = "vehicle.tesla.model3"


def vehicle_state(vehicle, road_map):
    pose = vehicle.get_transform()
    velocity = vehicle.get_velocity()
    forward = pose.get_forward_vector()
    speed = velocity.x * forward.x + velocity.y * forward.y + velocity.z * forward.z
    lane = road_map.get_waypoint(pose.location, lane_type=carla.LaneType.Driving)
    center = lane.transform.location
    offset = ((pose.location.x-center.x)**2 + (pose.location.y-center.y)**2)**.5
    return {"forward_speed_mps": speed, "pitch_deg": pose.rotation.pitch, "xyz_m": [pose.location.x, pose.location.y, pose.location.z],
            "road_lane_s": [lane.road_id, lane.lane_id, lane.s], "center_offset_m": offset}, forward


def trial(world, road_map, anchor, regenerative):
    start = road_map.get_waypoint_xodr(anchor["road_id"], anchor["lane_id"], anchor["s_m"])
    if start is None or start.lane_type != carla.LaneType.Driving:
        raise ValueError("The synthetic comparison road must have the expected starting lane.")
    pose = start.transform
    pose.location.z += .24
    library = world.get_blueprint_library()
    vehicle = world.spawn_actor(library.find(BLUEPRINT), pose)
    collision_sensor = None
    collisions = []
    try:
        physics = vehicle.get_physics_control()
        wheel_fields = ("tire_friction", "radius", "damping_rate", "max_steer_angle", "max_brake_torque", "max_handbrake_torque")
        wheel_config = [{field: getattr(wheel, field) for field in wheel_fields} for wheel in physics.wheels]
        vehicle.apply_control(carla.VehicleControl(hand_brake=True, manual_gear_shift=True, gear=1))
        for _ in range(15):
            world.tick()
        collision_sensor = world.spawn_actor(library.find("sensor.other.collision"), carla.Transform(), attach_to=vehicle)
        collision_sensor.listen(lambda event: collisions.append({"frame": event.frame, "other_type": event.other_actor.type_id,
                 "normal_impulse_ns": event.normal_impulse.length()}))
        vehicle.apply_control(carla.VehicleControl(manual_gear_shift=True, gear=1))
        axis = vehicle.get_transform().get_forward_vector()
        vehicle.set_target_velocity(carla.Vector3D(x=INITIAL_SPEED_MPS * axis.x, y=INITIAL_SPEED_MPS * axis.y,
                                                   z=INITIAL_SPEED_MPS * axis.z))
        frame = world.tick()
        initial, forward = vehicle_state(vehicle, road_map)
        samples = [{"frame": frame, "time_s": 0., **initial}]
        prior = initial
        for tick in range(MEASUREMENT_TICKS):
            speed = prior["forward_speed_mps"]
            pedals = blend_pedals(0., 0., abs(speed), regenerative=regenerative)
            vehicle.apply_control(carla.VehicleControl(steer=0., throttle=pedals.accelerator,
                                                         brake=pedals.friction_brake, manual_gear_shift=True, gear=1))
            dose = pedals.regenerative_decel_mps2 if speed != 0. else 0.
            force = -physics.mass * dose * (1 if speed > 0 else -1)
            if dose:
                vehicle.add_force(carla.Vector3D(x=forward.x * force, y=forward.y * force, z=forward.z * force))
            frame = world.tick()
            prior, forward = vehicle_state(vehicle, road_map)
            samples.append({"frame": frame, "time_s": DT * (tick + 1), "regen_dose_mps2": dose,
                            "friction_brake": pedals.friction_brake, "accelerator": pedals.accelerator, **prior})
        sleep(.10)
        final_speed = samples[-1]["forward_speed_mps"]
        lane_maintained = all(row["road_lane_s"][:2] == [anchor['road_id'], anchor['lane_id']] for row in samples)
        return {"mass_kg": physics.mass, "wheel_configuration": wheel_config, "samples": samples,
                "initial_speed_mps": initial["forward_speed_mps"], "final_speed_mps": final_speed,
                "average_deceleration_mps2": (initial["forward_speed_mps"] - final_speed) / (DT * MEASUREMENT_TICKS),
                "maximum_center_offset_m": max(row["center_offset_m"] for row in samples), "lane_maintained": lane_maintained,
                "contacts": collisions}
    finally:
        if collision_sensor is not None:
            collision_sensor.stop()
            collision_sensor.destroy()
        vehicle.destroy()
        world.tick()


def compare(world, road_map, fixture, report_file):
    report = {"scope": "Reference-vehicle simulation using the model project's released-accelerator force. No model policy.",
              "fixture_sha256": fixture["opendrive_sha256"], "blueprint": BLUEPRINT,
              "target_start_speed_mps": INITIAL_SPEED_MPS, "fixed_delta_seconds": DT,
              "longitudinal_module_sha256": sha256(Path(inspect.getfile(blend_pedals)).read_bytes()).hexdigest(),
              "trials": {}, "summaries": {}}
    all_trials = []
    for role, anchor in fixture["roles"].items():
        rows = report["trials"][role] = {}
        for mode in ("coast", "regen"):
            rows[mode] = [trial(world, road_map, anchor, mode == "regen") for _ in range(2)]
            all_trials.extend(rows[mode])
            write_json(report_file, report)
        rates = {key: sum(row["average_deceleration_mps2"] for row in pair) / len(pair) for key, pair in rows.items()}
        report["summaries"][role] = {"deceleration_mps2_by_mode": rates,
                                      "additional_regenerative_deceleration_mps2": rates["regen"]-rates["coast"]}
    first = all_trials[0]
    same_wheels = all(item["wheel_configuration"] == first["wheel_configuration"]
                      and item["mass_kg"] == first["mass_kg"] for item in all_trials)
    speeds = [row["initial_speed_mps"] for row in all_trials]
    max_speed_spread = max(speeds) - min(speeds)
    contact_count = sum(len(row["contacts"]) for row in all_trials)
    report.update({"same_mass_and_wheel_settings": same_wheels, "initial_speed_spread_mps": max_speed_spread,
                   "test_contact_count": contact_count})
    report["passed"] = (same_wheels and max_speed_spread < .12 and contact_count == 0
                        and all(row["lane_maintained"] for row in all_trials))
    write_json(report_file, report)
    return report["passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    for field in ("cache", "opendrive", "fixture", "report"):
        parser.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text())
    if fixture["opendrive_sha256"] != sha256(args.opendrive.read_bytes()).hexdigest():
        raise ValueError("The grade world does not match its verified fixture inventory.")
    args.cache.mkdir(parents=True, exist_ok=True)
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(20.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    settings = world.get_settings()
    road_map = world.get_map()
    if (not road_map.name.endswith("/OpenDriveMap") or not settings.no_rendering_mode or not settings.synchronous_mode
            or abs((settings.fixed_delta_seconds or 0.) - DT) > .0001):
        raise ValueError("Generate the private fixed-step comparison world in a separate process first.")
    world.tick()
    if not compare(world, road_map, fixture, args.report):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
