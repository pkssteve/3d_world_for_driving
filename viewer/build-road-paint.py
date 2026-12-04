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
from shapely.geometry import box
from shapely.ops import substring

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
            widths.extend([PAVE["width"](tags) / 2 + .45] * len(pairs))
    pairs = np.asarray(segments)
    tangent = pairs[:, 1] - pairs[:, 0]
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    return STRtree(linestrings(pairs)), tangent, np.asarray(widths)


def aligned_sections(trace, network):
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


def clipped_paint(envelope, road, forbidden, tree, white_start, painted, stats):
    shapes = {YELLOW: [], WHITE: []}
    for index in tree.query(envelope, predicate="intersects"):
        stroke = painted(int(index))
        if stroke is None or stroke.is_empty:
            stats["unaligned_tile_line_parts"] += 1
            continue
        local = stroke.intersection(envelope)
        clipped = local.intersection(road).difference(forbidden)
        if not clipped.is_empty:
            shapes[YELLOW if index < white_start else WHITE].append(clipped)
    yellow = polygonal(shapes[YELLOW])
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
    source, network = PAINT_CONTEXT
    tree, styles, _ = source
    trace = tree.geometries[index]
    sections = aligned_sections(trace, network)
    if not sections:
        return None
    whole = REFERENCE["stripe_geometry"](trace, styles[index])
    if sections[0][0] == 0. and abs(sections[0][1] - trace.length) < .001:
        return whole
    mask = polygonal([substring(trace, start, end).buffer(.42, cap_style="flat") for start, end in sections])
    return whole.intersection(mask)


def build_bundle(job):
    args, bundle, rows, directory = job
    source, _ = PAINT_CONTEXT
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
            if not len(tree.query(envelope)) and member not in old_yellow.NameToInfo and member not in old_white.NameToInfo:
                continue
            base = tile_mesh(world, member, scratch)
            ground = triangle_surface(base["Road"], .007)
            raised = polygonal(SURVEY["mesh_index"](base["Road"],
                lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) >= .003).geometries)
            crossing = triangle_surface(tile_mesh(crossings, member, scratch).get("Crosswalk"))
            crossing = crossing.union(triangle_surface(base.get("Crosswalk"))).buffer(.62, quad_segs=3)
            forbidden = polygonal([crossing, raised.buffer(.025),
                *(triangle_surface(base.get(name)).buffer(.025) for name in ("Buildings", "Water", "Rail"))])
            paint = clipped_paint(envelope, ground.buffer(-.006, join_style="mitre"),
                forbidden, tree, white_start, painted, counts)
            for label, geometry in paint.items():
                if write_layer(scratch / "output.glb", written[label], member, label, geometry):
                    counts[f"{label}_tiles"] += 1
            old = {YELLOW: triangle_surface(tile_mesh(old_yellow, member, scratch).get(YELLOW)),
                   WHITE: triangle_surface(tile_mesh(old_white, member, scratch).get(WHITE))}
            check(old, ground, crossing, counts, "before")
            # Audit the triangles that the viewer can actually load.
            output = {colour: triangle_surface(tile_mesh(archive, member, scratch).get(colour))
                      for colour, archive in written.items()}
            check(output, ground, crossing, counts, "updated")
            counts["inspected_tiles"] += 1
    print(f"{bundle}: {counts['inspected_tiles']} tiles", flush=True)
    return written_paths, counts


def main():
    global PAINT_CONTEXT
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("world", "survey", "crosswalks", "old-yellow", "old-white", "output"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--jobs", type=int, default=1)
    args = p.parse_args()
    if args.jobs < 1:
        p.error("--jobs must be positive")
    manifest = json.loads((args.world / "manifest.json").read_text())
    admin = SURVEY["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    source = paint_source(args.survey, polygonal(list(admin.values())), manifest["projection"])
    network = road_segments(args.world / "seoul-motor-ways.zip")
    PAINT_CONTEXT = source, network
    by_bundle = {}
    for row in manifest["tiles"]:
        if "Road" in row["layers"]:
            by_bundle.setdefault(row["bundle"], []).append(row)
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
    stats["districts_processed"] = len(admin)
    assert stats["updated_mixed_colour_overlap_m2"] < .05
    assert stats["updated_outside_ground_m2"] < .05
    (directory / "marking-verification.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats), flush=True)


if __name__ == "__main__":
    main()
