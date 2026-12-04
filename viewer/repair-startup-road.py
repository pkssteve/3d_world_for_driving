"""Rebuild the two approaches visible from the explorer's actual starting camera."""

import argparse
from collections import defaultdict
from contextlib import ExitStack
import json
from math import ceil
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree, union_all
from shapely.affinity import translate
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring

HERE = Path(__file__).resolve().parent
JOINT = runpy.run_path(str(HERE / "realign-centerline-joints.py"))
P, G = JOINT["PAINT"], JOINT["GAPS"]
YELLOW, WHITE = P["YELLOW"], P["WHITE"]


def road_for_camera(world, view):
    with ZipFile(world / "seoul-motor-ways.zip") as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            row = json.loads(raw)
            if row["id"] == view["road"]:
                break
        else:
            raise ValueError("The startup road is missing from the world graph.")
    tags = row["tags"]
    if (tags.get("lanes") != "4" or tags.get("oneway", "no") not in ("no", "0", "false")
            or tags.get("layer", "0") != "0" or tags.get("bridge", "no") != "no"):
        raise ValueError("Review the startup road profile before applying a four-lane correction.")
    axis = LineString(row["xy_m"]).simplify(.35)
    x, _, z = view["position"]
    cx, cz = view["crossing"]
    if axis.project(Point(x, -z)) > axis.project(Point(cx, -cz)):
        axis = LineString(list(axis.coords)[::-1])
    eye = axis.project(Point(x, -z))
    crossing = axis.project(Point(cx, -cz))
    assert 0 < eye < crossing < axis.length
    return axis, float(P["PAVE"]["width"](tags)), eye, crossing


def reference_intervals(source, projection, axis, half_width):
    traces, styles = P["REFERENCE"]["read_centerlines"](
        source, axis.buffer(half_width + .7, cap_style="flat"), projection)
    intervals = []
    for trace, style in zip(traces, styles, strict=True):
        joints = np.array(trace.coords)
        stations = [axis.project(Point(xy)) for xy in joints]
        a, b = min(stations), max(stations)
        if b - a < 8. or (b - a) / trace.length < .90:
            continue
        # A center marking may be several metres off the modeled axis. Require
        # the same longitudinal direction, distance and sustained road support.
        probes = JOINT["positions_along"](trace, np.linspace(0., trace.length, 9))
        if max(Point(xy).distance(axis) for xy in probes) > half_width - .30:
            continue
        intervals.append((a, b, style, trace))
    intervals.sort(key=lambda entry: entry[:2])
    if not intervals or any(x[1] > y[0] + .05 for x, y in zip(intervals, intervals[1:])):
        raise ValueError("The survey does not define distinct marking intervals on the startup road.")
    return intervals


def paint_profile(axis, stations, actual, half_width):
    # The whole carriageway has to be read. A narrow search would confuse a
    # displaced dividing line with an unpainted stretch of road.
    return JOINT["measure"](JOINT["positions_along"](axis, stations), G["normals"](axis, stations), actual,
                            scan_width=half_width + .12)


def read_shapes(tiles, layer, region, overridden=None):
    archive = overridden or (tiles.yellow if layer == YELLOW else tiles.white)
    selected = []
    for key in tiles.keys(region):
        tile = tiles.tiles.get(key)
        if tile:
            mesh = P["tile_mesh"](archive, tile[1], tiles.scratch).get(layer)
            index = G["MESH_INDEX"](mesh)
            selected.extend(index.geometries[index.query(region, predicate="intersects")])
    return STRtree(selected)


def centered_plan(tiles, axis, intervals, actual, half_width):
    plans = []
    for start, end, style, survey in intervals:
        if style == "dashed":
            continue
        path = substring(axis, start, end)
        probes = np.linspace(start + .32, end - .32, ceil(path.length / .55))
        shifts, kinds = paint_profile(axis, probes, actual, half_width)
        # The two portions that already follow the road still serve as
        # references for the section across the crossing and farther ahead.
        expected = 2 if style == "double_solid" else 1
        if np.count_nonzero(kinds) < len(probes) * .65 or np.any(kinds < 0) and np.mean(kinds < 0) > .09:
            raise ValueError("The rendered stripes have no clear association with the surveyed interval.")
        if np.mean(kinds == expected) > .95 and np.max(np.abs(shifts[kinds == expected])) < .20:
            continue
        stroke = P["REFERENCE"]["stripe_geometry"](path, style)
        planned_area = stroke.area
        cut = substring(axis, max(0., start - .48), min(axis.length, end + .48)).buffer(half_width - .38, cap_style="flat")
        nearby = tiles.nearby(cut)
        ground = P["polygonal"](nearby["ground"]).buffer(-.005)
        raised = P["polygonal"](nearby["raised"]).buffer(.03)
        crossing = P["polygonal"](nearby["surveyed_crosswalks"] + nearby["crosswalks"]).buffer(.65)
        objects = P["polygonal"]([triangle for name in ("Buildings", "Water", "Rail", "Sidewalk")
                                 for triangle in nearby[name]]).buffer(.012)
        stroke = stroke.intersection(ground).difference(union_all([raised, crossing, objects]))
        cut = cut.difference(raised)
        if stroke.area < .91 * planned_area:
            raise ValueError("The common axis would leave the supported road for this yellow stretch.")
        plans.append((cut, stroke, start, end, style, survey))
    return plans


