"""Build continuous traffic routes for the Seoul explorer's signal sites."""

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from functools import lru_cache
from heapq import heappop, heappush
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import atan2, hypot, pi
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point
from shapely.ops import substring

spec = spec_from_file_location("streetscape", Path(__file__).with_name("build-streetscape.py"))
streetscape = module_from_spec(spec)
spec.loader.exec_module(streetscape)
SURVEY = streetscape.SURVEY
VEHICLE_HALF_WIDTH = 1.05
ROAD_CLASSES = {"primary", "secondary", "tertiary", "residential", "unclassified",
                "living_street", "secondary_link", "tertiary_link"}


def width(tags):
    raw = tags.get("width", "")
    if re.fullmatch(r"\d+(\.\d+)?( m)?", raw):
        value = float(raw.split()[0])
        if 1 <= value <= 50:
            return value
    lanes = tags.get("lanes", "")
    if lanes.isdigit() and 1 <= int(lanes) <= 14:
        return max(3.1, 3.15 * int(lanes))
    return {"primary": 8., "secondary": 7., "tertiary": 6., "residential": 4.8,
            "living_street": 4.}.get(tags["highway"], 4.5)


def load_graph(path):
    edges, connections, coordinates, ways = {}, defaultdict(list), {}, {}
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as source:
        for raw in source:
            row = json.loads(raw)
            tags = row["tags"]
            if (tags["highway"] not in ROAD_CLASSES or tags.get("layer", "0") != "0"
                    or tags.get("bridge") not in (None, "no") or tags.get("tunnel") not in (None, "no")
                    or len(row["nodes"]) != len(row["xy_m"])):
                continue
            lanes = tags.get("lanes", "")
            oneway = tags.get("oneway", "no").lower()
            two_way = oneway in ("no", "0", "false")
            if not two_way and oneway not in ("yes", "true", "1", "-1", "reverse"):
                continue
            road_width = width(tags)
            if two_way and road_width < 2 * (VEHICLE_HALF_WIDTH + 1):
                continue
            lane_count = int(lanes) if lanes.isdigit() and int(lanes) > 0 else None
            lane_width = road_width / lane_count if lane_count else min(3.15, road_width / (2 if two_way else 1))
            inner_lane = lane_width / 2 if two_way else -(road_width - lane_width) / 2
            nodes = row["nodes"]
            positions = [np.array(xy) for xy in row["xy_m"]]
            ways[row["id"]] = (nodes, positions, road_width, lane_count)
            coordinates.update(zip(nodes, positions, strict=True))
            for a, b in zip(nodes, nodes[1:]):
                length = float(np.linalg.norm(coordinates[b] - coordinates[a]))
                if a == b or length < .12:
                    continue
                forward = [] if oneway in ("-1", "reverse") else [(a, b)]
                backward = [(b, a)] if two_way or oneway in ("-1", "reverse") else []
                for u, v in forward + backward:
                    if (u, v) not in edges:
                        connections[u].append(v)
                    edges[u, v] = (length, inner_lane, row["id"])
    return edges, connections, coordinates, ways


def signed_turn(a, b, c):
    v, w = b - a, c - b
    return atan2(v[0] * w[1] - v[1] * w[0], v @ w)


def find_return(prefix, edges, links, xy):
    target, previous, start = prefix[0], *prefix[-2:]
    first = (previous, start)
    queue = [(0., first)]
    costs, parents = {first: 0.}, {}
    avoid = set(prefix[1:-1])
    max_cost = 740.
    while queue:
        cost, (u, v) = heappop(queue)
        if cost != costs[u, v] or cost > max_cost:
            continue
        if v == target:
            if abs(signed_turn(xy[u], xy[v], xy[prefix[1]])) > 2.35:
                continue
            path = []
            state = (u, v)
            while state != first:
                path.append(state[1])
                state = parents[state]
            return prefix + path[::-1]
        for w in links[v]:
            if w == u or w in avoid:
                continue
            angle = abs(signed_turn(xy[u], xy[v], xy[w]))
            if angle > 2.35:
                continue
            new = cost + edges[v, w][0] + angle * 12
            if new < costs.get((v, w), float("inf")):
                costs[v, w] = new
                parents[v, w] = (u, v)
                heappush(queue, (new, (v, w)))
    return None


