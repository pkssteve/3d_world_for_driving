"""Restore double centerlines at a reviewed divided-road transition."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point
from shapely.ops import substring

from centerline_fit import positions_along

JOINTS = runpy.run_path(str(Path(__file__).with_name("realign-centerline-joints.py")))
GAPS, PAINT, YELLOW = (JOINTS[key] for key in ("GAPS", "PAINT", "YELLOW"))


def load_roads(network, needed):
    with ZipFile(network) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        entries = (json.loads(raw) for raw in rows)
        roads = {entry["id"]: entry for entry in entries if entry["id"] in needed}
    if set(roads) != needed:
        raise ValueError("The reviewed OSM roads do not match this source snapshot.")
    return roads


def corridor(roads, ways, oneway):
    pieces = [roads[way] for way in ways]
    for piece in pieces:
        tags = piece["tags"]
        if ((tags.get("oneway") == "yes") != oneway
                or tags.get("layer", "0") not in ("0", "+0", "-0")
                or tags.get("bridge") not in (None, "no")
                or tags.get("tunnel") not in (None, "no")):
            raise ValueError(f"The direction or level of road {piece['id']} changed.")
    coords = list(pieces[0]["xy_m"])
    for piece in pieces[1:]:
        if coords[-1] != piece["xy_m"][0]:
            raise ValueError("Reviewed segments no longer share an endpoint.")
        coords.extend(piece["xy_m"][1:])
    return LineString(coords)


def indices(tiles, path):
    triangles = []
    for key in tiles.keys(path.buffer(4)):
        tile = tiles.tiles.get(key)
        if tile:
            triangles.extend(GAPS["MESH_INDEX"](tiles.old_paint(tile[1])).geometries)
    return STRtree(triangles)


def profiles(axis, stations, layer):
    centers = positions_along(axis, stations)
    normals = GAPS["normals"](axis, stations)
    return JOINTS["measure"](centers, normals, layer, scan_width=3.65)


def add_double_line(tiles, axis, begin, end, half_width, junctions, survey, *, anchored_start):
    points = np.linspace(begin, end, int((end - begin) / .4) + 2)
    ends = points[[0, -1]] if anchored_start else points[[-1]]
    known, styles = profiles(axis, ends, indices(tiles, substring(axis, begin, end)))
    if not np.all(styles == 2) or max(abs(known)) >= .45:
        raise ValueError("The overlapping two-stripe anchors changed.")
    for distance in ends:
        at = axis.interpolate(distance)
        if not len(survey.query(at, predicate="dwithin", distance=4.)):
            raise ValueError("Missing nearby municipal double-line endpoints.")
    offsets = np.interp(points, ends, known)
    centers = positions_along(axis, points) + GAPS["normals"](axis, points) * offsets[:, None]
    line = LineString(centers)
    if len(junctions.query(line, predicate="dwithin", distance=3.)):
        raise ValueError("The new stripe would cover a motor-road junction opening.")
    stroke, problem = GAPS["supported_patch"](
        GAPS["Candidate"](line, "double_solid", "reviewed_divided_transition"), tiles,
        asphalt_seam_m2=.001, preserve_crossing=True)
    if problem:
        raise ValueError(f"The proposed centerline at {line.centroid.wkt} failed the {problem} test.")
    cut = substring(axis, begin, end).buffer(half_width, cap_style="flat")
    return line, cut, stroke


def rendered_layer(archive, tiles, route):
    rows = []
    for key in tiles.keys(route.buffer(4)):
        tile = tiles.tiles.get(key)
        if tile:
            result = PAINT["tile_mesh"](archive, tile[1], tiles.scratch)
            rows.extend(GAPS["MESH_INDEX"](result.get(YELLOW)).geometries)
    return STRtree(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "crosswalks", "yellow", "white", "traffic", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    network = args.world / "seoul-motor-ways.zip"
    roads = load_roads(network, {202072530, 1282088177, 1282088178, 172059022})
    north = corridor(roads, [202072530], False)
    south = corridor(roads, [1282088177, 1282088178], False)
    split = corridor(roads, [172059022], True)
    local = union_all([north, south, split]).buffer(12)
    projection = json.loads((args.world / "manifest.json").read_text())["projection"]
    survey, labels = PAINT["REFERENCE"]["read_centerlines"](args.survey, local, projection)
    double = STRtree([line for line, label in zip(survey, labels, strict=True) if label == "double_solid"])
    junctions, _ = GAPS["network_junctions"](network, json.loads(args.traffic.read_text()))
    result = args.output / "centerlines.zip"
    with ExitStack() as stack:
        temporary = Path(stack.enter_context(TemporaryDirectory(dir=args.output)))
        tiles = GAPS["TileGeometry"](args, stack, temporary)
        edits = [
            (None, *add_double_line(tiles, north, 8.6, 18.7, 3.7, junctions, double, anchored_start=False)),
            (None, *add_double_line(tiles, south, 150.3, 194.0, 1.55, junctions, double, anchored_start=True)),
        ]
        # The marked remnants here straddle the axis of the confirmed one-way
        # carriageway. The nearby two-way crossroad has its own separate paint.
        section = substring(split, 13.3, 47.8)
        mask = section.buffer(3.65, cap_style="flat")
        existing = indices(tiles, section)
        paint = union_all(existing.geometries[existing.query(mask, predicate="intersects")])
        removed = paint.intersection(mask)
        if not 7. < removed.area < 16.:
            raise ValueError("The retained one-way paint no longer matches the reviewed geometry.")
        edits.append((None, section, mask, Point().buffer(0)))
        changed = JOINTS["write_tiles"](tiles, edits, args.yellow, result)
        report = {}
        with ZipFile(result) as patched:
            if patched.testzip() is not None:
                raise ValueError("Damaged output archive.")
            for label, axis, first, last in (("bridge_end", north, 8.8, 18.6), ("four_lane_seam", south, 150.5, 193.8)):
                stations = np.arange(first, last, .4)
                before, old_kinds = profiles(axis, stations, indices(tiles, axis))
                after, new_kinds = profiles(axis, stations, rendered_layer(patched, tiles, axis))
                neighborhood = tiles.nearby(substring(axis, first, last).buffer(.2))
                crossing = PAINT["polygonal"](neighborhood["crosswalks"] + neighborhood["surveyed_crosswalks"])
                checked = np.array([crossing.distance(axis.interpolate(station)) > .94 for station in stations])
                if crossing.is_empty:
                    checked[:] = True
                if np.any(new_kinds[checked] != 2) or np.max(np.abs(after[checked])) > .32:
                    raise ValueError(f"Centerline readback failed at {label}: {after.tolist()}")
                report[label] = {
                    "reviewed_length_m": round(last - first, 2),
                    "double_line_samples_before": int(np.count_nonzero((old_kinds == 2) & checked)),
                    "double_line_samples_after": int(np.count_nonzero(checked)),
                    "crossing_samples_excluded": int(np.count_nonzero(~checked)),
                    "max_abs_offset_before_m": round(float(np.max(np.abs(before[old_kinds == 2]))), 3),
                    "max_abs_offset_after_m": round(float(np.max(np.abs(after[checked]))), 3),
                }
            readback = rendered_layer(patched, tiles, section)
            if union_all(readback.geometries).intersection(mask.buffer(-.012)).area > .01:
                raise ValueError("Removed stripe was still present after reading the mesh.")
        report["one_way_removed_yellow_m2"] = round(removed.area, 3)
        report["tiles_changed"] = sorted(changed)
        (args.output / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
