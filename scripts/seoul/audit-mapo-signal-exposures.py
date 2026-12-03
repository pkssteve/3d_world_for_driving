"""Verify that native RGB phase exposures activate separate bulbs of one aligned head."""

import argparse
import json
from math import radians, tan
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from _output import write_json


STATES = ("red", "yellow", "green")
SIGNAL_EXCESS = 20


def world_metres(source, x, y, distance):
    import carla

    width, height = source["resolution"]
    focal = width / (2. * tan(radians(source["horizontal_fov_deg"] / 2.)))
    local = np.column_stack((distance, (x + .5 - width / 2.) * distance / focal,
                             -(y + .5 - height / 2.) * distance / focal, np.ones(len(x))))
    pitch, yaw, roll = source["camera_rotation_deg"]
    pose = carla.Transform(carla.Location(*source["camera_location_m"]), carla.Rotation(pitch, yaw, roll))
    return (local @ np.asarray(pose.get_matrix()).T)[:, :3]


def save_points(path, points):
    with path.open("x") as stream:
        stream.write(f"ply\nformat ascii 1.0\nelement vertex {len(points)}\nproperty float x\nproperty float y\n"
                     "property float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\n"
                     "property uchar signal_phase\nend_header\n")
        for position, color, phase in points:
            values = [*(f"{coordinate:.6f}" for coordinate in position), *(str(value) for value in color), str(phase)]
            stream.write(" ".join(values) + "\n")


def measure(path, point_cloud=None):
    source = json.loads((path / "report.json").read_text())
    x0, y0, x1, y1 = source["light_roi_pixels"]
    tag, = {row["traffic_light_label"] for row in source["exposures"]}
    images = np.stack([np.asarray(Image.open(path / f"{state}-rgb.png"), dtype=np.int16)[y0:y1, x0:x1]
                       for state in STATES])
    masks = [np.asarray(Image.open(path / f"{state}-semantic.png"))[y0:y1, x0:x1] == tag for state in STATES]
    overlap = np.logical_and.reduce(masks)
    brightness = images.max(axis=3)
    depths = [np.load(path / f"{state}-depth-metres.npy", allow_pickle=False)[y0:y1, x0:x1] for state in STATES]
    optical = []
    points = []
    for index, state in enumerate(STATES):
        difference = brightness[index] - np.delete(brightness, index, axis=0).max(axis=0)
        y, x = np.where((difference >= SIGNAL_EXCESS) & overlap)
        if len(x):
            peak = int(np.argmax(difference[y, x]))
            v, u = int(y[peak]), int(x[peak])
            sample = {"strongest_pixel_xy": [x0 + u, y0 + v], "strongest_8bit_brightness_excess": int(difference[v, u]),
                      "rgb_at_pixel_across_red_yellow_green": images[:, v, u].tolist(),
                      "median_y_px": float(np.median(y) + y0), "y_min_max_px": [int(y.min() + y0), int(y.max() + y0)],
                      "median_distance_m": float(np.median(depths[index][y, x]))}
            if point_cloud is not None:
                positions = world_metres(source, x + x0, y + y0, depths[index][y, x])
                sample.update(reconstructed_median_world_xyz_m=np.median(positions, axis=0).tolist(),
                              reconstructed_z_min_max_m=[float(positions[:, 2].min()), float(positions[:, 2].max())])
                points.extend((position, color, index) for position, color in zip(positions, images[index, y, x], strict=True))
        else:
            sample = {"y_min_max_px": None}
        optical.append({"state": state, "uniquely_brighter_head_pixels": len(x), **sample})
    separated = (all(row["uniquely_brighter_head_pixels"] >= 8 for row in optical)
                 and all(a["y_min_max_px"][1] < b["y_min_max_px"][0] for a, b in zip(optical, optical[1:])))
    consistency = float(max(abs(first[overlap] - second[overlap]).max() for first, second in zip(depths, depths[1:]))) if overlap.any() else None
    if point_cloud is not None:
        save_points(point_cloud, points)
    return {"scope": "Static native camera comparison of the same traffic light head across three commanded phases.",
            "fixture_sha256": source["fixture_sha256"], "signal_id": source["signal_id"], "view": source.get("viewing_side"),
            "roi_xyxy": [x0, y0, x1, y1], "aligned_head_pixels": int(overlap.sum()), "phase_brightness_excess_floor": SIGNAL_EXCESS,
            "head_depth_max_pairwise_difference_m": consistency, "distinct_vertical_bulb_positions": separated,
            "combined_hue_threshold_passed": all(source["color_detectable"].values()), "phases": optical,
            "reconstructed_traffic_light_points": len(points) if point_cloud is not None else None}


def save_sheet(capture, result, file):
    area = result["roi_xyxy"]
    width, height = (area[2] - area[0]) * 5, (area[3] - area[1]) * 5
    sheet = Image.new("RGB", (3 * (width + 22) + 12, height + 52), (237, 240, 244))
    draw = ImageDraw.Draw(sheet)
    for index, state in enumerate(STATES):
        x = 16 + index * (width + 22)
        image = Image.open(capture / f"{state}-rgb.png").crop(area).resize((width, height), Image.Resampling.NEAREST)
        sheet.paste(image, (x, 33))
        draw.text((x, 12), state.capitalize(), fill=(20, 32, 47))
    sheet.save(file)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--sheet", type=Path)
    parser.add_argument("--point-cloud", type=Path, help="Optional metric world point cloud from aligned depth.")
    args = parser.parse_args()
    result = measure(args.captures, args.point_cloud)
    write_json(args.report, result)
    if args.sheet is not None:
        save_sheet(args.captures, result, args.sheet)
    print(result["view"], result["distinct_vertical_bulb_positions"], result["combined_hue_threshold_passed"])


if __name__ == "__main__":
    main()
