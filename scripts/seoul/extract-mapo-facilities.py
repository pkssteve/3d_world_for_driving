"""Project Seoul's signal-mount and pedestrian inventories to the Mapo-gu extent."""

import argparse
from collections import Counter
import csv
import math
from pathlib import Path

from openpyxl import load_workbook
from pyproj import Transformer
from shapely.geometry import Point

from _district_geo import PROJECTION, local_boundary
from _output import write_json


MOUNTS_URL = "https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do"
PEDESTRIAN_URL = "https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do"


def district_points(root, signals, pedestrian, crossing_crs):
    layers = {"signal_mounts": [], "crosswalk_centers": [], "pedestrian_signals": []}
    counts = Counter()
    mount_projection = Transformer.from_crs(5186, PROJECTION, always_xy=True)
    crossing_projection = Transformer.from_crs(crossing_crs, PROJECTION, always_xy=True)
    seen = set()

    def add(name, projection, raw_x, raw_y, identifier):
        try:
            x, y = projection.transform(float(raw_x), float(raw_y))
        except (ValueError, TypeError):
            counts[f"{name}_invalid"] += 1
            return
        if not (math.isfinite(x) and math.isfinite(y)):
            counts[f"{name}_invalid"] += 1
            return
        if not root.covers(Point(x, y)):
            counts[f"{name}_outside"] += 1
            return
        pair = name, round(x, 2), round(y, 2)
        if pair in seen:
            counts[f"{name}_duplicate_position"] += 1
            return
        seen.add(pair)
        counts[f"{name}_inside"] += 1
        layers[name].append({"x": round(x, 3), "y": round(y, 3), "id": str(identifier)})

    with signals.open(encoding="cp949", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"X좌표", "Y좌표", "부착대관리번호"} <= set(reader.fieldnames or ()):
            raise ValueError("The Seoul signal-mount CSV lacks required coordinates or ID.")
        for row in reader:
            add("signal_mounts", mount_projection, row["X좌표"], row["Y좌표"], row["부착대관리번호"])

    workbook = load_workbook(pedestrian, read_only=True, data_only=True)
    try:
        for sheet, name in (("횡단보도", "crosswalk_centers"), ("보행등", "pedestrian_signals")):
            sheet_rows = workbook[sheet].iter_rows(min_row=4, values_only=True)
            header = next(sheet_rows)
            xindex, yindex = header.index("X좌표"), header.index("Y좌표")
            for row in sheet_rows:
                if len(row) > max(xindex,yindex) and isinstance(row[1], int):
                    add(name, crossing_projection, row[xindex], row[yindex], row[3])
    finally:
        workbook.close()

    if not all(layers.values()):
        raise ValueError("At least one inventory contains no features inside Mapo-gu.")
    return layers, dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--signals", type=Path, required=True)
    parser.add_argument("--crossings", type=Path, required=True)
    parser.add_argument("--crossing-crs", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output.")
    layers, counts = district_points(local_boundary(args.boundary), args.signals, args.crossings, args.crossing_crs)
    write_json(args.output, {"projection": PROJECTION, "counts": counts, "features": layers,
                             "sources": {"signal_mounts": {"url": MOUNTS_URL, "crs": "EPSG:5186"},
                                         "pedestrian": {"url": PEDESTRIAN_URL, "crs": args.crossing_crs}},
                             "coordinate_origin": "south/north axes correspond to the district's shared mesh frame"})
    print({layer:len(values) for layer,values in layers.items()}, flush=True)


if __name__ == "__main__":
    main()
