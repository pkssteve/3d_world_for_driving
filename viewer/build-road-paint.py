"""Build both surveyed marking layers against the same Seoul road geometry."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from functools import lru_cache
import json
from math import ceil
from multiprocessing import get_context
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree, distance, line_interpolate_point, linestrings, union_all
from shapely.geometry import LineString, Point, box
from shapely.ops import substring

from centerline_fit import RoadAxes, fitted_centerline

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "seoul"
REFERENCE = runpy.run_path(str(SCRIPTS / "apply-mapo-surveyed-markings.py"))
PAVE = runpy.run_path(str(Path(__file__).with_name("build-traffic-routes.py")))
SURVEY = PAVE["SURVEY"]
READ = SURVEY["read_glb"]
WHITE = "RoadLine"
YELLOW = "CenterLineYellow"
GRID = .002


def road_segments(path):
    segments, widths = [], []
    modeled, limits, eligible, ids = [], [], [], []
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            record = json.loads(raw)
            tags = record["tags"]
            if (tags.get("bridge") not in (None, "no") or tags.get("tunnel") not in (None, "no")
                    or tags.get("layer", "0") not in ("0", "+0", "-0")):
                continue
            points = record["xy_m"]
            pairs = [(a, b) for a, b in zip(points, points[1:]) if a != b]
            segments.extend(pairs)
            width = PAVE["width"](tags)
            widths.extend([width / 2 + .45] * len(pairs))
            if not pairs:
                continue
            # Use the same simplification as the road surface exporter.
            axis = list(LineString(points).simplify(.35).coords)
            pieces = [(a, b) for a, b in zip(axis, axis[1:]) if a != b]
            lanes = tags.get("lanes")
            symmetric_lanes = lanes in ("2", "4", "6", "8") or lanes is None and width <= 8.
            suitable = (symmetric_lanes and tags.get("oneway", "no") in ("no", "0", "false")
                        and tags["highway"] in ("primary", "secondary", "tertiary", "residential",
                                                "unclassified", "living_street"))
            modeled.extend(pieces)
            limits.extend([min(3.1, width * .42)] * len(pieces))
            eligible.extend([suitable] * len(pieces))
            ids.extend([record["id"]] * len(pieces))
    pairs = np.asarray(segments)
    tangent = pairs[:, 1] - pairs[:, 0]
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    modeled = np.asarray(modeled)
    directions = modeled[:, 1] - modeled[:, 0]
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    axes = RoadAxes(STRtree(linestrings(modeled)), directions, np.array(limits),
                    modeled, np.array(eligible), np.array(ids))
    return (STRtree(linestrings(pairs)), tangent, np.asarray(widths)), axes


def aligned_sections(trace, network, follow_curves=False):
    """Keep longitudinal segments beside the local ground-road centerline."""
    count = max(2, ceil(trace.length / 2.2))
    step = trace.length / count
    stations = (np.arange(count) + .5) * step
    at = line_interpolate_point(trace, stations)
    after = line_interpolate_point(trace, stations + step * .4)
    before = line_interpolate_point(trace, stations - step * .4)
    tangent = np.array([(a.x - b.x, a.y - b.y) for a, b in zip(after, before, strict=True)])
    tangent /= np.maximum(.01, np.linalg.norm(tangent, axis=1))[:, None]
    tree, directions, widths = network
    samples, edges = tree.query(at, predicate="dwithin", distance=26.)
    parallel = np.abs(np.sum(tangent[samples] * directions[edges], axis=1)) >= .86
    samples, edges = samples[parallel], edges[parallel]
    close = distance(at[samples], tree.geometries[edges]) <= widths[edges]
    allowed = np.zeros(count, dtype=bool)
    allowed[samples[close]] = True
    if follow_curves:
        # A photographed curve can turn away from either straight source link
        # inside a junction. Fill only short, bracketed direction gaps. The
        # rendered strip is still clipped to the paved surface and crossings.
        gaps = np.flatnonzero(np.diff(np.r_[False, ~allowed, False]))
        for start, stop in zip(gaps[::2], gaps[1::2], strict=True):
            if start == 0 or stop == count or (stop-start)*step > 12.:
                continue
            dot = abs(tangent[start-1] @ tangent[stop])
            if .45 < dot < .994:
                allowed[start:stop] = True
    limits = np.flatnonzero(np.diff(np.r_[False, allowed, False]))
    return [(start * step, stop * step) for start, stop in zip(limits[::2], limits[1::2], strict=True)
            if (stop - start) * step >= 2.0]


def polygonal(rows):
    return union_all(rows, grid_size=GRID).buffer(0)


def triangle_surface(entry, height=None):
    tree = SURVEY["mesh_index"](entry, None if height is None else
        lambda faces: np.max(np.abs(faces[:, :, 1] - height), axis=1) < .003)
    return polygonal(tree.geometries)


def tile_mesh(archive, member, scratch):
    if member not in archive.NameToInfo:
        return {}
    target = scratch / "input.glb"
    target.write_bytes(archive.read(member))
    return READ(target)


def paint_source(path, area, projection):
    yellow, yellow_styles = REFERENCE["read_centerlines"](path, area, projection)
    white, white_styles = REFERENCE["read_centerlines"](path, area, projection,
        category_code=b"006", marking_styles={"001": "solid", "002": "dashed"})
    lines, styles = yellow + white, yellow_styles + white_styles
    return STRtree(lines), styles, len(yellow)


def follow_survey_curve(trace):
    points = np.asarray(trace.coords)
    if len(points) < 3:
        return trace, 0
    edges = np.diff(points, axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    direction = edges / np.maximum(lengths[:, None], .001)
    dot = np.sum(direction[:-1] * direction[1:], axis=1)
    candidates = (.78 < dot) & (dot < .998) & (np.minimum(lengths[:-1], lengths[1:]) >= .8)
    if not candidates.any():
        return trace, 0
    fitted = [points[0]]
    for i, point in enumerate(points[1:-1], 1):
        if not candidates[i-1]:
            fitted.append(point)
            continue
        # Keep the survey vertices close and preserve separate tapers and
        # tight corner markings. Each curve stays inside its adjacent chords.
        span = min(1.45, lengths[i-1]*.28, lengths[i]*.28)
        start = point - direction[i-1]*span
        end = point + direction[i]*span
        fitted.extend((1-t)**2*start + 2*(1-t)*t*point + t*t*end for t in (0.,.25,.50,.75,1.))
    fitted.append(points[-1])
    return LineString(fitted), int(candidates.sum())


def center_paint_source(source, roads, protected=frozenset(), region=None):
    tree, styles, white_start = source
    white = STRtree(tree.geometries[white_start:])
    in_region = None if region is None else set(tree.query(region, predicate="intersects"))
    fitted = []
    before, applied = [], []
    moved = 0
    for index, trace in enumerate(tree.geometries[:white_start]):
        if index in protected or in_region is not None and index not in in_region:
            fitted.append(trace)
            continue
        result, measurements = fitted_centerline(trace, roads, white)
        fitted.append(result)
        if measurements is None:
            continue
        original_gap, movement = measurements
        before.append(original_gap)
        applied.append(movement)
        moved += 1
    original = np.concatenate(before) if before else np.array([])
    shifts = np.concatenate(applied) if applied else np.array([])
    report = {"survey_centerline_parts": white_start, "adjusted_centerline_parts": moved,
              "adjusted_samples": len(shifts), "fully_centered_samples": len(original)}
    if len(original):
        report["fully_centered_samples_original_offset_p95_m"] = round(float(np.quantile(original, .95)), 3)
    if len(shifts):
        report["adjustment_p95_m"] = round(float(np.quantile(shifts, .95)), 3)
    return (STRtree(fitted + list(tree.geometries[white_start:])), styles, white_start), report


def crossed_regressions(path):
    metrics = {"crossing_side_offset_difference_m": .08, "average_absolute_center_offset_m": .08,
               "relative_heading_difference_degrees": 2.}
    report = json.loads(path.read_text())
    return [row for row in report["locations"] if any(
        row["after"][metric] > row["before"][metric] + threshold
        for metric, threshold in metrics.items()
    )]


def protect_crossing_approaches(source, locations):
    tree, _, yellow_end = source
    protections = set()
    for location in locations:
        x, z = location["center"]
        protections.update(int(index) for index in tree.query(Point(x, -z), predicate="dwithin", distance=23.)
                           if index < yellow_end)
    # Restore complete surveyed features and rebuild all tiles they touch.
    # Replacing a circle cut from the output could create a new kink at its rim.
    extent = union_all([tree.geometries[index].buffer(3.4) for index in protections])
    return protections, extent


def clipped_paint(envelope, road, forbidden, tree, white_start, painted, stats, preserved_yellow=None):
    shapes = {YELLOW: [], WHITE: []}
    for index in tree.query(envelope.buffer(.24), predicate="intersects"):
        if preserved_yellow is not None and index < white_start:
            continue
        stroke = painted(int(index))
        if stroke is None or stroke.is_empty:
            stats["unaligned_tile_line_parts"] += 1
            continue
        local = stroke.intersection(envelope)
        clipped = local.intersection(road).difference(forbidden)
        if not clipped.is_empty:
            shapes[YELLOW if index < white_start else WHITE].append(clipped)
    yellow = polygonal(shapes[YELLOW]) if preserved_yellow is None else preserved_yellow
    white = polygonal(shapes[WHITE]).difference(yellow.buffer(.24))
    return {YELLOW: yellow, WHITE: white}


def write_layer(target, archive, member, name, geometry):
    layers = SURVEY["empty_layers"]()
    layers[name].surface(geometry, .035 if name == YELLOW else .037)
    if not layers[name].indices:
        return False
    SURVEY["write_glb"](target, layers, "Seoul Metropolitan Government and OSM contributors")
    archive.write(target, member)
    target.unlink()
    return True


def check(paint, road, crosswalk, stats, label):
    yellow, white = paint[YELLOW], paint[WHITE]
    visible = white.union(yellow)
    if visible.is_empty:
        return
    stats[f"{label}_painted_m2"] += visible.area
    stats[f"{label}_mixed_colour_overlap_m2"] += yellow.intersection(white).area
    stats[f"{label}_outside_ground_m2"] += visible.difference(road).area
    stats[f"{label}_crosswalk_overlap_m2"] += visible.intersection(crosswalk).area


PAINT_CONTEXT = None


@lru_cache(maxsize=3600)
def painted(index):
    source, network, refine_white = PAINT_CONTEXT
    tree, styles, white_start = source
    trace = tree.geometries[index]
    sections = aligned_sections(trace, network, refine_white and index >= white_start)
    if not sections:
        return None
    whole = REFERENCE["stripe_geometry"](trace, styles[index])
    if sections[0][0] == 0. and abs(sections[0][1] - trace.length) < .001:
        return whole
    mask = polygonal([substring(trace, start, end).buffer(.42, cap_style="flat") for start, end in sections])
    return whole.intersection(mask)


def build_bundle(job):
    args, bundle, rows, directory = job
    source, _, _ = PAINT_CONTEXT
    tree, _, white_start = source
    counts = Counter()
    written_paths = {colour: directory / f"{bundle}-{colour}.zip" for colour in (YELLOW, WHITE)}
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=directory)))

        def enter(path, mode="r"):
            return stack.enter_context(ZipFile(path, mode, compression=ZIP_DEFLATED, compresslevel=5))

        world = enter(args.world / bundle)
        old_yellow, old_white, crossings = (enter(f) for f in (args.old_yellow, args.old_white, args.crosswalks))
        written = {colour: enter(path, "w") for colour, path in written_paths.items()}
        for row in rows:
            member = row["path"]
            envelope = box(*row["bounds_m"])
            if not len(tree.query(envelope.buffer(.24))) and member not in old_yellow.NameToInfo and member not in old_white.NameToInfo:
                continue
            base = tile_mesh(world, member, scratch)
            ground = triangle_surface(base["Road"], .007)
            raised = polygonal(SURVEY["mesh_index"](base["Road"],
                lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) >= .003).geometries)
            crossing = triangle_surface(tile_mesh(crossings, member, scratch).get("Crosswalk"))
            crossing = crossing.union(triangle_surface(base.get("Crosswalk"))).buffer(.62, quad_segs=3)
            forbidden = polygonal([crossing.buffer(.007), raised.buffer(.025),
                *(triangle_surface(base.get(name)).buffer(.025) for name in ("Buildings", "Water", "Rail"))])
            old = {YELLOW: triangle_surface(tile_mesh(old_yellow, member, scratch).get(YELLOW)),
                   WHITE: triangle_surface(tile_mesh(old_white, member, scratch).get(WHITE))}
            paint = clipped_paint(envelope, ground.buffer(-.006, join_style="mitre"),
                forbidden, tree, white_start, painted, counts, old[YELLOW] if args.refine_white_only else None)
            for label, geometry in paint.items():
                if label == YELLOW and args.refine_white_only:
                    if member in old_yellow.NameToInfo:
                        written[YELLOW].writestr(member, old_yellow.read(member))
                        counts[f"{label}_tiles"] += 1
                    continue
                if write_layer(scratch / "output.glb", written[label], member, label, geometry):
                    counts[f"{label}_tiles"] += 1
            check(old, ground, crossing, counts, "before")
            # Audit the triangles that the viewer can actually load.
            output = {colour: triangle_surface(tile_mesh(archive, member, scratch).get(colour))
                      for colour, archive in written.items()}
            check(output, ground, crossing, counts, "updated")
            if args.refine_white_only:
                for label, shapes in (("before", old), ("updated", output)):
                    line = shapes[WHITE]
                    counts[f"{label}_white_m2"] += line.area
                    counts[f"{label}_white_outside_road_m2"] += line.difference(ground).area
                    counts[f"{label}_white_crosswalk_m2"] += line.intersection(crossing).area
                counts["white_added_m2"] += output[WHITE].difference(old[WHITE]).area
                counts["white_removed_m2"] += old[WHITE].difference(output[WHITE]).area
            counts["inspected_tiles"] += 1
    print(f"{bundle}: {counts['inspected_tiles']} tiles", flush=True)
    return written_paths, counts


def main():
    global PAINT_CONTEXT
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("world", "survey", "crosswalks", "old-yellow", "old-white", "output"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--review-report", type=Path, action="append", default=[])
    p.add_argument("--reuse-paint", type=Path)
    p.add_argument("--refine-white-only", action="store_true")
    p.add_argument("--jobs", type=int, default=1)
    args = p.parse_args()
    if args.jobs < 1:
        p.error("--jobs must be positive")
    if args.reuse_paint and not args.review_report:
        p.error("--reuse-paint requires a --review-report")
    if args.reuse_paint and args.reuse_paint.resolve() == args.output.resolve():
        p.error("Use separate directories for the source and reviewed paint")
    manifest = json.loads((args.world / "manifest.json").read_text())
    admin = SURVEY["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    source = paint_source(args.survey, polygonal(list(admin.values())), manifest["projection"])
    network, axes = road_segments(args.world / "seoul-motor-ways.zip")
    regressions = {row["id"]: row for report in args.review_report for row in crossed_regressions(report)}
    regressions = list(regressions.values())
    protected, patch_area = protect_crossing_approaches(source, regressions)
    by_bundle = {}
    for row in manifest["tiles"]:
        if "Road" in row["layers"] and (not args.reuse_paint or patch_area.intersects(box(*row["bounds_m"]))):
            by_bundle.setdefault(row["bundle"], []).append(row)
    region = None if not args.reuse_paint else union_all([
        box(*row["bounds_m"]).buffer(3.4) for rows in by_bundle.values() for row in rows
    ])
    if args.refine_white_only:
        tree, styles, white_start = source
        curves = [follow_survey_curve(trace) for trace in tree.geometries[white_start:]]
        fit_report = {"white_survey_parts": len(curves),
                      "white_curved_parts": sum(corners > 0 for _, corners in curves),
                      "white_refined_vertices": sum(corners for _, corners in curves)}
        source = STRtree(list(tree.geometries[:white_start]) + [line for line, _ in curves]), styles, white_start
    else:
        source, fit_report = center_paint_source(source, axes, protected, region)
    fit_report["protected_centerline_parts"] = len(protected)
    fit_report["reviewed_crossing_ids"] = [row["id"] for row in regressions]
    print(json.dumps(fit_report), flush=True)
    PAINT_CONTEXT = source, network, args.refine_white_only
    directory = args.output
    directory.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with ExitStack() as stack:
        temporary = Path(stack.enter_context(TemporaryDirectory(dir=directory)))
        jobs = [(args, bundle, rows, temporary) for bundle, rows in sorted(by_bundle.items())]
        if args.jobs > 1:
            pool = stack.enter_context(ProcessPoolExecutor(max_workers=args.jobs, mp_context=get_context("fork")))
            built = pool.map(build_bundle, jobs)
        else:
            built = map(build_bundle, jobs)
        outputs = {colour: stack.enter_context(ZipFile(directory / filename, "w",
            compression=ZIP_DEFLATED, compresslevel=5)) for colour, filename in
            ((YELLOW, "centerlines.zip"), (WHITE, "white-lanes.zip"))}
        if args.reuse_paint:
            rebuilt = {row["path"] for rows in by_bundle.values() for row in rows}
            for colour, output in outputs.items():
                with ZipFile(args.reuse_paint / Path(output.filename).name) as earlier:
                    for member in earlier.namelist():
                        if member not in rebuilt:
                            output.writestr(member, earlier.read(member))
                            counts[f"{colour}_tiles"] += 1
        for files, stats in built:
            counts.update(stats)
            for colour, package in files.items():
                with ZipFile(package) as archive:
                    for member in archive.namelist():
                        outputs[colour].writestr(member, archive.read(member))
    for filename, label in (("centerlines.zip", YELLOW), ("white-lanes.zip", WHITE)):
        with ZipFile(directory / filename) as output:
            assert output.testzip() is None and len(output.namelist()) == counts[f"{label}_tiles"]
    stats = {name: round(value, 5) if isinstance(value, float) else value for name, value in counts.items()}
    stats["districts_in_world" if args.reuse_paint else "districts_processed"] = len(admin)
    stats.update(fit_report)
    assert stats.get("updated_mixed_colour_overlap_m2", 0.) < .05
    outside = "updated_white_outside_road_m2" if args.refine_white_only else "updated_outside_ground_m2"
    assert stats.get(outside, 0.) < .05
    (directory / "marking-verification.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    main()
