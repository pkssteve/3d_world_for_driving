"""Compare the rendered yellow divider on both sides of mapped crossings."""

import argparse
from collections import Counter
from functools import lru_cache
import json
from math import atan, degrees
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from shapely.geometry import LineString, Point, box

from centerline_fit import positions_along

# Shared GLB reader and triangle assembly used by the road paint compiler.
import runpy
PAINT = runpy.run_path(str(Path(__file__).with_name("build-road-paint.py")))


def source_axes(archive, ids):
    with ZipFile(archive) as source, source.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            row = json.loads(raw)
            if row["id"] in ids:
                yield row["id"], LineString(row["xy_m"]).simplify(.35)


def inspect_stripe(paint, probe, center, normal):
    match = probe.intersection(paint)
    intervals = [match] if match.geom_type == "LineString" else getattr(match, "geoms", ())
    offsets = []
    for interval in intervals:
        if interval.geom_type == "LineString" and interval.length >= .025:
            point = np.array(interval.interpolate(.5, normalized=True).coords[0])
            offsets.append(float((point - center) @ normal))
    offsets.sort(key=abs)
    if not offsets:
        return None
    # Two close intervals are the two strokes of one double-yellow divider.
    if len(offsets) >= 2 and abs(offsets[1] - offsets[0]) <= .38:
        return (offsets[0] + offsets[1]) / 2
    return offsets[0]


def measure(axis, center, channel):
    station = axis.project(center)
    if min(station, axis.length - station) < 9.:
        return {}
    values = np.r_[np.arange(-19., -2.9, .45), np.arange(3., 19.01, .45)]
    values = values[(station + values > .4) & (station + values < axis.length - .4)]
    centers = positions_along(axis, station + values)
    tangent = positions_along(axis, station + values + .45) - positions_along(axis, station + values - .45)
    tangent /= np.maximum(.01, np.linalg.norm(tangent, axis=1))[:, None]
    normal = tangent[:, ::-1] * [-1., 1.]
    offsets = {}
    for i, (at, xy, n) in enumerate(zip(values, centers, normal, strict=True)):
        offset = inspect_stripe(channel, LineString([xy - n * 3.4, xy + n * 3.4]), xy, n)
        if offset is not None:
            offsets[i] = (float(at), offset)
    return offsets


def pair(before, after):
    common = sorted(before.keys() & after.keys())
    sides = [[i for i in common if before[i][0] * side > 0.] for side in (-1, 1)]
    # Compare at identical stations, taking the nearest available span on each
    # side of the intersection. A short dash alone cannot define a heading.
    selected = [sorted(side, key=lambda i: abs(before[i][0]))[:12] for side in sides]
    if min(map(len, selected)) < 5:
        return None
    record = {}
    for label, offsets in (("before", before), ("after", after)):
        summaries, tangents = [], []
        for indices in selected:
            at, offset = np.array([offsets[i] for i in indices]).T
            trend = np.polyfit(at, offset, 1)[0]
            summaries.append(float(np.median(offset)))
            tangents.append(degrees(atan(trend)))
        record[label] = {"crossing_side_offset_difference_m": abs(summaries[0] - summaries[1]),
                         "average_absolute_center_offset_m": float(np.mean(np.abs(summaries))),
                         "relative_heading_difference_degrees": abs(tangents[0] - tangents[1]),
                         "side_offsets_m": summaries}
    return record


def audited_outcomes(sites, axes, before, after, size, scratch):
    @lru_cache(maxsize=48)
    def load(kind, x, y):
        archive = before if kind == "before" else after
        member = f"tiles/tile_{x}_{y}.glb"
        mesh = PAINT["tile_mesh"](archive, member, scratch)
        return PAINT["SURVEY"]["mesh_index"](mesh.get(PAINT["YELLOW"]))

    results, sample_availability = [], Counter()
    for site in sites:
        if site["road"] not in axes:
            continue
        x, z = site["center"]
        y = -z
        window = box(x - 23., y - 23., x + 23., y + 23.)
        extent = [int((x - 23) // size), int((y - 23) // size),
                  int((x + 23) // size), int((y + 23) // size)]
        offsets = {}
        for kind in ("before", "after"):
            triangles = []
            for col in range(extent[0], extent[2] + 1):
                for row in range(extent[1], extent[3] + 1):
                    index = load(kind, col, row)
                    triangles.extend(index.geometries[index.query(window, predicate="intersects")])
            offsets[kind] = measure(axes[site["road"]], Point(x, y), PAINT["polygonal"](triangles))
        for label in ("before", "after"):
            sides = {np.sign(at) for at, _ in offsets[label].values()}
            if len(sides) == 2:
                sample_availability[label] += 1
        record = pair(offsets["before"], offsets["after"])
        if record is not None:
            results.append({"id": site["id"], "district": site["district"], "center": site["center"], **record})
    return results, dict(sample_availability)


def summarize(records, metric, threshold=.08):
    a = np.array([row["before"][metric] for row in records])
    b = np.array([row["after"][metric] for row in records])
    return {"before_p50": round(float(np.median(a)), 3), "after_p50": round(float(np.median(b)), 3),
            "before_p95": round(float(np.quantile(a, .95)), 3),
            "after_p95": round(float(np.quantile(b, .95)), 3),
            "improved": int(np.count_nonzero(a - b > threshold)),
            "worsened": int(np.count_nonzero(b - a > threshold)),
            "threshold": threshold}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "crossings", "before", "after", "report"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    sites = json.loads(args.crossings.read_text())
    size = json.loads((args.world / "manifest.json").read_text())["tile_size_m"]
    axes = dict(source_axes(args.world / "seoul-motor-ways.zip", {s["road"] for s in sites}))
    with ZipFile(args.before) as before, ZipFile(args.after) as after, TemporaryDirectory() as folder:
        records, availability = audited_outcomes(sites, axes, before, after, size, Path(folder))
    assert records, "No comparable centerline samples on both sides of crossings"
    report = {"crossings_checked": len(sites), "crossings_with_paint_on_both_sides": availability,
              "crossings_with_matching_probe_stations": len(records),
              "side_offset_difference_m": summarize(records, "crossing_side_offset_difference_m"),
              "absolute_center_offset_m": summarize(records, "average_absolute_center_offset_m"),
              "side_heading_difference_degrees": summarize(records, "relative_heading_difference_degrees", 2.),
              "mapo_default_crossing": next((row for row in records if row["id"] == "06-0000000910"), None),
              "locations": records}
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key != "locations"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
