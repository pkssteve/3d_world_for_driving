"""Measure and rebuild shifted joints between solid strokes in the Seoul GLB."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
import json
from math import ceil, floor
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree, get_coordinates, intersection, linestrings, points, union_all
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import substring

from centerline_fit import positions_along

GAPS = runpy.run_path(str(Path(__file__).with_name("repair-centerline-gaps.py")))
PAINT, YELLOW = GAPS["PAINT"], GAPS["YELLOW"]
STEP = .72
SCAN_WIDTH = 2.65
MIN_JOINT = .32


@dataclass
class Joint:
    axis: LineString
    stations: np.ndarray
    centers: np.ndarray
    normals: np.ndarray
    offsets: np.ndarray
    kinds: np.ndarray
    start: int
    end: int
    left: int
    right: int
    style: str
    step_m: float
    keeps_opening: bool = False

    @property
    def midpoint(self):
        return self.centers[(self.left + self.right) // 2]


def merge_intervals(intervals):
    merged = []
    for low, high in sorted(intervals):
        if high - low < .0006:
            continue
        if merged and low <= merged[-1][1] + .006:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    return [interval for interval in merged if interval[1] - interval[0] >= .036]


def classify(intervals):
    merged = merge_intervals(intervals)
    if len(merged) == 1 and .07 <= merged[0][1] - merged[0][0] <= .27:
        return sum(merged[0]) / 2, 1
    if len(merged) == 2:
        centers = [(low + high) / 2 for low, high in merged]
        if .15 <= centers[1] - centers[0] <= .36 and all(.06 <= hi - lo <= .235 for lo, hi in merged):
            return sum(centers) / 2, 2
    return (np.nan, 0 if not merged else -1)


def measure(centers, normals, actual, scan_width=SCAN_WIDTH):
    probes = linestrings(np.stack((centers - scan_width * normals, centers + scan_width * normals), axis=1))
    samples, rows = actual.query(probes, predicate="intersects")
    fragments = intersection(probes[samples], actual.geometries[rows])
    coords, fragments_index = get_coordinates(fragments, return_index=True)
    centers_index = samples[fragments_index]
    offsets = np.sum((coords - centers[centers_index]) * normals[centers_index], axis=1)
    lows = np.full(len(rows), np.inf)
    highs = np.full(len(rows), -np.inf)
    np.minimum.at(lows, fragments_index, offsets)
    np.maximum.at(highs, fragments_index, offsets)
    intervals = defaultdict(list)
    for sample, low, high in zip(samples, lows, highs, strict=True):
        if high - low >= .0006:
            intervals[int(sample)].append((low, high))
    signature = [classify(intervals[i]) if i in intervals else (np.nan, 0) for i in range(len(centers))]
    return tuple(np.asarray(column) for column in zip(*signature, strict=True))


def corridors(axes, solid):
    traces = solid.geometries
    _, matched = axes.tree.query(traces, predicate="dwithin", distance=2.4)
    picked = set(axes.way_ids[matched[axes.eligible[matched]]])
    chains = defaultdict(list)
    for index, way in enumerate(axes.way_ids):
        if axes.eligible[index] and way in picked:
            chains[int(way)].append(axes.segments[index])
    roads = {way: LineString([pieces[0][0], *(segment[1] for segment in pieces)])
             for way, pieces in chains.items()}
    ends = defaultdict(list)
    for way, line in roads.items():
        a, b = line.coords[0], line.coords[-1]
        ends[a].append((way, 0))
        ends[b].append((way, -1))
    remaining = set(roads)
    for way in sorted(roads):
        if way not in remaining:
            continue
        remaining.remove(way)
        coords = list(roads[way].coords)
        for reverse in (False, True):
            if reverse:
                coords.reverse()
            while len(ends[coords[-1]]) == 2:
                available = [(candidate, index) for candidate, index in ends[coords[-1]] if candidate in remaining]
                if len(available) != 1:
                    break
                candidate, end = available[0]
                segment = list(roads[candidate].coords)
                if end == -1:
                    segment.reverse()
                a, b = np.subtract(coords[-1], coords[-2]), np.subtract(segment[1], segment[0])
                if a @ b < .95 * np.linalg.norm(a) * np.linalg.norm(b):
                    break
                coords.extend(segment[1:])
                remaining.remove(candidate)
        path = LineString(coords)
        if path.length >= 11. and path.is_simple and not path.is_ring:
            yield path


def joints(axis, actual):
    stations = np.linspace(0., axis.length, ceil(axis.length / STEP) + 1)
    centers = positions_along(axis, stations)
    normals = GAPS["normals"](axis, stations)
    offsets, kinds = measure(centers, normals, actual)
    for left in range(4, len(stations) - 5):
        style = int(kinds[left])
        if style <= 0:
            continue
        right = left + 1
        while right < len(stations) - 5 and kinds[right] == 0 and stations[right] - stations[left] <= 16.:
            right += 1
        if right >= len(stations) - 5 or kinds[right] != style or stations[right] - stations[left] > 16.:
            continue
        before, after = slice(left - 3, left + 1), slice(right, right + 4)
        if not (np.all(kinds[before] == style) and np.all(kinds[after] == style)):
            continue
        a, b = offsets[before], offsets[after]
        if max(np.ptp(a), np.ptp(b)) > .34 or max(np.abs(a).max(), np.abs(b).max()) > 1.8:
            continue
        shift = abs(float(np.median(b) - np.median(a)))
        if shift < MIN_JOINT:
            continue
        start, end = left - 3, right + 3
        if kinds[start - 1] != style or kinds[end + 1] != style:
            continue
        while start > 1 and stations[left] - stations[start] < 6. and kinds[start - 2] == style:
            start -= 1
        while end < len(stations) - 2 and stations[end] - stations[right] < 6. and kinds[end + 2] == style:
            end += 1
        if max(abs(offsets[[start - 1, start, end, end + 1]])) > 1.8:
            continue
        yield Joint(axis, stations, centers, normals, offsets, kinds, start, end,
                    left, right, "solid" if style == 1 else "double_solid", shift)


def matched_survey(anchor, tangent, solid, styles, style):
    for number in solid.query(points([anchor])[0], predicate="dwithin", distance=1.22):
        if styles[number] != style:
            continue
        trace = solid.geometries[number]
        at = trace.project(points([anchor])[0])
        direction = positions_along(trace, np.array([at + 1., at - 1.]))
        delta = direction[0] - direction[1]
        if abs(delta @ tangent) >= .94 * np.linalg.norm(delta) and np.linalg.norm(delta) > .25:
            return True
    return False


def ease(distance):
    progress = np.clip(distance, 0., 1.)
    return progress * progress * (3. - 2. * progress)


def replacement(joint):
    start, end = joint.start, joint.end
    i = slice(start, end + 1)
    stations, centers, normals = joint.stations[i], joint.centers[i], joint.normals[i]
    left_span = .85 * (joint.stations[joint.left] - stations[0])
    right_span = .85 * (stations[-1] - joint.stations[joint.right])
    offset = (joint.offsets[start] * (1. - ease((stations - stations[0]) / left_span))
              + joint.offsets[end] * (1. - ease((stations[-1] - stations) / right_span)))
    shifted = centers + normals * offset[:, None]
    before, after = start - 1, end + 1
    leading = joint.centers[before] + joint.normals[before] * joint.offsets[before]
    trailing = joint.centers[after] + joint.normals[after] * joint.offsets[after]
    line = LineString([leading, *shifted, trailing]).simplify(.006)
    old = joint.offsets[i]
    lower = min(float(np.nanmin(old)) - .33, float(offset.min()) - .25)
    upper = max(float(np.nanmax(old)) + .33, float(offset.max()) + .25)
    window = Polygon([*(centers + normals * lower), *(centers + normals * upper)[::-1]])
    return line, window


def crossing_approaches(joint, path, cut, tiles, junctions):
    """Straighten either side while preserving the existing crossing opening."""
    if joint.right <= joint.left + 1:
        return None
    opening = LineString(joint.centers[joint.left:joint.right + 1])
    nearby = tiles.nearby(opening)
    crossing = PAINT["polygonal"](nearby["crosswalks"] + nearby["surveyed_crosswalks"]).buffer(.64)
    if not crossing.intersects(opening):
        return None
    left = path.project(Point(joint.centers[joint.left]))
    right = path.project(Point(joint.centers[joint.right]))
    if right - left < .65:
        return None
    sides = [substring(path, 0., left + .10), substring(path, right - .10, path.length)]
    strokes = []
    for side in sides:
        if len(junctions.query(side, predicate="dwithin", distance=1.55)):
            return None
        stroke, blocked = GAPS["supported_patch"](GAPS["Candidate"](side, joint.style, "crossing_approach"), tiles)
        if blocked:
            return None
        strokes.append(stroke)
    windows = union_all([side.buffer(3.7, cap_style="flat") for side in sides])
    return cut.intersection(windows).difference(crossing), union_all(strokes)


def make_edits(candidates, solid, styles, dashed, junctions, turn_zones, actual, tiles, stats):
    selected = []
    spatial = STRtree([LineString(row.centers[row.start:row.end+1]) for row in candidates])
    accepted = {}
    for number in sorted(range(len(candidates)), key=lambda n: -candidates[n].step_m):
        joint = candidates[number]
        path, cut = replacement(joint)
        if not (path.is_simple and cut.is_valid):
            stats["ambiguous_shape"] += 1
            continue
        involved = spatial.query(path, predicate="dwithin", distance=3.5)
        if any(cut.intersects(accepted[index]) for index in involved if index in accepted):
            stats["overlapping_candidate"] += 1
            continue
        # Both ends must match the same surveyed solid style and direction.
        for index in (joint.left, joint.right):
            anchor = joint.centers[index] + joint.normals[index] * joint.offsets[index]
            tangent = joint.normals[index, ::-1] * [1., -1.]
            if not matched_survey(anchor, tangent, solid, styles, joint.style):
                break
        else:
            if len(turn_zones.query(path, predicate="dwithin", distance=6.)):
                stats["junction_or_turn_area"] += 1
                continue
            if len(dashed.query(cut, predicate="dwithin", distance=.11)):
                stats["dashed_source"] += 1
                continue
            if len(junctions.query(path, predicate="dwithin", distance=3.2)):
                stroke, blocked = None, "junction_or_turn_area"
            else:
                stroke, blocked = GAPS["supported_patch"](GAPS["Candidate"](path, joint.style, "aligned_joint"), tiles)
            if blocked:
                crossing = crossing_approaches(joint, path, cut, tiles, junctions) if blocked in (
                    "junction_or_turn_area", "crosswalk", "outside_road") else None
                if crossing is None:
                    stats[blocked] += 1
                    continue
                cut, stroke = crossing
                joint.keeps_opening = True
            tiles_content = PAINT["polygonal"](actual.geometries[actual.query(cut, predicate="intersects")])
            removed = tiles_content.intersection(cut)
            # Cross-section styles at the two splice planes must agree with
            # the new stroke. This keeps the edges attached after a local cut.
            check = [joint.start, joint.end]
            measurements, measured_styles = measure(joint.centers[check], joint.normals[check], STRtree([stroke]))
            if (not np.all(measured_styles == joint.kinds[check])
                    or max(abs(measurements - joint.offsets[check])) > .048):
                stats["splice_uncertain"] += 1
                continue
            if removed.area < .2 or removed.area > stroke.area * 1.22:
                stats["paint_pattern_uncertain"] += 1
                continue
            accepted[number] = cut
            selected.append((joint, path, cut, stroke))
            continue
        stats["survey_style_uncertain"] += 1
    return selected


def write_tiles(tiles, edits, source, destination):
    patches = defaultdict(list)
    for _, _, cut, stroke in edits:
        for key in tiles.keys(cut.union(stroke)):
            tile = tiles.tiles.get(key)
            if tile is None:
                continue
            _, member, bounds = tile
            patches[member].append((cut.intersection(bounds), stroke.intersection(bounds)))
    with ZipFile(source) as previous, ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=5) as out:
        for member in sorted(set(previous.namelist()) | patches.keys()):
            if member not in patches:
                out.writestr(member, previous.read(member))
                continue
            old = PAINT["triangle_surface"](tiles.old_paint(member))
            cuts = union_all([cut for cut, _ in patches[member]])
            strokes = union_all([stroke for _, stroke in patches[member]])
            changed = old.difference(cuts).union(strokes)
            PAINT["write_layer"](tiles.scratch / "joint.glb", out, member, YELLOW, changed)
    return set(patches)


def verify(edits, final):
    records, failed = [], []
    for number, (joint, path, cut, _) in enumerate(edits):
        span = slice(joint.start - 1, joint.end + 2)
        xy, normal = joint.centers[span], joint.normals[span]
        after, kinds = measure(xy, normal, final)
        expected = 1 if joint.style == "solid" else 2
        left, right = joint.left - joint.start + 1, joint.right - joint.start + 1
        before = joint.offsets[span]
        required = np.full(len(kinds), expected)
        if joint.keeps_opening:
            required[left+1:right] = 0
        center = after[[left, right]] if joint.keeps_opening else after[left:right + 1]
        if not np.all(kinds == required) or np.max(np.abs(center)) > .18:
            failed.append(number)
            continue
        side_difference = abs(np.median(after[left-3:left+1]) - np.median(after[right:right+4]))
        if side_difference > joint.step_m - .08:
            failed.append(number)
            continue
        records.append({"coordinates": list(path.coords), "style": joint.style,
                        "offset_before_m": joint.step_m, "offset_after_m": float(side_difference),
                        "missing_before_m": float(np.count_nonzero(~np.isfinite(before)) * STEP),
                        "missing_after_m": float(np.count_nonzero(kinds == 0) * STEP),
                        "keeps_opening": joint.keeps_opening, "rewritten_length_m": path.length})
    return records, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "crosswalks", "yellow", "white", "traffic", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.world / "manifest.json").read_text())
    admin = PAINT["SURVEY"]["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    traces, styles = PAINT["REFERENCE"]["read_centerlines"](
        args.survey, PAINT["polygonal"](list(admin.values())), manifest["projection"])
    traces, source_styles = np.asarray(traces, dtype=object), np.asarray(styles)
    solid = STRtree(traces[source_styles != "dashed"])
    dashed = STRtree(traces[source_styles == "dashed"])
    source_styles = source_styles[source_styles != "dashed"]
    network = args.world / "seoul-motor-ways.zip"
    _, axes = PAINT["road_segments"](network)
    junctions, turn_zones = GAPS["network_junctions"](network, json.loads(args.traffic.read_text()))
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=args.output)))
        tiles = GAPS["TileGeometry"](args, stack, scratch)
        actual = GAPS["existing_triangle_index"](tiles)
        candidates = []
        stats = Counter()
        for axis in corridors(axes, solid):
            stats["road_corridors_checked"] += 1
            candidates.extend(joints(axis, actual))
        stats["shifted_joint_candidates"] = len(candidates)
        print(json.dumps(stats), flush=True)
        edits = make_edits(candidates, solid, source_styles, dashed, junctions, turn_zones, actual, tiles, stats)
        print(json.dumps({**stats, "local_rebuilds": len(edits)}), flush=True)
        final_path = args.output / "centerlines.zip"
        regions = STRtree(list(admin.values()))
        district_names = list(admin)
        while edits:
            changed = write_tiles(tiles, edits, args.yellow, final_path)
            with ZipFile(final_path) as new:
                full = []
                for member in new.namelist():
                    mesh = PAINT["tile_mesh"](new, member, scratch)
                    full.extend(GAPS["MESH_INDEX"](mesh.get(YELLOW)).geometries)
                assert new.testzip() is None
            records, failed = verify(edits, STRtree(full))
            if not failed:
                break
            stats["excluded_during_glb_readback"] += len(failed)
            print(f"Refining {len(failed)} shifted joints after GLB readback.", flush=True)
            rejected = set(failed)
            edits = [edit for i, edit in enumerate(edits) if i not in rejected]
        assert edits, "There were no supported displaced joints."
        for row in records:
            at = LineString(row["coordinates"]).interpolate(.5, normalized=True)
            owners = regions.query(at, predicate="covered_by")
            row["district"] = district_names[owners[0]] if len(owners) else None
        before = np.array([row["offset_before_m"] for row in records])
        after = np.array([row["offset_after_m"] for row in records])
        report = {**stats, "districts_checked": len(admin), "repaired_joints": len(records),
                  "changed_tiles": len(changed), "districts_repaired": len({r["district"] for r in records}),
                  "gapped_joints": sum(row["missing_before_m"] > 0 and not row["keeps_opening"] for row in records),
                  "crossing_openings_preserved": sum(row["keeps_opening"] for row in records),
                  "rewritten_length_m": round(sum(row["rewritten_length_m"] for row in records), 2),
                  "sampled_gap_length_before_m": round(sum(row["missing_before_m"] for row in records), 2),
                  "sampled_gap_length_after_m": round(sum(row["missing_after_m"] for row in records), 2),
                  "side_step_before_p50_m": round(float(np.median(before)), 3),
                  "side_step_after_p50_m": round(float(np.median(after)), 3),
                  "repairs": records}
        (args.output / "joint-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({k: v for k, v in report.items() if k != "repairs"}), flush=True)


if __name__ == "__main__":
    main()