def clear_lane_dashes(tiles, axis, plans, half_width):
    area = union_all([stroke for _, stroke, *_ in plans]).buffer(4.1)
    track = read_shapes(tiles, WHITE, area)
    shapes = P["polygonal"](track.geometries)
    changes, duplicates = [], 0
    centerline = union_all([stroke for _, stroke, *_ in plans])
    for white in P["SURVEY"]["parts"](shapes):
        if not white.intersects(centerline.buffer(.24)):
            continue
        ring = np.asarray(white.minimum_rotated_rectangle.exterior.coords)[:4]
        directions = np.roll(ring, -1, axis=0) - ring
        sizes = np.linalg.norm(directions, axis=1)
        tangent = directions[np.argmax(sizes)] / sizes.max()
        station = axis.project(white.centroid)
        normal = G["normals"](axis, np.array([station]))[0]
        if not (1.2 <= sizes.max() <= 5.5 and sizes.min() < .28 and abs(tangent @ normal) < .16):
            raise ValueError("A conflicting white marking is not a longitudinal lane dash.")
        old_center = JOINT["positions_along"](axis, np.array([station]))[0]
        (_, _, _, _, _, survey), = [plan for plan in plans if plan[2] <= station <= plan[3]]
        offset = np.asarray(survey.interpolate(survey.project(Point(old_center))).coords[0]) - old_center
        shift = -np.sign(offset @ normal) * half_width / 2 * normal
        moved = translate(white, xoff=float(shift[0]), yoff=float(shift[1]))
        nearby = tiles.nearby(moved)
        crossing = P["polygonal"](nearby["crosswalks"] + nearby["surveyed_crosswalks"]).buffer(.64)
        forbidden = P["polygonal"](nearby["raised"] + nearby["Buildings"] + nearby["Sidewalk"]).buffer(.025)
        other_paint = shapes.difference(white)
        blocked = {
            "ground": not P["polygonal"](nearby["ground"]).buffer(-.004).covers(moved),
            "crossing": moved.intersects(crossing),
            "obstacle": moved.intersects(forbidden),
        }
        if any(blocked.values()):
            raise ValueError(f"White dash at road station {station:.2f}m conflicts with {blocked}.")
        if moved.intersects(other_paint.buffer(.09)):
            if moved.intersection(other_paint.buffer(.16)).area < .60 * moved.area:
                raise ValueError(f"White dash at road station {station:.2f}m would cross nearby paint.")
            duplicates += 1
            moved = Polygon()
        changes.append((white.buffer(.004), moved))
    return changes, duplicates


def write_layer(tiles, layer, edits, source, destination):
    patches = defaultdict(list)
    for cut, put in edits:
        for key in tiles.keys(cut.union(put)):
            tile = tiles.tiles.get(key)
            if tile:
                _, member, bounds = tile
                local = cut.intersection(bounds), put.intersection(bounds)
                if not all(shape.is_empty for shape in local):
                    patches[member].append(local)
    with ZipFile(source) as previous, ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=5) as output:
        for member in sorted(set(previous.namelist()) | patches.keys()):
            if member not in patches:
                output.writestr(member, previous.read(member))
                continue
            before = P["triangle_surface"](P["tile_mesh"](previous, member, tiles.scratch).get(layer))
            cuts, puts = (union_all([pair[i] for pair in patches[member]]) for i in (0, 1))
            result = before.difference(cuts).union(puts)
            assert P["write_layer"](tiles.scratch / "focus.glb", output, member, layer, result)
    return sorted(patches)


