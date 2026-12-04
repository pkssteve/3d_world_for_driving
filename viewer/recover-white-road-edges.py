"""Recover missing road width indicated by adjacent surveyed lane markings."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from functools import lru_cache
import json
from multiprocessing import get_context
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree
from shapely.geometry import LineString, box

from white_lane_pavement import recover_pavement

PAINT = runpy.run_path(str(Path(__file__).with_name("build-road-paint.py")))
TILE = PAINT["tile_mesh"]
SURFACE = PAINT["triangle_surface"]
CONTEXT = None


@lru_cache(maxsize=800)
def stroke(index):
    tree, styles, _ = CONTEXT
    return PAINT["REFERENCE"]["stripe_geometry"](tree.geometries[index], styles[index])


def build(job):
    args, bundle, rows, root = job
    tree, styles, white_start = CONTEXT
    stats = Counter()
    target = root / (bundle + "-repairs.zip")
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=root)))

        def archive(path, mode="r"):
            return stack.enter_context(ZipFile(path, mode, compression=ZIP_DEFLATED, compresslevel=5))

        base, crosswalks, before, yellow = (archive(path) for path in
            (args.world / bundle, args.crosswalks, args.white, args.yellow))
        detailed = archive(args.base_overrides) if args.base_overrides else None
        output = archive(target, "w")
        for row in rows:
            entry = row["path"]
            extent = box(*row["bounds_m"])
            if not any(index >= white_start and styles[index] == "dashed" for index in tree.query(extent)):
                continue
            stats["surveyed_road_tiles_reviewed"] += 1
            primary = TILE(base, entry, scratch)
            road = SURFACE(primary["Road"], .007)
            crossing = PAINT["polygonal"]([SURFACE(TILE(crosswalks, entry, scratch).get("Crosswalk")),
                                           SURFACE(primary.get("Crosswalk"))])
            obstacles = [SURFACE(primary.get(key)).buffer(.22) for key in
                         ("Buildings", "Sidewalk", "Water", "Rail")]
            elevated = PAINT["SURVEY"]["mesh_index"](primary["Road"],
                lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) >= .003)
            obstacles.append(PAINT["polygonal"](elevated.geometries))
            if detailed:
                override = TILE(detailed, Path(entry).name, scratch)
                obstacles.append(SURFACE(override.get("Buildings")).buffer(.22))
            fixed = PAINT["polygonal"](obstacles)
            blocked = PAINT["polygonal"]([crossing.buffer(2.1), fixed])
            patch, runs, meters, sources = recover_pavement(extent, road, blocked, tree, styles, white_start)
            if patch.is_empty:
                continue
            supported = PAINT["polygonal"]([road, patch])
            area = patch.buffer(.17).intersection(supported.buffer(-.017))
            original = SURFACE(TILE(before, entry, scratch).get(PAINT["WHITE"]))
            center = SURFACE(TILE(yellow, entry, scratch).get(PAINT["YELLOW"]))
            additions = PAINT["polygonal"]([
                stroke(index).intersection(area)
                for index in sorted(sources)
            ]).difference(PAINT["polygonal"]([blocked, center.buffer(.24), original]))
            temp = scratch / "patch.glb"
            layers = PAINT["SURVEY"]["empty_layers"]()
            layers["Road"].surface(patch, .010)
            PAINT["SURVEY"]["write_glb"](temp, layers, "Seoul Metropolitan Government and OpenStreetMap contributors")
            output.write(temp, "pavement/" + entry)
            temp.unlink()
            written = SURFACE(TILE(output, "pavement/" + entry, scratch).get("Road"))
            stats["corrected_tiles"] += 1
            stats["survey_supported_runs"] += runs
            stats["source_marking_length_m"] += meters
            stats["pavement_recovered_m2"] += written.area
            stats["pavement_sidewalk_overlap_m2"] += written.intersection(SURFACE(primary.get("Sidewalk"))).area
            stats["pavement_crosswalk_overlap_m2"] += written.intersection(crossing).area
            if additions.area >= .01:
                PAINT["write_layer"](temp, output, "white/" + entry, PAINT["WHITE"],
                                     PAINT["polygonal"]([original, additions]))
                rendered = SURFACE(TILE(output, "white/" + entry, scratch).get(PAINT["WHITE"]))
                stats["white_paint_recovered_m2"] += rendered.difference(original).area
                stats["new_white_outside_pavement_m2"] += rendered.difference(supported).area
                stats["new_white_crosswalk_overlap_m2"] += rendered.intersection(crossing).area
                stats["new_white_yellow_overlap_m2"] += rendered.intersection(center).area
            if entry.endswith("tile_8_-5.glb"):
                local = LineString([(8716, -4185.26), (8611.66, -4573.91)]).buffer(48)
                stats["noksapyeong_pavement_recovered_m2"] += written.intersection(local).area
                stats["noksapyeong_white_recovered_m2"] += additions.intersection(local).area
    print(bundle, dict(stats), flush=True)
    return target, stats


def main():
    global CONTEXT
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "crosswalks", "white", "yellow", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--base-overrides", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.world/"manifest.json").read_text())
    districts = PAINT["SURVEY"]["ADMIN"]["districts"](args.world/"seoul-boundaries.geojson")
    raw, styles, white_start = PAINT["paint_source"](args.survey, PAINT["polygonal"](list(districts.values())),
                                                     manifest["projection"])
    lines = list(raw.geometries[:white_start])+[PAINT["follow_survey_curve"](line)[0]
                                              for line in raw.geometries[white_start:]]
    CONTEXT = STRtree(lines), styles, white_start
    grouped = {}
    for row in manifest["tiles"]:
        if "Road" in row["layers"]:
            grouped.setdefault(row["bundle"], []).append(row)
    args.output.mkdir(exist_ok=True, parents=True)
    totals = Counter()
    with TemporaryDirectory(dir=args.output) as directory, ExitStack() as stack:
        jobs = [(args, bundle, rows, Path(directory)) for bundle, rows in grouped.items()]
        pool = stack.enter_context(ProcessPoolExecutor(max_workers=args.jobs, mp_context=get_context("fork")))
        writes = {kind:stack.enter_context(ZipFile(args.output/name, "w", compression=ZIP_DEFLATED, compresslevel=5))
                  for kind, name in (("white", "white-lanes.zip"), ("pavement", "pavement.zip"))}
        updated = set()
        for generated, stats in pool.map(build, jobs):
            totals.update(stats)
            with ZipFile(generated) as repairs:
                for path in repairs.namelist():
                    kind, entry = path.split("/", 1)
                    if kind == "white":
                        updated.add(entry)
                    writes[kind].writestr(entry, repairs.read(path))
        with ZipFile(args.white) as original:
            for entry in original.namelist():
                if entry not in updated:
                    writes["white"].writestr(entry, original.read(entry))
    assert totals["pavement_crosswalk_overlap_m2"] < .05
    assert totals["pavement_sidewalk_overlap_m2"] < .05
    assert totals["new_white_outside_pavement_m2"] < .05
    assert totals["new_white_yellow_overlap_m2"] < .05
    assert totals["new_white_crosswalk_overlap_m2"] < .05
    assert totals["noksapyeong_pavement_recovered_m2"] > 0
    report = {k:round(v,5) for k,v in totals.items()} | {"white_tiles_changed":len(updated),
                                                      "districts_scanned":len(districts)}
    (args.output/"pavement-verification.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
