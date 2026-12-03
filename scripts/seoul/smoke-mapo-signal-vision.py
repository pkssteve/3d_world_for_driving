"""Verify a native signal's RGB phases and aligned semantic and depth returns."""

import argparse
from collections import Counter
import json
from math import atan2, degrees, hypot, isfinite, radians, tan
from pathlib import Path
from queue import Empty, Queue

import carla
import numpy as np
from PIL import Image

from _mapo_runtime import signal_inventory
from _mapo_signal_image import COLORS, detectable_colors, hue_pixel_counts
from _output import write_json


WIDTH, HEIGHT, FOV = 480, 270, 65.
CAMERAS = {"rgb": "sensor.camera.rgb", "semantic": "sensor.camera.semantic_segmentation",
           "depth": "sensor.camera.depth"}


def xyz(vector):
    return [vector.x, vector.y, vector.z]


def emitter_region(light):
    actor = light.get_transform()
    ground = np.asarray(xyz(actor.location))
    shapes = []
    observed_boxes = []
    for box in light.get_light_boxes():
        center = np.asarray(xyz(box.location))
        nearby = np.linalg.norm(center[:2] - ground[:2]) < 25.
        transform = carla.Transform() if nearby else actor
        vertices = box.get_world_vertices(transform)
        heights = [vertex.z - ground[2] for vertex in vertices]
        observed_boxes.append({"native_center_m": center.tolist(), "interpreted_as_world_space": bool(nearby),
                               "lowest_height_m": min(heights), "highest_height_m": max(heights)})
        if min(heights) > 2.:
            shapes.extend(vertices)
    if not shapes:
        # The procedural actor uses a pole-mounted head. Search above the ground actor box when no bulbs are exposed.
        prior = carla.BoundingBox(carla.Location(actor.location.x, actor.location.y, actor.location.z + 5.8),
                                  carla.Vector3D(3., 3., 1.6))
        return prior.get_world_vertices(carla.Transform()), observed_boxes, "pole-height search region"
    return shapes, observed_boxes, "native elevated emitter boxes"


def camera_pose(light, stop, network, use_emitters, view, width, height, field_of_view):
    initial = network.get_waypoint_xodr(stop.road_id, stop.lane_id, stop.s - 13.)
    if initial is None or stop.lane_id >= 0:
        raise ValueError("The vision test requires an upstream camera pose on a negative-ID lane.")
    location = initial.transform.location
    location.z += 2.25
    if use_emitters:
        vertices, observed_boxes, target_source = emitter_region(light)
    else:
        vertices = light.bounding_box.get_world_vertices(light.get_transform())
        observed_boxes, target_source = [], "actor bounding box"
    anchor_coords = np.asarray([xyz(vertex) for vertex in vertices]).mean(axis=0)
    if view == "opposite":
        location.x = 2. * anchor_coords[0] - location.x
        location.y = 2. * anchor_coords[1] - location.y
    offset = anchor_coords - xyz(location)
    pitch = degrees(atan2(offset[2], hypot(*offset[:2])))
    yaw = degrees(atan2(offset[1], offset[0]))
    pose = carla.Transform(location, carla.Rotation(pitch=pitch, yaw=yaw))
    camera_from_world = np.asarray(pose.get_inverse_matrix())
    coords = np.asarray([[*xyz(vertex), 1.] for vertex in vertices]) @ camera_from_world.T
    if np.any(coords[:, 0] <= 0.):
        raise ValueError("The projected signal bounds must lie in front of the camera.")
    focal = width / (2. * tan(radians(field_of_view / 2.)))
    u = width / 2. + focal * coords[:, 1] / coords[:, 0]
    v = height / 2. - focal * coords[:, 2] / coords[:, 0]
    roi = [max(0, int(u.min()) - 7), max(0, int(v.min()) - 7), min(width, int(u.max()) + 8), min(height, int(v.max()) + 8)]
    if roi[2] <= roi[0] or roi[3] <= roi[1]:
        raise ValueError("The projected source signal must have a positive image region.")
    return pose, roi, anchor_coords.tolist(), observed_boxes, target_source


