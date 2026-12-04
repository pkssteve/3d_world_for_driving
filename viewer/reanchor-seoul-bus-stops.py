"""Place physical bus shelters on the curb or a verified median refuge."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import lru_cache
import json
from math import cos, floor, hypot, sin
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import openpyxl
from pyproj import Transformer
from shapely.affinity import affine_transform
from shapely.geometry import Point, box
from shapely.ops import unary_union

PAINT = runpy.run_path(str(Path(__file__).with_name("build-road-paint.py")))
TILE = PAINT["tile_mesh"]
SURFACE = PAINT["triangle_surface"]
SHELTER = box(-1.71, -1.28, 1.71, .25)
SIGN = box(-.28, -.18, .28, .18)
REVIEW_RADIUS = 22


def footprint(x, y, angle, size):
    # The transit layer's local +z faces traffic. GIS northing is -z.
    s, c = sin(angle), cos(angle)
    return affine_transform(size, [c, s, s, -c, x, y])


def shift(x, y, angle, along, rear):
    s, c = sin(angle), cos(angle)
    return x + c * along - s * rear, y + s * along + c * rear


def place(row, road, sidewalk, obstacles, median, mapped=None):
    x, z, angle, _, _, _, canopy = row
    y = -z
    original = SHELTER if canopy > 0 else SIGN
    footprint_before = footprint(x, y, angle, original)
    was_in_road = footprint_before.intersection(road).area > .005
    if not was_in_road and footprint_before.intersection(obstacles).area <= .005:
        return row, was_in_road, "retained"
    clear = unary_union([road, obstacles]).buffer(.16)
    if mapped:
        a, b = map(lambda value:round(value, 2), mapped)
        if not clear.intersects(footprint(a, b, angle, original)):
            return [a, -b, *row[2:]], was_in_road, "matched_platform"
    for size, new_canopy in ((original, canopy), (SIGN, 0)) if canopy else ((SIGN, 0),):
        options = []
        rear_offsets = range(-7, 8) if median else range(25)
        for rear_step in rear_offsets:
            rear = rear_step * .5
            for along in (0., -1.25, 1.25, -2.5, 2.5, -3.75, 3.75):
                distance = hypot(along, rear)
                if median and distance > 4:
                    continue
                a, b = shift(x, y, angle, along, rear)
                a, b = round(a, 2), round(b, 2)
                if clear.intersects(footprint(a, b, angle, size)):
                    continue
                if median:
                    shoulders = [road.distance(Point(*shift(a, b, angle, 0., side))) for side in (-4., 4.)]
                    if max(shoulders) > 1.35:
                        continue
                pavement_distance = sidewalk.distance(Point(a, b)) if not sidewalk.is_empty else 0.
                score = distance + (0. if median else min(2.2, 1.25 * pavement_distance))
                options.append((score, a, -b))
        if options:
            _, a, b = min(options)
            return [a, b, *row[2:6], new_canopy], was_in_road, "moved"
    # Keep the public stop location as a label where the platform cannot be verified.
    return [*row[:6], -1], was_in_road, "label_only"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "transit", "official-stops", "crosswalks", "pavement", "output", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base-overrides", type=Path)
    parser.add_argument("--mapped-stops", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.world/"manifest.json").read_text())
    size = manifest["tile_size_m"]
    tiles = {}
    for row in manifest["tiles"]:
        _, col, line = Path(row["path"]).stem.split("_")
        tiles[int(col), int(line)] = row
    transit = json.loads(args.transit.read_text())
    workbook = openpyxl.load_workbook(args.official_stops, read_only=True, data_only=True)
    medians = {str(row[1]).zfill(5) for row in workbook.active.values if row[5] == "중앙차로"}
    workbook.close()
    platforms = defaultdict(list)
    if args.mapped_stops:
        project = Transformer.from_crs(4326, manifest["projection"], always_xy=True)
        surveyed = json.loads(args.mapped_stops.read_text())["transit"]
        for _, kind, coordinates, tags in surveyed:
            ref = tags.get("ref", "")
            if kind == "bus" and ref.isdigit() and tags.get("public_transport") == "platform":
                platforms[ref.zfill(5)].append(project.transform(*coordinates))
    output, counts, cited_stop = defaultdict(list), Counter(), {}
    with ExitStack() as stack:
        work = Path(stack.enter_context(TemporaryDirectory(dir=args.output.parent)))
        archive = lambda path: stack.enter_context(ZipFile(path))
        base = {bundle:archive(args.world/bundle) for bundle in {row["bundle"] for row in manifest["tiles"]}}
        pavement, crosswalk = archive(args.pavement), archive(args.crosswalks)
        detailed = archive(args.base_overrides) if args.base_overrides else None

        @lru_cache(maxsize=25)
        def geometry(key):
            tile = tiles.get(key)
            if tile is None:
                return ()
            member = tile["path"]
            layers = TILE(base[tile["bundle"]], member, work)
            if "Road" not in layers:
                return ()
            combined = PAINT["polygonal"]([SURFACE(layers["Road"], .007),
                SURFACE(TILE(pavement, member, work).get("Road"))])
            protected = [SURFACE(layers.get(kind)) for kind in ("Buildings", "Crosswalk", "Rail", "Water")]
            protected.append(SURFACE(TILE(crosswalk, member, work).get("Crosswalk")))
            if detailed:
                updated = TILE(detailed, Path(member).name, work)
                protected.append(SURFACE(updated.get("Buildings")))
            return combined, SURFACE(layers.get("Sidewalk")), PAINT["polygonal"](protected)

        stops = sorted((row for rows in transit.values() for row in rows),
                       key=lambda row:(floor(row[0]/size),floor(-row[1]/size),row[0],row[1]))
        for row in stops:
            x, z, _, kind, _, code, _ = row
            result = row
            if kind == "bus":
                y = -z
                r = REVIEW_RADIUS
                extent = box(x-r,y-r,x+r,y+r)
                loaded = [geometry((col,line)) for col in range(floor((x-r)/size),floor((x+r)/size)+1)
                          for line in range(floor((y-r)/size),floor((y+r)/size)+1)]
                if any(loaded):
                    road, sidewalk, obstacles = (PAINT["polygonal"]([part[i].intersection(extent)
                        for part in loaded if part]) for i in range(3))
                    median = code in medians
                    mapped = min(platforms.get(code, ()), key=lambda q:hypot(q[0]-x,q[1]-y), default=None)
                    if mapped and hypot(mapped[0]-x,mapped[1]-y)>18:
                        mapped = None
                    result, before, state = place(row, road, sidewalk, obstacles, median, mapped)
                    counts["bus_stops_checked"] += 1
                    counts["physical_in_road_before"] += before
                    counts[("median_" if median else "curb_")+state] += 1
                    if result[6] >= 0:
                        current = SHELTER if result[6] > 0 else SIGN
                        shape = footprint(result[0],-result[1],result[2],current)
                        counts["physical_in_road_after"] += shape.intersection(road).area > .005
                    if code == "03152":
                        cited_stop = {"ars":code,"before":row,"after":result,"state":state,
                                      "shift_m":hypot(result[0]-x,result[1]-z)}
                else:
                    result = [*row[:6], -1]
                    counts["bus_stops_without_local_road_mesh"] += 1
            output[f"{floor(result[0]/160)},{floor(result[1]/160)}"].append(result)
    assert counts["physical_in_road_after"] == 0
    assert cited_stop["state"] in ("moved", "matched_platform") and cited_stop["after"][6] >= 0
    assert sum(map(len, output.values())) == sum(map(len, transit.values()))
    args.output.write_text(json.dumps(output,ensure_ascii=False,separators=(",",":"))+"\n")
    report = dict(counts) | {"reported_stop":cited_stop}
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