def approach_prefix(nodes, direction, segment):
    ordered = nodes if direction == 1 else nodes[::-1]
    index = segment if direction == 1 else len(nodes) - 2 - segment
    return ordered[index:index + 2], ordered[index + 2:]


def smooth_lane(loop, edges, xy):
    vertices = np.asarray([xy[n] for n in loop[:-1]])
    tangents = np.roll(vertices, -1, axis=0) - vertices
    lengths = np.linalg.norm(tangents, axis=1)
    tangents /= lengths[:, None]
    rights = tangents[:, ::-1] * [1, -1]
    offsets = np.asarray([edges[a, b][1] for a, b in zip(loop, loop[1:])])
    result = []
    for i, center in enumerate(vertices):
        # Blend between adjacent lane centers inside the intersection.
        previous = (i - 1) % len(vertices)
        reach = min(5., lengths[previous] * .43, lengths[i] * .43)
        a = center + rights[previous] * offsets[previous] - tangents[previous] * reach
        b = center + rights[i] * offsets[i] + tangents[i] * reach
        matrix = np.column_stack((tangents[previous], -tangents[i]))
        control = (a + b) / 2
        if abs(np.linalg.det(matrix)) >= .06:
            on_inbound = np.linalg.solve(matrix, b - a)[0]
            if -.15 <= on_inbound <= 2 * reach + 4.:
                control = a + tangents[previous] * on_inbound
        for t in np.linspace(0., 1., 7):
            result.append((1 - t) ** 2 * a + 2 * (1 - t) * t * control + t ** 2 * b)
    return LineString([*result, result[0]])


def supported_road(surface, lane, obstacles):
    if not lane.is_simple and not lane.is_ring:
        return False
    if lane.length < 50. or lane.length > 760.:
        return False
    envelope = lane.buffer(VEHICLE_HALF_WIDTH, quad_segs=3)
    return surface.covers(envelope) and not obstacles.intersects(envelope)


def candidate_loops(site, graph, road, obstacles):
    edges, links, xy, ways = graph
    nodes, points, _, _ = ways[site["road"]]
    center = Point(site["center"][0], -site["center"][1])
    lines = [LineString(pair) for pair in zip(points, points[1:])]
    segment = min(range(len(lines)), key=lambda i: lines[i].distance(center))
    candidates = []
    for direction in (1, -1):
        prefix, tail = approach_prefix(nodes, direction, segment)
        if tuple(prefix) not in edges:
            continue
        for following in [*tail, None]:
            u, v = prefix[-2:]
            offset = center.distance(Point(xy[v]))
            alternatives = [w for w in links[v] if w not in prefix and w != following]
            if alternatives or following is None or offset > 42.:
                for choice in links[v]:
                    if choice in prefix:
                        continue
                    angle = signed_turn(xy[u], xy[v], xy[choice])
                    if abs(angle) > 2.35:
                        continue
                    kind = "straight" if abs(angle) < .53 or offset > 33. else "left" if angle > 0 else "right"
                    loop = find_return([*prefix, choice], edges, links, xy)
                    if not loop:
                        continue
                    lane = smooth_lane(loop, edges, xy)
                    if not supported_road(road, lane, obstacles):
                        continue
                    if center.distance(lane) > 6.:
                        continue
                    candidates.append((kind, direction, lane))
                break
            if following in prefix or (v, following) not in edges:
                break
            prefix.append(following)
    return candidates


def pack_line(line):
    return [[round(x, 2), round(-y, 2)] for x, y in line.coords]