def spawn_cameras(world, pose, postprocess, shutter, width, height, field_of_view):
    spawned, streams = {}, {}
    try:
        for flavor, name in CAMERAS.items():
            blueprint = world.get_blueprint_library().find(name)
            for key, value in (("image_size_x", width), ("image_size_y", height), ("fov", field_of_view), ("sensor_tick", 0.)):
                blueprint.set_attribute(key, str(value))
            if blueprint.has_attribute("enable_postprocess_effects"):
                blueprint.set_attribute("enable_postprocess_effects", "true" if postprocess and flavor == "rgb" else "false")
            if shutter is not None and flavor == "rgb":
                for key, value in (("exposure_mode", "manual"), ("iso", "100"), ("fstop", "1.0"),
                                   ("shutter_speed", str(shutter))):
                    blueprint.set_attribute(key, value)
            sensor = world.spawn_actor(blueprint, pose)
            spawned[flavor] = sensor
            queue = Queue()
            streams[flavor] = queue
            sensor.listen(queue.put)
    except Exception:
        for sensor in spawned.values():
            sensor.stop()
            sensor.destroy()
        raise
    return spawned, streams


def retrieve(world, streams, light, color):
    light.set_state(getattr(carla.TrafficLightState, color))
    commanded = world.tick()
    records = {key: {} for key in streams}
    for _ in range(14):
        frame = world.tick()
        if str(light.get_state()) != color:
            raise ValueError(f"The actor changed unexpectedly during the {color} capture.")
        for key, queue in streams.items():
            try:
                image = queue.get(timeout=.25)
                while True:
                    if image.frame >= commanded + 2:
                        records[key][image.frame] = image
                    image = queue.get_nowait()
            except Empty:
                continue
        complete = set.intersection(*(set(images) for images in records.values()))
        if complete:
            tick = min(complete)
            return tick, {key: images[tick] for key, images in records.items()}
    raise TimeoutError(f"No aligned RGB, semantic and depth frames during {color} through tick {frame}.")


def image_bgra(image):
    return np.frombuffer(image.raw_data, dtype=np.uint8).reshape((image.height, image.width, 4))


def measure_frames(images, roi, color, directory):
    x0, y0, x1, y1 = roi
    rgbs = image_bgra(images["rgb"])[:, :, 2::-1]
    semantics = image_bgra(images["semantic"])[:, :, 2]
    raw_depth = image_bgra(images["depth"]).astype(np.uint32)
    depth_m = (raw_depth[:, :, 2] + raw_depth[:, :, 1] * 256 + raw_depth[:, :, 0] * 65536) * (1000. / 16777215.)
    cropped = rgbs[y0:y1, x0:x1].astype(np.int16)
    cropped_tags = semantics[y0:y1, x0:x1]
    tag = int(carla.CityObjectLabel.TrafficLight)
    light = cropped_tags == tag
    counts = hue_pixel_counts(cropped, light)
    pixels = depth_m[y0:y1, x0:x1][light]
    key = color.lower()
    Image.fromarray(rgbs).save(directory / f"{key}-rgb.png")
    Image.fromarray(semantics).save(directory / f"{key}-semantic.png")
    np.save(directory / f"{key}-depth-metres.npy", depth_m.astype(np.float32))
    return {"recorded_color": color, "traffic_light_label": tag, "traffic_light_pixels_in_region": int(light.sum()),
            "matched_hue_pixels": counts, "native_tag_counts": dict(Counter(cropped_tags.ravel().tolist())),
            "median_traffic_light_depth_m": float(np.median(pixels)) if pixels.size else None}


