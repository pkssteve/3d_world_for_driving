"""Export surveyed markings that match the Seoul ground-level road meshes."""

import argparse
from collections import Counter, defaultdict
import json
from math import ceil
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree, line_interpolate_point, union_all
from shapely.geometry import box
from shapely.ops import substring

from _output import write_json
from _tile_mesh import empty_layers, read_glb, write_glb


HERE = Path(__file__).resolve().parent
REFERENCE = runpy.run_path(str(HERE / "apply-mapo-surveyed-markings.py"))
MUNICIPAL = runpy.run_path(str(HERE / "audit-seoul-municipal.py"))


def supported_sections(trace, ground, raised):
    if trace.length < 6:
        return
    count = ceil(trace.length)
    step = trace.length / count
    points = line_interpolate_point(trace, (np.arange(count) + .5) * step)
    matched = np.zeros(count, dtype=bool)
    matched[ground.query(points, predicate="intersects")[0]] = True
    matched[raised.query(points, predicate="intersects")[0]] = False
    if matched.mean() < .95:
        return
    edges = np.flatnonzero(np.diff(np.r_[False, matched, False]))
    for first, last in zip(edges[::2], edges[1::2], strict=True):
        if (last - first) * step >= 6.:
            yield substring(trace, first * step, last * step)


def align_tile(entry, envelope, source, styles, stats, districts, length_key):
    triangles, elevations = REFERENCE["triangles"](entry)
    flat = np.max(np.abs(elevations - .007), axis=1) < .003
    ground = STRtree(triangles[flat])
    raised = STRtree(triangles[~flat])
    overlay = []
    for index in source.query(envelope, predicate="intersects"):
        style = styles[index]
        for line in REFERENCE["line_parts"](source.geometries[index].intersection(envelope)):
            for trace in supported_sections(line, ground, raised):
                stripe = REFERENCE["stripe_geometry"](trace, style).intersection(envelope)
                below = ground.query(stripe, predicate="intersects")
                if not len(below):
                    continue
                # Allow for the millimetre vertex snapping of the shared GLB exporter.
                support = union_all(ground.geometries[below]).buffer(-.004, join_style="mitre")
                contained = stripe.intersection(support)
                above = raised.query(contained, predicate="intersects")
                if len(above):
                    overpass = union_all(raised.geometries[above]).buffer(.004, join_style="mitre")
                    contained = contained.difference(overpass)
                if contained.area < .05:
                    continue
                overlay.append(contained)
                stats[f"{style}_sections"] += 1
                stats[length_key] += trace.length
                midpoint = trace.interpolate(.5, normalized=True)
                for owner in districts.query(midpoint, predicate="covered_by"):
                    stats[f"district_{owner}_sections"] += 1
    return overlay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--white-lanes", action="store_true",
                        help="Use white solid and dashed lane boundaries in survey category 006.")
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    polygons = MUNICIPAL["districts"](args.world / "seoul-boundaries.geojson")
    districts = STRtree(list(polygons.values()))
    if args.white_lanes:
        layer, height, label = "RoadLine", .037, "white-lane"
        category = b"006"
        marking_styles = {"001": "solid", "002": "dashed"}
        trace_key = "white_lane_trace_length_m"
        scope = "Ground-level white lane boundaries clipped to the supporting projected mesh. "
    else:
        layer, height, label = "CenterLineYellow", .035, "centerline"
        category = b"001"
        marking_styles = REFERENCE["STYLE"]
        trace_key = "centerline_trace_length_m"
        scope = "Ground-level surveyed yellow centerlines clipped to the supporting projected mesh. "
    lines, styles = REFERENCE["read_centerlines"](
        args.reference, union_all(list(polygons.values())), manifest["projection"],
        category_code=category, marking_styles=marking_styles,
    )
    source = STRtree(lines)
    args.output.mkdir(parents=True, exist_ok=False)
    destination = args.output / f"seoul-surveyed-{label}-overlay.zip"
    tiles_by_bundle = defaultdict(list)
    for item in manifest["tiles"]:
        tiles_by_bundle[item["bundle"]].append(item)
    stats = Counter()
    with (TemporaryDirectory(dir=args.scratch) as tmp,
          ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=4) as output):
        source_tile = Path(tmp) / "base.glb"
        painted_tile = Path(tmp) / "paint.glb"
        for bundle, items in sorted(tiles_by_bundle.items()):
            with ZipFile(args.world / bundle) as archive:
                for row in items:
                    if "Road" not in row["layers"]:
                        continue
                    source_tile.write_bytes(archive.read(row["path"]))
                    meshes = read_glb(source_tile)
                    shapes = align_tile(meshes["Road"], box(*row["bounds_m"]), source, styles, stats, districts,
                                        trace_key)
                    if not shapes:
                        continue
                    layers = empty_layers()
                    layers[layer].surface(union_all(shapes), height)
                    if not layers[layer].indices:
                        continue
                    write_glb(painted_tile, layers, "Seoul Metropolitan Government open data")
                    if set(read_glb(painted_tile)) != {layer}:
                        raise ValueError(f"Marking mesh did not survive readback: {row['path']}.")
                    output.write(painted_tile, row["path"])
                    painted_tile.unlink()
                    stats["overlay_tiles"] += 1
            print(f"{bundle}: {stats['overlay_tiles']} painted tiles accumulated", flush=True)
    with ZipFile(destination) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != stats["overlay_tiles"]:
            raise ValueError("Survey overlay archive failed readback.")
    district_counts = {name: stats.pop(f"district_{i}_sections", 0) for i, name in enumerate(polygons)}
    write_json(args.output / f"{label}-overlay-report.json", {
        "reference": REFERENCE["SOURCE_URL"], "reference_sha256": MUNICIPAL["sha256"](args.reference),
        "district_section_counts": district_counts, "districts_with_paint": sum(v > 0 for v in district_counts.values()),
        "recognized_survey_line_parts": len(lines), "stats": stats, "overlay": destination.name,
        "sha256": MUNICIPAL["sha256"](destination),
        "scope": scope + "Layered roads require separate alignment.",
    })
    print(f"Verified surveyed {label} markings in {sum(v > 0 for v in district_counts.values())} districts", flush=True)


if __name__ == "__main__":
    main()