def readings(axis, track, eye, crossing, intervals, width):
    def span(a, b):
        samples = np.arange(a, b + .00001, .22)
        offsets, kinds = paint_profile(axis, samples, track, width / 2)
        visible = offsets[np.isfinite(offsets)]
        return (float(np.median(visible)) if len(visible) else None,
                float(np.max(np.abs(visible))) if len(visible) else None,
                round(float(np.count_nonzero(kinds == 0) * .22), 3))
    first = next(item for item in intervals if item[0] < eye < item[1])
    next_paint = next(item for item in intervals if item[0] > crossing)
    near = span(crossing - 12.5, crossing - 6.1)
    far = span(next_paint[0] + .6, next_paint[0] + 7.)
    rear = span(first[0] + 1.6, eye)
    return {"front_near_offset_m": near[0], "front_far_offset_m": far[0],
            "front_lateral_difference_m": abs(near[0] - far[0]),
            "rear_max_offset_m": rear[1], "rear_gap_length_sampled_m": rear[2]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "view", "survey", "crosswalks", "yellow", "white", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    view = json.loads(args.view.read_text())
    manifest = json.loads((args.world / "manifest.json").read_text())
    axis, width, eye, crossing = road_for_camera(args.world, view)
    intervals = reference_intervals(args.survey, manifest["projection"], axis, width / 2)
    region = axis.buffer(width / 2 + .8)
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=args.output)))
        tiles = G["TileGeometry"](args, stack, scratch)
        original = read_shapes(tiles, YELLOW, region)
        before = readings(axis, original, eye, crossing, intervals, width)
        edits = centered_plan(tiles, axis, intervals, original, width / 2)
        white_edits, white_duplicates = clear_lane_dashes(tiles, axis, edits, width / 2)
        yellow_path, white_path = args.output / "centerlines.zip", args.output / "white-lanes.zip"
        yellow_tiles = write_layer(tiles, YELLOW, [(cut, put) for cut, put, *_ in edits], args.yellow, yellow_path)
        white_tiles = write_layer(tiles, WHITE, white_edits, args.white, white_path)
        with ZipFile(yellow_path) as yellow, ZipFile(white_path) as white:
            assert yellow.testzip() is None and white.testzip() is None
            final_yellow = read_shapes(tiles, YELLOW, region, yellow)
            final_white = read_shapes(tiles, WHITE, region, white)
        after = readings(axis, final_yellow, eye, crossing, intervals, width)
        opening = np.arange(crossing - 3.2, crossing + 3.25, .24)
        _, opening_paint = paint_profile(axis, opening, final_yellow, width / 2)
        assert np.all(opening_paint == 0), "The startup crosswalk must stay open."
        assert after["front_lateral_difference_m"] < .06
        assert after["rear_max_offset_m"] < .08 and after["rear_gap_length_sampled_m"] == 0.
        verified_spans = []
        for _, _, start, end, style, _ in edits:
            stations = np.arange(start + .85, end - .85, .22)
            offset, kinds = paint_profile(axis, stations, final_yellow, width / 2)
            assert np.all(kinds == (2 if style == "double_solid" else 1))
            assert np.abs(offset).max() < .08
            verified_spans.append({"start_from_camera_m": start - eye, "end_from_camera_m": end - eye,
                                   "samples": len(stations), "max_offset_m": float(np.abs(offset).max())})
        rendered_yellow = P["polygonal"](final_yellow.geometries)
        added = rendered_yellow.difference(P["polygonal"](original.geometries).buffer(.004))
        clearance = tiles.nearby(added)
        crossing_shape = P["polygonal"](clearance["crosswalks"] + clearance["surveyed_crosswalks"]).buffer(.62)
        overlap = {
            "yellow_on_crosswalk_m2": added.intersection(crossing_shape).area,
            "yellow_on_white_m2": added.intersection(P["polygonal"](final_white.geometries)).area,
            "yellow_outside_ground_m2": added.difference(P["polygonal"](clearance["ground"])).area,
        }
        assert max(overlap.values()) < .012, overlap
        report = {"view": view, "road_axis": list(axis.coords), "camera_station_m": eye,
                  "crossing_station_m": crossing, "road_width_m": width,
                  "before": before, "after": after, **overlap,
                  "crosswalk_clearance_sampled_m": round(float(opening[-1] - opening[0]), 2),
                  "survey_intervals": [{"start_m": a - eye, "end_m": b - eye, "style": style}
                                       for a, b, style, _ in intervals],
                  "realigned_intervals": len(edits), "yellow_tiles": yellow_tiles,
                  "readback_spans": verified_spans,
                  "shifted_lane_dashes": len(white_edits) - white_duplicates,
                  "redundant_lane_dashes": white_duplicates, "white_tiles": white_tiles}
        (args.output / "startup-road-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
