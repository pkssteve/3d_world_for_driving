"""Repair measured breaks in continuous yellow paint in the Seoul viewer."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely import STRtree, points
from shapely.geometry import LineString, box
from shapely.ops import substring

from centerline_fit import positions_along

HERE = Path(__file__).resolve().parent
PAINT = runpy.run_path(str(HERE / "build-road-paint.py"))
YELLOW, WHITE = PAINT["YELLOW"], PAINT["WHITE"]
MESH_INDEX = PAINT["SURVEY"]["mesh_index"]
SURVEYED_TURN_OPENINGS = HERE.parent / "data" / "seoul-official-turn-openings.json"
MAX_SURVEY_JOIN = 8.
MAX_RENDER_GAP = 25.
MIN_GAP = .32


@dataclass
class Candidate:
    path: LineString
    style: str
    evidence: str


def normals(trace, stations):
    tangent = positions_along(trace, stations + .35) - positions_along(trace, stations - .35)
    tangent /= np.maximum(.001, np.linalg.norm(tangent, axis=1))[:, None]
    return tangent[:, ::-1] * [-1., 1.]


def presence(trace, stations, style, actual, tolerance=.028):
    stations = np.asarray(stations)
    xy = positions_along(trace, stations)

    def painted(positions):
        found = np.zeros(len(stations), dtype=bool)
        found[actual.query(points(positions), predicate="dwithin", distance=tolerance)[0]] = True
        return found

    if style == "double_solid":
        offset = normals(trace, stations) * .12
        return painted(xy + offset) & painted(xy - offset)
    return painted(xy)


def missing_intervals(stations, present):
    limits = np.flatnonzero(np.diff(np.r_[False, ~present, False]))
    for start, stop in zip(limits[::2], limits[1::2], strict=True):
        # Two existing measurements on either side distinguish a hole from
        # a surveyed endpoint or a single thin fragment of yellow geometry.
        if start < 2 or stop > len(stations) - 2:
            continue
        begin = (stations[start - 1] + stations[start]) / 2
        end = (stations[stop - 1] + stations[stop]) / 2
        if MIN_GAP <= end - begin <= MAX_RENDER_GAP and present[start-2:start].all() and present[stop:stop+2].all():
            yield start, stop


def rendered_holes(trace, style, actual):
    stations = np.linspace(0., trace.length, ceil(trace.length / .48) + 1)
    present = presence(trace, stations, style, actual, tolerance=.085)
    for start, stop in missing_intervals(stations, present):
        path = substring(trace, stations[start-2], stations[stop+1])
        if path.geom_type == "LineString":
            yield Candidate(path, style, "surveyed_solid")


def endpoints_for(traces, styles, actual):
    endpoints = []
    for trace, style in zip(traces, styles, strict=True):
        if style == "dashed" or trace.length < 2.4:
            continue
        at = np.array([0., .24, .56, .9, trace.length - .9, trace.length - .56,
                       trace.length - .24, trace.length])
        supported = presence(trace, at, style, actual)
        xy = positions_along(trace, at)
        for origin, far, inside, samples in ((xy[0], xy[1], xy[3], supported[1:4]),
                                             (xy[-1], xy[-2], xy[-4], supported[-4:-1])):
            if np.count_nonzero(samples) < 2:
                continue
            out = origin - inside
            norm = np.linalg.norm(out)
            if norm > .4:
                endpoints.append((origin, out / norm, far, style))
    return endpoints


def paired_ends(endpoints):
    if not endpoints:
        return
    xy = np.array([row[0] for row in endpoints])
    headings = np.array([row[1] for row in endpoints])
    styles = np.array([row[3] for row in endpoints])
    spatial = STRtree(points(xy))
    a, b = spatial.query(points(xy), predicate="dwithin", distance=MAX_SURVEY_JOIN)
    motion = xy[b] - xy[a]
    separation = np.linalg.norm(motion, axis=1)
    nearby = (separation >= MIN_GAP) & (styles[a] == styles[b])
    a, b, motion, separation = a[nearby], b[nearby], motion[nearby], separation[nearby]
    direction = motion / separation[:, None]
    start = np.sum(direction * headings[a], axis=1)
    end = np.sum(-direction * headings[b], axis=1)
    aligned = (start > .94) & (end > .94) & (np.sum(headings[a] * headings[b], axis=1) < -.95)
    a, b, separation = a[aligned], b[aligned], separation[aligned]
    order = np.lexsort((b, separation, a))
    ranked = defaultdict(list)
    for i, j, dist in zip(a[order], b[order], separation[order], strict=True):
        ranked[int(i)].append((int(j), float(dist)))
    for i, choices in ranked.items():
        j, gap = choices[0]
        if i >= j or ranked[j][0][0] != i:
            continue
        if any(len(options) > 1 and options[1][1] - options[0][1] < 1. for options in (choices, ranked[j])):
            continue
        yield i, j, gap


def witnessed_joins(endpoints, actual):
    for i, j, gap in paired_ends(endpoints):
        a, tangent_a, start, style = endpoints[i]
        b, tangent_b, end, _ = endpoints[j]
        # Meet the two existing stripes with their endpoint directions.
        reach = min(gap / 3, 2.25)
        t = np.linspace(0., 1., ceil(gap / .4) + 2)[:, None]
        curve = ((1. - t)**3 * a + 3. * t * (1. - t)**2 * (a + reach * tangent_a)
                 + 3. * t**2 * (1. - t) * (b + reach * tangent_b) + t**3 * b)
        path = LineString([start, *curve, end]).simplify(.006)
        inside = np.linspace(.33, path.length - .33, 7)
        if presence(path, inside, style, actual, tolerance=.085).mean() < .55:
            yield Candidate(path, style, "matching_survey_ends")


def network_junctions(path, traffic_sites):
    neighbors, coordinates = defaultdict(set), {}
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            row = json.loads(raw)
            tags = row["tags"]
            if (tags.get("bridge") not in (None, "no") or tags.get("tunnel") not in (None, "no")
                    or tags.get("layer", "0") not in ("0", "+0", "-0")
                    or tags["highway"] in ("service", "track")):
                continue
            nodes = row["nodes"]
            if len(nodes) != len(row["xy_m"]):
                continue
            coordinates.update(zip(nodes, row["xy_m"], strict=True))
            for a, b in zip(nodes, nodes[1:]):
                if a != b:
                    neighbors[a].add(b)
                    neighbors[b].add(a)
    junctions = [coordinates[node] for node, ends in neighbors.items() if len(ends) >= 3]
    virtual = [(x, -z) for site in traffic_sites for route in site["vehicleRoutes"]
               for x, z in route.get("uturnMarkers", ())]
    return STRtree(points(junctions)), STRtree(points(virtual))


def surveyed_turn_opening_index(projection):
    """Protect reviewed unpainted spans with a published U-turn arrow."""
    source = json.loads(SURVEYED_TURN_OPENINGS.read_text())
    if projection != source["projection"]:
        return STRtree([])
    intervals = (LineString([(x, -z) for x, z in opening["viewer_xz"]])
                 for opening in source["openings"])
    return STRtree([interval.buffer(.85, cap_style="flat") for interval in intervals])


def follows_road_axis(path, axes):
    stations = np.linspace(0., path.length, ceil(path.length / .8) + 1)
    samples, segments = axes.tree.query(points(positions_along(path, stations)),
                                         predicate="dwithin", distance=1.25)
    sides = normals(path, stations)
    headings = sides[:, ::-1] * [1., -1.]
    parallel = np.abs(np.sum(headings[samples] * axes.directions[segments], axis=1)) > .94
    supported = np.unique(samples[parallel & axes.eligible[segments]])
    return len(supported) == len(stations)


class TileGeometry:
    def __init__(self, args, stack, scratch):
        manifest = json.loads((args.world / "manifest.json").read_text())
        self.surveyed_turn_openings = surveyed_turn_opening_index(manifest["projection"])
        self.size = manifest["tile_size_m"]
        self.scratch = scratch
        self.crosswalk = stack.enter_context(ZipFile(args.crosswalks))
        self.white = stack.enter_context(ZipFile(args.white))
        self.yellow = stack.enter_context(ZipFile(args.yellow))
        archives = {bundle: stack.enter_context(ZipFile(args.world / bundle))
                    for bundle in {row["bundle"] for row in manifest["tiles"]}}
        self.tiles = {tuple(floor(v / self.size) for v in row["bounds_m"][:2]):
                      (archives[row["bundle"]], row["path"], box(*row["bounds_m"])) for row in manifest["tiles"]}

    def keys(self, geometry):
        x0, y0, x1, y1 = (floor(coord / self.size) for coord in geometry.bounds)
        return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]

    def old_paint(self, member):
        return PAINT["tile_mesh"](self.yellow, member, self.scratch).get(YELLOW)

    @lru_cache(maxsize=15)
    def supports(self, key):
        data = self.tiles.get(key)
        if data is None:
            return None
        archive, member, _ = data
        base = PAINT["tile_mesh"](archive, member, self.scratch)
        survey = PAINT["tile_mesh"](self.crosswalk, member, self.scratch)
        white = PAINT["tile_mesh"](self.white, member, self.scratch)
        return {
            "ground": MESH_INDEX(base.get("Road"), lambda f: np.max(np.abs(f[:, :, 1] - .007), axis=1) < .003),
            "raised": MESH_INDEX(base.get("Road"), lambda f: np.max(np.abs(f[:, :, 1] - .007), axis=1) >= .003),
            "crosswalks": MESH_INDEX(base.get("Crosswalk")),
            "surveyed_crosswalks": MESH_INDEX(survey.get("Crosswalk")),
            "white": MESH_INDEX(white.get(WHITE)),
            **{name: MESH_INDEX(base.get(name)) for name in ("Buildings", "Water", "Rail", "Sidewalk")},
        }

    def nearby(self, geometry):
        region = geometry.buffer(1.)
        found = defaultdict(list)
        for key in self.keys(region):
            for name, index in (self.supports(key) or {}).items():
                lookup = index.query(region, predicate="intersects")
                found[name].extend(index.geometries[lookup])
        return found


def supported_patch(candidate, tiles, *, asphalt_seam_m2=0., preserve_crossing=False):
    stroke = PAINT["REFERENCE"]["stripe_geometry"](candidate.path, candidate.style)
    if len(tiles.surveyed_turn_openings.query(stroke, predicate="intersects")):
        return None, "surveyed_turn_opening"
    nearby = tiles.nearby(stroke)
    ground = PAINT["polygonal"](nearby["ground"])
    if not ground.buffer(-.004).covers(stroke):
        if not asphalt_seam_m2 or stroke.difference(ground).area > asphalt_seam_m2:
            return None, "outside_road"
        # The repair must still sit on paved triangles at a sub-centimeter seam.
        stroke = stroke.intersection(ground)
    crossing = PAINT["polygonal"](nearby["crosswalks"] + nearby["surveyed_crosswalks"]).buffer(.64)
    if stroke.intersects(crossing):
        if not preserve_crossing:
            return None, "crosswalk"
        stroke = stroke.difference(crossing)
    if stroke.intersects(PAINT["polygonal"](nearby["white"]).buffer(.24)):
        return None, "white_lane"
    obstacles = PAINT["polygonal"]([triangle for name in ("raised", "Buildings", "Water", "Rail", "Sidewalk")
                                   for triangle in nearby[name]]).buffer(.018)
    if stroke.intersects(obstacles):
        return None, "obstacle"
    return stroke, None


def existing_triangle_index(tiles):
    polygons = []
    for member in tiles.yellow.namelist():
        polygons.extend(MESH_INDEX(tiles.old_paint(member)).geometries)
    return STRtree(polygons)


def collect_candidates(source, actual, stats):
    tree, styles, count = source
    yellow = tree.geometries[:count]
    styles = styles[:count]
    candidates = []
    for trace, style in zip(yellow, styles, strict=True):
        if style != "dashed" and trace.length > 2.4:
            candidates.extend(rendered_holes(trace, style, actual))
    stats["rendered_hole_candidates"] = len(candidates)
    joins = list(witnessed_joins(endpoints_for(yellow, styles, actual), actual))
    stats["survey_end_candidates"] = len(joins)
    return candidates + joins, STRtree(yellow[np.array(styles) == "dashed"])


def append_layer(tiles, member, shape, output):
    layer = PAINT["SURVEY"]["empty_layers"]()[YELLOW]
    original = tiles.old_paint(member)
    if original is not None:
        vertices, faces = original
        layer.positions.frombytes(vertices.astype("<f4", copy=False).tobytes())
        layer.indices.frombytes(faces.astype("<u4", copy=False).tobytes())
    start = len(layer.indices) // 3
    layer.surface(shape, .035)
    if len(layer.indices) // 3 == start:
        return None
    scratch = tiles.scratch / "patched.glb"
    PAINT["SURVEY"]["write_glb"](scratch, {YELLOW: layer}, "Seoul Metropolitan Government and OSM contributors")
    new_vertices, new_faces = PAINT["READ"](scratch)[YELLOW]
    if original is not None:
        assert np.array_equal(new_vertices[:len(vertices)], vertices)
        assert np.array_equal(new_faces[:start], faces)
    output.writestr(member, scratch.read_bytes())
    scratch.unlink()
    return MESH_INDEX((new_vertices, new_faces[start:]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "crosswalks", "yellow", "white", "traffic", "review", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--resume-report", type=Path, help="Rebuild only repairs verified in a preceding run.")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((args.world / "manifest.json").read_text())
    admin = PAINT["SURVEY"]["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    regions = STRtree(list(admin.values()))
    districts = list(admin)
    before_hash = sha256(args.yellow.read_bytes()).hexdigest()
    prior = json.loads(args.resume_report.read_text()) if args.resume_report else None
    if prior is None:
        source = PAINT["paint_source"](args.survey, PAINT["polygonal"](list(admin.values())), manifest["projection"])
        path = args.world / "seoul-motor-ways.zip"
        network, axes = PAINT["road_segments"](path)
        protected, _ = PAINT["protect_crossing_approaches"](source, PAINT["crossed_regressions"](args.review))
        source, fit = PAINT["center_paint_source"](source, axes, protected)
        survey_parts = fit["survey_centerline_parts"]
        junctions, turn_zones = network_junctions(path, json.loads(args.traffic.read_text()))
        print(f"{survey_parts:,} surveyed yellow marking parts loaded.", flush=True)
    else:
        if prior.get("baseline_sha256", before_hash) != before_hash:
            raise ValueError("The verification report belongs to a different baseline centerline archive.")
        survey_parts = prior["survey_centerline_parts"]
    with ExitStack() as stack:
        scratch = Path(stack.enter_context(TemporaryDirectory(dir=args.output)))
        tiles = TileGeometry(args, stack, scratch)
        actual = existing_triangle_index(tiles)
        counts = Counter()
        if prior is None:
            candidates, dashed = collect_candidates(source, actual, counts)
        else:
            candidates = [Candidate(LineString(row["coordinates"]), row["style"], row["type"])
                          for row in prior["repairs"] if row["after"] > .95 and row["after"] > row["before"]]
            counts["excluded_after_glb_readback"] = len(prior["repairs"]) - len(candidates)
        print(json.dumps(counts), flush=True)
        candidates.sort(key=lambda c: (floor(c.path.bounds[0] / tiles.size),
                                       floor(c.path.bounds[1] / tiles.size), c.evidence != "surveyed_solid"))
        additions, repaired, approved = defaultdict(list), [], {}
        candidate_index = STRtree([candidate.path for candidate in candidates])
        for index, candidate in enumerate(candidates):
            line = candidate.path
            if prior is None and (len(junctions.query(line, predicate="dwithin", distance=3.25))
                    or len(turn_zones.query(line, predicate="dwithin", distance=6.))):
                counts["junction_or_turn_area"] += 1
                continue
            if prior is None and len(dashed.query(line, predicate="dwithin", distance=.27)):
                counts["near_dashed"] += 1
                continue
            if prior is None:
                if candidate.evidence == "matching_survey_ends" or line.length < 2.05:
                    valid_axis = follows_road_axis(line, axes)
                else:
                    sections = PAINT["aligned_sections"](line, network)
                    valid_axis = sum(end - start for start, end in sections) >= line.length - .08
                if not valid_axis:
                    counts["road_axis_uncertain"] += 1
                    continue
            if not presence(line, [.13, line.length - .13], candidate.style, actual, tolerance=.038).all():
                counts["missing_painted_anchor"] += 1
                continue
            stroke, blocked = supported_patch(candidate, tiles)
            if blocked:
                counts[blocked] += 1
                continue
            existing = actual.query(stroke, predicate="intersects")
            extra = stroke.difference(PAINT["polygonal"](actual.geometries[existing]))
            nearby = candidate_index.query(line, predicate="dwithin", distance=.45)
            extra = extra.difference(PAINT["polygonal"]([approved[i] for i in nearby if i in approved]))
            if extra.area < .026:
                counts["already_painted"] += 1
                continue
            probe = np.linspace(.16, line.length - .16, max(5, ceil(line.length / .18)))
            before = presence(line, probe, candidate.style, actual)
            if before.all():
                continue
            approved[index] = extra
            # The whole interval must be supported, even when it spans tiles.
            for key in tiles.keys(extra):
                data = tiles.tiles.get(key)
                if data is not None:
                    _, member, bounds = data
                    part = extra.intersection(bounds)
                    if part.area > 1e-6:
                        additions[member].append(part)
            center = line.interpolate(.5, normalized=True)
            owners = regions.query(center, predicate="covered_by")
            repaired.append((candidate, probe, before, districts[owners[0]] if len(owners) else None))
        published = []
        target = args.output / "centerlines.zip"
        with ZipFile(target, "w", compression=ZIP_DEFLATED, compresslevel=5) as output:
            for member in sorted(set(tiles.yellow.namelist()) | additions.keys()):
                if member not in additions:
                    output.writestr(member, tiles.yellow.read(member))
                else:
                    indexed = append_layer(tiles, member, PAINT["polygonal"](additions[member]), output)
                    if indexed is None:
                        if member in tiles.yellow.NameToInfo:
                            output.writestr(member, tiles.yellow.read(member))
                    else:
                        counts["changed_tiles"] += 1
                        published.extend(indexed.geometries)
        assert published, "No supported gaps were repaired."
        additions_index = STRtree(published)
        results = []
        for candidate, stations, previous, district in repaired:
            now = previous | presence(candidate.path, stations, candidate.style, additions_index)
            # A double line can have one stripe intact and one stripe added.
            if not now.all():
                indexes = actual.query(candidate.path.buffer(.32), predicate="intersects")
                extra_ids = additions_index.query(candidate.path.buffer(.32), predicate="intersects")
                combined = STRtree([*actual.geometries[indexes], *additions_index.geometries[extra_ids]])
                now = presence(candidate.path, stations, candidate.style, combined)
            coverage = float(now.mean())
            results.append({"district": district, "type": candidate.evidence, "style": candidate.style,
                            "before": float(previous.mean()), "after": coverage,
                            "missing_length_before_m": float((1 - previous.mean()) * candidate.path.length),
                            "missing_length_after_m": float((1 - coverage) * candidate.path.length),
                            "coordinates": [list(pair) for pair in candidate.path.coords]})
        serialized = PAINT["polygonal"](published)
        with ZipFile(target) as check:
            assert check.testzip() is None
        report = {"tiles_with_existing_centerlines": len(tiles.yellow.namelist()),
                  "baseline_sha256": before_hash,
                  "survey_centerline_parts": survey_parts, "screening": dict(counts),
                  "repaired_gaps": len(results), "districts_repaired": len({row["district"] for row in results}),
                  "types": dict(Counter(row["type"] for row in results)),
                  "added_paint_area_m2": round(serialized.area, 3),
                  "before_missing_length_m": round(sum(row["missing_length_before_m"] for row in results), 3),
                  "after_missing_length_m": round(sum(row["missing_length_after_m"] for row in results), 3),
                  "repairs": results}
        if prior is not None:
            report["original_screening"] = prior.get("original_screening", prior["screening"])
        (args.output / "gap-repair-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({k: v for k, v in report.items() if k != "repairs"}, ensure_ascii=False), flush=True)
        assert all(entry["after"] > .95 for entry in results), "A proposed repair remains visibly broken."


if __name__ == "__main__":
    main()