def capture(world, network, inventory, source, light, directory, report, args, view):
    expected = inventory[light.get_opendrive_id()]
    stops = [wp for wp in light.get_stop_waypoints() if wp is not None and wp.road_id == expected["road_id"]]
    if len(stops) != 1:
        raise ValueError("Use the isolated one-lane signal approach for the vision test.")
    pose, area, target, boxes, target_source = camera_pose(light, stops[0], network, args.aim_at_emitters, view,
                                                         args.width, args.height, args.horizontal_fov)
    report.update(fixture_sha256=source["fixture_sha256"], signal_id=light.get_opendrive_id(), camera_location_m=xyz(pose.location),
                  camera_rotation_deg=[pose.rotation.pitch, pose.rotation.yaw, pose.rotation.roll], lamp_box_center_m=target,
                  light_roi_pixels=area, resolution=[args.width, args.height], horizontal_fov_deg=args.horizontal_fov,
                  native_emitter_boxes=boxes, camera_target_source=target_source, viewing_side=view,
                  rgb_postprocess_effects=args.rgb_postprocess, manual_shutter_speed=args.manual_shutter_speed,
                  exposures=[])
    sensors, streams = spawn_cameras(world, pose, args.rgb_postprocess, args.manual_shutter_speed,
                                     args.width, args.height, args.horizontal_fov)
    prior = light.get_state()
    frozen = light.is_frozen()
    light.freeze(True)
    try:
        for color in COLORS:
            frame, images = retrieve(world, streams, light, color)
            result = measure_frames(images, area, color, directory)
            report["exposures"].append({"frame": frame, **result})
            write_json(directory / "report.json", report)
    finally:
        for sensor in sensors.values():
            sensor.stop()
            sensor.destroy()
        light.set_state(prior)
        light.freeze(frozen)
        world.tick()
    report["color_detectable"] = detectable_colors({row["recorded_color"]: row["matched_hue_pixels"]
                                                      for row in report["exposures"]})
    report["passed"] = (all(report["color_detectable"].values())
                        and all(row["median_traffic_light_depth_m"] is not None for row in report["exposures"]))
    write_json(directory / "report.json", report)
    return report["passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--source-inventory", type=Path, required=True)
    parser.add_argument("--signal-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aim-at-emitters", action="store_true")
    parser.add_argument("--rgb-postprocess", action="store_true")
    parser.add_argument("--both-sides", action="store_true")
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--horizontal-fov", type=float, default=FOV, help="Camera horizontal field of view in degrees.")
    parser.add_argument("--manual-shutter-speed", type=float, help="RGB manual shutter denominator with ISO 100 and f/1.")
    args = parser.parse_args()
    if args.width <= 0 or args.height <= 0 or not 0. < args.horizontal_fov < 180.:
        parser.error("Choose a positive image size and horizontal field of view below 180 degrees.")
    if args.manual_shutter_speed is not None and (not args.rgb_postprocess or not isfinite(args.manual_shutter_speed)
            or args.manual_shutter_speed <= 0.):
        parser.error("Choose a positive manual shutter denominator with RGB postprocessing enabled.")
    source = json.loads(args.source_inventory.read_text())
    client = carla.Client("127.0.0.1", args.port)
    client.set_timeout(20.)
    if not client.set_files_base_folder(str(args.cache.resolve())):
        raise ValueError("CARLA rejected the workspace cache.")
    world = client.get_world()
    network, settings = world.get_map(), world.get_settings()
    if not network.name.endswith("/OpenDriveMap") or settings.no_rendering_mode or not settings.synchronous_mode:
        raise ValueError("Generate the intended isolated visible synchronous fixture first.")
    inventory = {row["id"]: row for row in source["source_signals"]}
    observed, lights = signal_inventory(world, network, source, inventory)
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"scope": "Static aligned CARLA signal imagery from one isolated approach.",
              "native_actor_inventory": observed, "passed": False}
    write_json(args.output / "report.json", report)
    if not observed["passed"] or args.signal_id not in lights:
        raise ValueError("Native actor/approach registration failed for the source fixture.")
    if args.both_sides:
        outcomes = {}
        for view in ("approach", "opposite"):
            target = args.output / view
            target.mkdir()
            outcomes[view] = capture(world, network, inventory, source, lights[args.signal_id],
                                     target, dict(report), args, view)
        report["views"] = outcomes
        report["passed"] = outcomes["approach"]
        write_json(args.output / "report.json", report)
        passed = report["passed"]
    else:
        passed = capture(world, network, inventory, source, lights[args.signal_id], args.output, report, args, "approach")
    if not passed:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