def maneuver_route(lane, center, crossing, kind, direction, site):
    # Rotate the loop so each signal gate lies away from the seam.
    gate = lane.project(center)
    if kind != "uturn":
        # The path may return past the crossing on the opposite side, so
        # choose the lane station belonging to the intended approach.
        a, b = (np.array(site["path"][i]) * [1, -1] for i in (0, -1))
        vector = (b - a) * direction
        cross = lane.intersection(crossing)
        ends = [cross] if cross.geom_type == "LineString" else list(getattr(cross, "geoms", ()))
        good = []
        for part in ends:
            if part.geom_type != "LineString":
                continue
            station = lane.project(part.interpolate(.5, normalized=True))
            before = lane.interpolate((station - .4) % lane.length)
            after = lane.interpolate((station + .4) % lane.length)
            if (np.array(after.coords[0]) - np.array(before.coords[0])) @ vector > 0:
                good.append(station)
        if good:
            gate = min(good, key=lambda at: lane.interpolate(at).distance(center))
    start = (gate - min(21., lane.length / 4)) % lane.length
    tail = list(substring(lane, start, lane.length).coords)
    head = list(substring(lane, 0., start).coords)
    rotated = LineString(tail + head[1:])
    gates = []
    intersections = rotated.intersection(crossing)
    for part in [intersections] if intersections.geom_type == "LineString" else getattr(intersections, "geoms", ()):
        if part.geom_type != "LineString" or part.length < .5:
            continue
        at = sorted(rotated.project(Point(p)) for p in (part.coords[0], part.coords[-1]))
        if at[1] - at[0] > 20. or at[0] < 5. or at[1] > rotated.length - 3.:
            return None
        gates.append({"stop": round(at[0] - 3.15, 2), "clear": round(at[1] + 3., 2),
                      "mode": kind if not gates or kind == "uturn" else "straight"})
    if not gates:
        return None
    gates.sort(key=lambda row: row["stop"])
    if any(a["clear"] >= b["stop"] for a, b in zip(gates, gates[1:])):
        return None
    # When a loop passes this crossing twice, bind the maneuver to the approach
    # placed immediately after the loop seam.
    for i, gate_data in enumerate(gates):
        gate_data["mode"] = kind if i == 0 and kind != "uturn" else "straight"
    return {"path": pack_line(rotated), "gates": gates, "maneuver": kind, "direction": direction}


def turnaround_route(site, graph, center, crossing, road, obstacles):
    # A marked training circuit is used only where two full-size turns fit
    # on the existing paved surface outside the crosswalk.
    _, _, width_m, lanes = graph[3][site["road"]]
    if not lanes or lanes < 4 or width_m < 10.7:
        return None
    radius = min(4.8, width_m / 2 - 1.3)
    if radius < 4.:
        return None
    path = LineString([(x, -z) for x, z in site["path"]])
    at = path.project(center)
    for station in (25., 31., 37.):
        if min(at, path.length - at) < station + radius:
            continue
        a, b = (np.array(path.interpolate(at + delta).coords[0]) for delta in (-station, station))
        direction = b - a
        direction /= np.linalg.norm(direction)
        right = direction[::-1] * [1., -1.]
        if substring(path, at - station, at + station).hausdorff_distance(LineString([a, b])) > .6:
            continue
        far_curve = [b + radius * (right * np.cos(t) + direction * np.sin(t)) for t in np.linspace(0, pi, 23)]
        near_curve = [a - radius * (right * np.cos(t) + direction * np.sin(t)) for t in np.linspace(0, pi, 23)]
        lane = LineString([*far_curve, *near_curve, far_curve[0]])
        if not supported_road(road, lane, obstacles):
            continue
        if crossing.intersects(LineString(far_curve).buffer(1.3)) or crossing.intersects(LineString(near_curve).buffer(1.3)):
            continue
        route = maneuver_route(lane, center, crossing, "uturn", 1, site)
        if route is None or len(route["gates"]) != 2:
            continue
        loop = LineString([(x, -z) for x, z in route["path"]])
        for curve in (far_curve, near_curve):
            begin, finish = (loop.project(Point(curve[i])) for i in (0, -1))
            if not 3.5 < begin < finish < loop.length - 1.:
                break
            route["gates"].append({"stop": round(begin - 3., 2), "clear": round(finish + .6, 2), "mode": "uturn"})
        route["gates"].sort(key=lambda row: row["stop"])
        if len(route["gates"]) != 4 or any(a["clear"] >= b["stop"] for a, b in zip(route["gates"], route["gates"][1:])):
            continue
        route["uturnMarkers"] = [
            [round(float(curve[0][0]), 2), round(-float(curve[0][1]), 2)] for curve in (far_curve, near_curve)
        ]
        return route
    return None


