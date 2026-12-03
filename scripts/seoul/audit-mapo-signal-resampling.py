"""Measure signal phase pixel support under angular resampling of one native camera view."""

import argparse
import json
from math import ceil, floor
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image

from _mapo_signal_image import COLORS, detectable_colors, hue_pixel_counts
from _output import write_json


EXCESS = 20


def measure(captures, widths):
    reference = json.loads((captures / "report.json").read_text())
    input_width, input_height = reference["resolution"]
    tag, = {row["traffic_light_label"] for row in reference["exposures"]}
    rgb, labels = {}, {}
    for color in COLORS:
        with Image.open(captures / f"{color.lower()}-rgb.png") as src:
            rgb[color] = src.convert("RGB")
        with Image.open(captures / f"{color.lower()}-semantic.png") as src:
            labels[color] = Image.fromarray((np.asarray(src) == tag).astype(np.uint8) * 255)
    results = []
    for width in widths:
        if not 0 < width <= input_width:
            raise ValueError("Choose positive resampling widths no larger than the original image.")
        height = round(width * input_height / input_width)
        size = width, height
        x0, y0, x1, y1 = reference["light_roi_pixels"]
        box = (floor(x0 * width / input_width), floor(y0 * height / input_height),
               ceil(x1 * width / input_width), ceil(y1 * height / input_height))
        samples, masks, colors = [], [], {}
        for color in COLORS:
            image = np.asarray(rgb[color].resize(size, Image.Resampling.BOX).crop(box), dtype=np.int16)
            mask = np.asarray(labels[color].resize(size, Image.Resampling.BOX).crop(box)) >= 128
            samples.append(image.max(axis=2))
            masks.append(mask)
            colors[color] = hue_pixel_counts(image, mask)
        brightness = np.stack(samples)
        common = np.logical_and.reduce(masks)
        bulbs = []
        for index, color in enumerate(COLORS):
            delta = brightness[index] - np.delete(brightness, index, axis=0).max(axis=0)
            y, x = np.where(common & (delta >= EXCESS))
            bulbs.append({"phase": color, "brighter_pixels": len(x),
                          "y_min_max_px": [int(y.min() + box[1]), int(y.max() + box[1])] if len(x) else None})
        separated = (all(row["brighter_pixels"] >= 8 for row in bulbs)
                     and all(a["y_min_max_px"][1] < b["y_min_max_px"][0] for a, b in zip(bulbs, bulbs[1:])))
        results.append({"resolution": list(size), "same_head_semantic_pixels": int(common.sum()),
                        "rgb_hue_counts_by_native_state": colors, "detectable_colors": detectable_colors(colors),
                        "distinct_bulb_positions": separated, "by_phase": bulbs})
    depths = [row["median_traffic_light_depth_m"] for row in reference["exposures"]
              if row["median_traffic_light_depth_m"] is not None]
    return {"scope": "Area-resampling of one native view. Camera pose, optics and world conditions are fixed in the source.",
            "fixture_sha256": reference["fixture_sha256"], "source_signal_id": reference["signal_id"],
            "source_resolution": reference["resolution"], "source_fov_deg": reference["horizontal_fov_deg"],
            "source_head_median_depth_m": median(depths) if depths else None,
            "source_shutter": reference.get("manual_shutter_speed"), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True)
    parser.add_argument("--width", type=int, action="append", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.captures, args.width)
    write_json(args.report, result)
    for row in result["results"]:
        print(row["resolution"], row["same_head_semantic_pixels"], row["detectable_colors"], row["distinct_bulb_positions"])


if __name__ == "__main__":
    main()