class SurfaceTiles:
    def __init__(self, world, stack):
        manifest = json.loads((world / "manifest.json").read_text())
        self.size = manifest["tile_size_m"]
        archives = {name: stack.enter_context(ZipFile(world / name)) for name in {item["bundle"] for item in manifest["tiles"]}}
        self.tiles = {tuple(map(int, re.findall(r"-?\d+", Path(item["path"]).stem))):
                      (archives[item["bundle"]], item["path"]) for item in manifest["tiles"]}

    @lru_cache(maxsize=24)
    def get(self, key):
        member = self.tiles.get(key)
        if member is None:
            return {}
        archive, path = member
        with NamedTemporaryFile(suffix=".glb") as raw:
            raw.write(archive.read(path))
            raw.flush()
            mesh = SURVEY["read_glb"](Path(raw.name))
        return {name: SURVEY["mesh_index"](mesh.get(name), filter_faces=(
            (lambda faces: np.max(np.abs(faces[:, :, 1] - .007), axis=1) < .003) if name == "Road" else None
        )) for name in ("Road", "Sidewalk", "Buildings", "Water", "Rail")}

    def around(self, center, radius):
        zone = center.buffer(radius, quad_segs=4)
        extent = tuple(int(value // self.size) for value in zone.bounds)
        found = defaultdict(list)
        for x in range(extent[0], extent[2] + 1):
            for y in range(extent[1], extent[3] + 1):
                for name, tree in self.get((x, y)).items():
                    found[name].extend(tree.geometries[tree.query(zone, predicate="intersects")])
        return {name: union_all(rows, grid_size=.005).buffer(0) for name, rows in found.items()}


def pedestrians(site, polygon, road, sidewalk, obstacles):
    crossing = streetscape.crossing_axis(polygon)
    if crossing is None:
        return []
    center, axis, narrow_width, _ = crossing
    paths = []
    for lateral in (-.43, .43):
        origin = np.array(center.coords[0]) + np.array([-axis[1], axis[0]]) * lateral
        probe = LineString([origin - axis * 24, origin + axis * 24])
        marks = polygon.buffer(-.22).intersection(probe)
        if marks.geom_type != "LineString" or marks.length < 5.:
            continue
        ends = [np.array(marks.coords[i]) for i in (0, -1)]
        # Land just beyond the paved carriageway. Existing pavement may be
        # absent from the source; add a short, surfaced approach in that case.
        segments = []
        valid = True
        for edge, direction in zip(ends, (-1., 1.)):
            curb = next((edge + direction * axis * d for d in np.arange(.3, 4., .15)
                         if not road.buffer(.26).covers(Point(edge + direction * axis * d))), None)
            if curb is None:
                valid = False
                break
            guide = LineString([edge, curb]).buffer(.26)
            if guide.intersection(road).difference(polygon.buffer(.42)).area > .055:
                valid = False
                break
            options = []
            for angle in (0., -.55, .55, -1.1, 1.1):
                c, s = np.cos(angle), np.sin(angle)
                vector = direction * np.array([c * axis[0] - s * axis[1], s * axis[0] + c * axis[1]])
                for length in (4., 2.6, 1.35):
                    end = curb + vector * length
                    envelope = LineString([curb, end]).buffer(.29)
                    if road.intersects(envelope) or obstacles.intersects(envelope) or obstacles.intersects(guide):
                        continue
                    options.append((sidewalk.intersection(envelope).area / envelope.area, length, end))
            if not options:
                valid = False
                break
            _, _, end = max(options, key=lambda entry: entry[:2])
            segments.append((end, curb))
        if not valid:
            continue
        # Separate the supported sidewalk stretches from the crosswalk so a
        # waiting actor remains outside the road until the pedestrian phase.
        route = LineString([*segments[0], *segments[1][::-1]])
        if road.intersection(route.buffer(.24)).difference(polygon.buffer(.42)).area > .06:
            continue
        paths.append(pack_line(route))
    return paths


def build_site(site, graph, surfaces, crossing, counts):
    center = Point(site["center"][0], -site["center"][1])
    road = surfaces["Road"].buffer(.08)
    obstacles = union_all([surfaces[name] for name in ("Buildings", "Water", "Rail")])
    paths = pedestrians(site, crossing, road, surfaces["Sidewalk"], obstacles)
    vehicles = []
    priority = ["left", "right", "straight"]
    offset = counts["vehicle_sites"] % len(priority)
    priority = priority[offset:] + priority[:offset]
    if site["road"] in graph[3]:
        candidates = candidate_loops(site, graph, road, obstacles)
        for kind, direction, lane in sorted(candidates, key=lambda v: (priority.index(v[0]), v[2].length)):
            route = maneuver_route(lane, center, crossing, kind, direction, site)
            if route is None or any(other["direction"] == direction for other in vehicles):
                continue
            vehicles.append(route)
        # Only label an approach permissive where opposing traffic is present.
        if len(vehicles) == 2 and counts["left"] > counts["permissive"]:
            for route, other in (vehicles, vehicles[::-1]):
                if route["maneuver"] == "left" and other["maneuver"] in ("straight", "right"):
                    route["gates"][0]["mode"] = "permissive"
        uturn = turnaround_route(site, graph, center, crossing, road, obstacles)
        if uturn is not None and (not vehicles or not counts["uturn"]):
            vehicles = [uturn]
    return {**site, "walkRoutes": paths, "vehicleRoutes": vehicles}


def update_counts(counts, site):
    paths, vehicles = site["walkRoutes"], site["vehicleRoutes"]
    counts["pedestrian_sites"] += bool(paths)
    counts["pedestrian_paths"] += len(paths)
    counts["vehicle_sites"] += bool(vehicles)
    for route in vehicles:
        counts["uturn" if route["maneuver"] == "uturn" else route["gates"][0]["mode"]] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "sites", "crosswalk-polygons", "crosswalk-locations", "paint", "facilities", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.world / "manifest.json").read_text())
    projection = manifest["projection"]
    districts = SURVEY["ADMIN"]["districts"](args.world / "seoul-boundaries.geojson")
    locations, _, _ = SURVEY["current_locations"](args.crosswalk_locations, projection)
    identities, polygons, _, _ = SURVEY["matched_crossings"](args.crosswalk_polygons, locations, districts, projection)
    by_id = {identity: poly for (identity, _), poly in zip(identities, polygons, strict=True)}
    graph = load_graph(args.world / "seoul-motor-ways.zip")
    sites = json.loads(args.sites.read_text())
    counts = Counter()
    with ExitStack() as stack:
        tiles = SurfaceTiles(args.world, stack)
        def prepare(site):
            center = Point(site["center"][0], -site["center"][1])
            return build_site(site, graph, tiles.around(center, 415.), by_id[site["id"]], counts)

        for i, site in enumerate(sites):
            sites[i] = prepare(site)
            update_counts(counts, sites[i])
        print(json.dumps({"initial_sites": len(sites), **counts}, ensure_ascii=False), flush=True)
        complete = {s["district"] for s in sites if s["vehicleRoutes"] and s["walkRoutes"]}
        missing = {name: district for name, district in districts.items() if name not in complete}
        if missing:
            alternatives = streetscape.movement_scenarios(args.world, args.paint, args.facilities,
                args.crosswalk_polygons, args.crosswalk_locations, missing, projection, tiles.size)
            used = {site["id"] for site in sites}
            for name, district in missing.items():
                anchor = next(s["center"] for s in sites if s["district"] == name)
                candidates = sorted(alternatives[name],
                    key=lambda s: hypot(s["center"][0] - anchor[0], s["center"][1] - anchor[1]))
                for option in [s for s in candidates if s["id"] not in used][:22]:
                    demo = prepare(option)
                    if demo["walkRoutes"] and demo["vehicleRoutes"]:
                        sites.append(demo)
                        update_counts(counts, demo)
                        print(f"{name}: {demo['id']}", flush=True)
                        break
    args.output.write_text(json.dumps(sites, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(json.dumps({"sites": len(sites), **counts}, ensure_ascii=False))


if __name__ == "__main__":
    main()
