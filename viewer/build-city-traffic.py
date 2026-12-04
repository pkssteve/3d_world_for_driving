"""Build the directed surface-road network, signal approaches and Seoul traffic demand."""
import argparse
from collections import Counter, defaultdict, deque
import csv
from hashlib import sha256
import json
from math import atan2, cos, hypot, sqrt
from pathlib import Path
from statistics import mean, median
from zipfile import ZipFile

from pyproj import Transformer
from shapely import STRtree, points
from shapely.geometry import LineString, Point, shape
from shapely.ops import substring, transform

from road_width import road_width

ROAD_WEIGHTS = {
    "trunk": (.85, 15.), "primary": (.70, 13.), "secondary": (.50, 11.5),
    "tertiary": (.33, 9.5), "unclassified": (.20, 8.), "residential": (.16, 7.),
    "living_street": (.09, 5.), "trunk_link": (.38, 10.), "primary_link": (.38, 10.),
    "secondary_link": (.32, 9.), "tertiary_link": (.25, 8.),
}
SOURCE_TOLERANCE_M = 33.
SIGNAL_SOURCE = "https://data.seoul.go.kr/dataList/OA-15546/S/1/datasetView.do"
NGII_SOURCE = "https://www.data.go.kr/data/15059912/fileData.do"


def metric_regions(scene, project):
    features = json.loads((scene / "seoul-boundaries.geojson").read_text())["features"]
    names = [row["properties"]["name"] for row in features]
    index = STRtree([transform(project.transform, shape(row["geometry"])) for row in features])
    return names, index


def roads(source):
    with ZipFile(source) as archive, archive.open("seoul-motor-ways.ndjson") as items:
        for raw in items:
            row = json.loads(raw)
            tag = row["tags"]
            if (tag["highway"] not in ROAD_WEIGHTS or tag.get("layer", "0") != "0"
                    or tag.get("bridge") not in (None, "no") or tag.get("tunnel") not in (None, "no")
                    or tag.get("access") in ("no", "private") or tag.get("motor_vehicle") in ("no", "private")
                    or len(row["nodes"]) != len(row["xy_m"])):
                continue
            yield row


def graph(source):
    xy, links, directed = {}, defaultdict(set), {}
    for row in roads(source):
        tags = row["tags"]
        kind = tags["highway"]
        nodes = row["nodes"]
        xy.update((n, (x, -y)) for n, (x, y) in zip(nodes, row["xy_m"], strict=True))
        one_way = tags.get("oneway", "yes" if tags.get("junction") == "roundabout" else "no").lower()
        two_way = one_way in ("no", "false", "0")
        backward = one_way in ("-1", "reverse")
        if not (two_way or backward or one_way in ("yes", "true", "1")):
            continue
        width = road_width(tags)
        lanes = tags.get("lanes", "")
        lanes = int(lanes) if lanes.isdigit() and 0 < int(lanes) <= 14 else (2 if two_way else 1)
        lane_width = width / lanes
        if lane_width < 2.05:
            continue
        offset = lane_width / 2 if two_way else (width - lane_width) / 2
        speed = ROAD_WEIGHTS[kind][1]
        max_speed = tags.get("maxspeed", "")
        if max_speed.isdigit():
            speed = min(speed, max(3, int(max_speed) / 3.6))
        attrs = (kind, width, offset, speed, row["districts"][0], tags.get("junction"), row["id"], lanes)
        for u, v in zip(nodes, nodes[1:]):
            if u == v or hypot(xy[u][0] - xy[v][0], xy[u][1] - xy[v][1]) < .35:
                continue
            links[u].add(v)
            links[v].add(u)
            if not backward:
                directed[u, v] = attrs
            if two_way or backward:
                directed[v, u] = attrs
    return xy, links, directed


def connect_crosswalks(sites, xy, links, directed):
    # Insert a stop location at existing pedestrian scenarios on the same surveyed road.
    preferred_ways = {site["road"] for site in sites if site.get("walkRoutes")}
    segments = defaultdict(dict)
    for (u, v), attrs in directed.items():
        if attrs[6] in preferred_ways:
            segments[attrs[6]][tuple(sorted((u, v)))] = LineString([xy[u], xy[v]])
    matched = {}
    for index, site in enumerate(sites):
        if not site.get("walkRoutes") or not segments[site["road"]]:
            continue
        point = Point(site["center"])
        parts = segments[site["road"]]
        pair, line = min(parts.items(), key=lambda row: row[1].distance(point))
        if line.distance(point) > 8:
            continue
        u, v = pair
        station = line.project(point)
        if station <= 1.2 or line.length - station <= 1.2:
            node = u if station <= 1.2 else v
        else:
            node = -index - 1
            xy[node] = tuple(line.interpolate(station).coords[0])
            del parts[pair]
            links[u].remove(v)
            links[v].remove(u)
            for a, b in ((u, v), (v, u)):
                if (a, b) in directed:
                    attrs = directed.pop((a, b))
                    directed[a, node] = directed[node, b] = attrs
            for end in (u, v):
                links[end].add(node)
                links[node].add(end)
                edge = tuple(sorted((end, node)))
                parts[edge] = LineString([xy[n] for n in edge])
        if len(links[node]) == 2:
            matched[node] = index
    return matched


def crossing_heads(node, site, xy, links, directed):
    x, z = xy[node]
    result = []
    for u in sorted(links[node]):
        if (u, node) not in directed:
            continue
        ux, uz = xy[u]
        length = hypot(x - ux, z - uz)
        dx, dz = (x - ux) / length, (z - uz) / length
        side = max(site["walk"], key=lambda p: -(p[0] - x) * dz + (p[1] - z) * dx)
        px, pz = side[0] - 1.1 * dx, side[1] - 1.1 * dz
        mx, mz = site["mount"]
        source = 0
        if hypot(px - mx, pz - mz) < 3:
            px, pz, source = mx, mz, 1
        result.append([round(px, 2), round(pz, 2), round(atan2(-dx, -dz), 4), source, 0, [u], 4])
    return result


def vehicle_mounts(source, projection):
    project = Transformer.from_crs(5186, projection, always_xy=True)
    with source.open(encoding="cp949", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                if int(row["신호등수량"] or 0) + int(row["배면등수량"] or 0) <= 0:
                    continue
                x, y = project.transform(float(row["X좌표"]), float(row["Y좌표"]))
                if abs(x) > 40000 or abs(y) > 30000:
                    continue
            except (TypeError, ValueError):
                continue
            yield x, -y, row["부착대관리번호"], 1


def ngii_mounts(sources, projection):
    # Optional official NGII C1_TRAFFICLIGHT file(s), with the accompanying .prj.
    if not sources:
        return
    import shapefile
    from pyproj import CRS
    for source in sources:
        project = Transformer.from_crs(CRS.from_wkt(source.with_suffix(".prj").read_text()), projection, always_xy=True)
        with shapefile.Reader(str(source)) as reader:
            for item in reader.iterShapeRecords():
                if len(item.shape.points) != 1:
                    continue
                x, y = project.transform(*item.shape.points[0][:2])
                yield x, -y, str(item.record.as_dict().get("ID", item.record.oid)), 2


def cits_centres(source, project):
    if not source:
        return
    with source.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            try:
                x, y = project.transform(float(row["MAP_CTPT_INT_LOT"]), float(row["MAP_CTPT_INT_LAT"]))
            except (TypeError, ValueError):
                continue
            yield x, -y


def signal_candidates(xy, links, directed, regions, cits, mounts):
    candidates = []
    for node, adjacent in links.items():
        if len(adjacent) < 3 or not any((u, node) in directed for u in adjacent):
            continue
        if all((directed.get((u, node)) or directed[node, u])[5] == "roundabout" for u in adjacent):
            continue
        candidates.append(node)
    locations = points([xy[n] for n in candidates])
    tree = STRtree(locations)
    _, idx = tree.query_nearest(points(cits), max_distance=24, all_matches=False) if cits else ((), ())
    confirmed = {candidates[i] for i in idx}
    assigned = defaultdict(list)
    seen = set()
    for x, z, identity, source in mounts:
        point = Point(x, z)
        bounds = tree.query(point, predicate="dwithin", distance=SOURCE_TOLERANCE_M)
        if not len(bounds):
            continue
        node = min((candidates[i] for i in bounds), key=lambda n: point.distance(Point(xy[n])) -
                   (4 if n in confirmed else 0) - min(4, len(links[n]) - 3))
        unique = (node, source, round(x, 1), round(z, 1))
        if unique not in seen:
            seen.add(unique)
            assigned[node].append((x, z, identity, source))
    inside = regions.query(points([(xy[n][0], -xy[n][1]) for n in candidates]), predicate="covered_by")
    zones = {candidates[i]: int(d) for i, d in zip(*inside, strict=True)}
    skipped = 0
    for node in list(zones):
        if node in confirmed or assigned[node]:
            continue
        axes = []
        x, z = xy[node]
        widths = []
        for neighbour in links[node]:
            nx, nz = xy[neighbour]
            heading = atan2(nz - z, nx - x)
            widths.append((directed.get((neighbour, node)) or directed[node, neighbour])[1])
            if not any(abs(cos(heading - angle)) > .90 for angle in axes):
                axes.append(heading)
        if max(widths) < 6 and len(axes) <= 2:
            del zones[node]
            skipped += 1
    return zones, assigned, confirmed, skipped


def signal_approaches(node, adjacent, xy, directed, available):
    x, z = xy[node]
    selected, geometry = set(), []
    inbound = []
    for u in adjacent:
        if (u, node) not in directed:
            continue
        _, width, _, _, _, _, _, _ = directed[u, node]
        ux, uz = xy[u]
        length = hypot(ux - x, uz - z)
        dx, dz = (x - ux) / length, (z - uz) / length
        # Place a forward-facing head on the right-hand verge of the incoming arm.
        other_width = max((directed.get((v, node)) or directed[node, v])[1] for v in adjacent if v != u)
        station = min(22, max(7.5, other_width / 2 + 4))
        lateral = width / 2 + 1
        expected_x, expected_z = x - dx * station - dz * lateral, z - dz * station + dx * lateral
        inbound.append((u, dx, dz, width, station, expected_x, expected_z))
    # A single head may serve two nearly parallel digitised links for one approach.
    approaches = []
    for u, dx, dz, width, station, px, pz in sorted(inbound, key=lambda a: (-a[3], a[0])):
        same = next((item for item in approaches if dx * item[1] + dz * item[2] > .94), None)
        if same is None:
            approaches.append([u, dx, dz, width, station, px, pz, [u]])
        else:
            same[-1].append(u)
    for _, dx, dz, width, station, px, pz, incoming in approaches:
        compatible = []
        for index, (mx, mz, _, source) in enumerate(available):
            if index in selected:
                continue
            along, across = (mx - x) * dx + (mz - z) * dz, -(mx - x) * dz + (mz - z) * dx
            if -30 <= along <= 4 and .4 <= across <= width / 2 + 10:
                error = hypot(mx - px, mz - pz)
                if error <= 18:
                    compatible.append((-source, error, index, mx, mz))
        source = 0
        if compatible:
            priority, _, index, px, pz = min(compatible)
            source = -priority
            selected.add(index)
        angle = atan2(-dx, -dz)
        geometry.append([round(px, 2), round(pz, 2), round(angle, 4), source, 0, incoming, station])
    # Group mutually opposite approaches into one phase; perpendicular/skewed approaches run separately.
    for index, approach in enumerate(geometry):
        opposite = next((j for j in range(index) if cos(approach[2] - geometry[j][2]) < -.91
                         and sum(item[4] == geometry[j][4] for item in geometry[:index]) == 1), None)
        approach[4] = index if opposite is None else geometry[opposite][4]
    phase_ids = {phase: i for i, phase in enumerate(sorted({a[4] for a in geometry}))}
    for approach in geometry:
        approach[4] = phase_ids[approach[4]]
    return geometry


def chains(xy, links, directed, candidates):
    # Compress intermediate shape nodes; preserve every branch, attribute change and cycle seam.
    ends = set(candidates)
    for node, adjacent in links.items():
        if len(adjacent) != 2:
            ends.add(node)
            continue
        a, b = adjacent
        if directed.get((a, node)) != directed.get((node, b)) or directed.get((b, node)) != directed.get((node, a)):
            ends.add(node)
    used = set()
    for begin, next_node in directed:
        if begin not in ends or (begin, next_node) in used:
            continue
        nodes = [begin, next_node]
        used.add((begin, next_node))
        while nodes[-1] not in ends:
            a, b = nodes[-2:]
            turn = next((v for v in links[b] if v != a and (b, v) in directed), None)
            if turn is None or (b, turn) in used:
                break
            used.add((b, turn))
            nodes.append(turn)
        yield nodes, directed[begin, next_node]
    # Closed ways without attributes or topology changes have no natural seam.
    for begin, end in directed:
        if (begin, end) not in used:
            yield [begin, end], directed[begin, end]


def lane_points(nodes, xy, offset, outgoing_cut, incoming_cut):
    raw = LineString([xy[node] for node in nodes])
    # In the viewer's X/Z frame right is the positive offset.
    lane = raw.offset_curve(offset, join_style="mitre", mitre_limit=1.5)
    if lane.geom_type != "LineString" or lane.length < .4:
        return None
    if lane.project(Point(raw.coords[0])) > lane.project(Point(raw.coords[-1])):
        lane = lane.reverse()
    width = lane.length
    a = min(outgoing_cut, width * .27)
    b = width - min(incoming_cut, width * .27)
    trimmed = substring(lane, a, b).simplify(.13)
    if trimmed.length < .5:
        return None
    points_ = [[round(x, 2), round(z, 2)] for x, z in trimmed.coords]
    return points_ if len({tuple(p) for p in points_}) > 1 else None


def traffic_profiles(topis, names, district_stats, apartment_counts):
    by_district = defaultdict(list)
    for row in topis["stations"]:
        # Urban expressway monitors use a different road category from the street fleet.
        if not row["station"].startswith("F"):
            by_district[row["district"]].append(row)
    all_directions = [row for rows in by_district.values() for row in rows]
    baseline = [median(row["vehicles_per_hour"][i] for row in all_directions) for i in range(4)]
    density = {name: (row["building_features"] + apartment_counts.get(name, 0) * 2) / row["area_km2"]
               for name, row in district_stats.items()}
    base_density = median(density.values())
    result = []
    for name in names:
        samplers = by_district[name]
        factor = max(.55, min(1.35, sqrt(density[name] / base_density)))
        hourly = [mean(row["vehicles_per_hour"][i] for row in samplers) if samplers else baseline[i] * factor
                  for i in range(4)]
        result.append({"district": name, "vehicles_per_hour": [round(q, 1) for q in hourly],
                       "stations": len({row["station"] for row in samplers}), "directions": len(samplers),
                       "source": "TOPIS" if samplers else "building-apartment-estimate",
                       "building_features": district_stats[name]["building_features"],
                       "apartment_buildings": apartment_counts.get(name), "density_factor": round(factor, 3)})
    return result


def build_network(xy, links, directed, zones, signals, names):
    # The generation layer retains topology even where no eligible simulated car can enter.
    signal_index = {node: i for i, node in enumerate(signals)}
    nodes, edges, ids = [], [], {}
    def node_id(n):
        if n not in ids:
            ids[n] = len(nodes)
            nodes.append([*xy[n], signal_index.get(n, -1), []])
        return ids[n]
    for path, attrs in chains(xy, links, directed, zones):
        kind, _, offset, speed, district, _, way, lanes = attrs
        u, v = path[0], path[-1]
        group, cut = -1, 0
        signal = signals.get(v)
        if signal:
            for head in signal:
                if path[-2] in head[-2]:
                    group, cut = head[4], head[-1]
                    break
        # Junctions get a short connector between incoming and outgoing lane centre lines.
        start_cut = 3.5 if len(links[u]) >= 3 else .35
        end_cut = max(3.5 if len(links[v]) >= 3 else .35, min(cut, 9))
        points_ = lane_points(path, xy, offset, start_cut, end_cut)
        if not points_:
            continue
        load = ROAD_WEIGHTS[kind][0] * min(1.35, sqrt(lanes / (2 if (path[1], u) in directed else 1)))
        edges.append([node_id(u), node_id(v), group, speed, names.index(district), round(load, 3),
                      points_, way])
        nodes[ids[u]][3].append(len(edges) - 1)

    # Prune routes that would require an implicit U-turn or have no continuing movement.
    predecessors = [[] for _ in edges]
    options = []
    for i, (start, end, *_) in enumerate(edges):
        turns = []
        for next_edge in nodes[end][3]:
            if edges[next_edge][1] != start:
                turns.append(next_edge)
                predecessors[next_edge].append(i)
        options.append(turns)
    exits = [len(turns) for turns in options]
    queue = deque(i for i, count in enumerate(exits) if count == 0)
    viable = [True] * len(edges)
    while queue:
        index = queue.popleft()
        viable[index] = False
        for previous in predecessors[index]:
            exits[previous] -= 1
            if exits[previous] == 0:
                queue.append(previous)
    remap = {i: j for j, i in enumerate(i for i, ok in enumerate(viable) if ok)}
    for node in nodes:
        node[3] = [remap[i] for i in node[3] if viable[i]]
    return nodes, [edge + [[remap[j] for j in options[i] if viable[j]]]
                   for i, edge in enumerate(edges) if viable[i]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--topis", type=Path, required=True)
    parser.add_argument("--scenarios", type=Path)
    parser.add_argument("--mounts", type=Path, required=True)
    parser.add_argument("--cits", type=Path)
    parser.add_argument("--ngii", type=Path, nargs="*", default=[])
    parser.add_argument("--apartments", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    manifest = json.loads((args.scene / "manifest.json").read_text())
    projection = manifest["projection"]
    project = Transformer.from_crs(4326, projection, always_xy=True)
    names, regions = metric_regions(args.scene, project)
    xy, links, directed = graph(args.scene / "seoul-motor-ways.zip")
    sites = json.loads(args.scenarios.read_text()) if args.scenarios else []
    crossing_nodes = connect_crosswalks(sites, xy, links, directed)
    print(f"Raw surface network: {len(links)} nodes, {len(directed)} directed segments.", flush=True)
    mounts = [*ngii_mounts(args.ngii, projection), *vehicle_mounts(args.mounts, projection)]
    zones, assigned, confirmed, narrow_skipped = signal_candidates(xy, links, directed, regions,
                                                    list(cits_centres(args.cits, project)), mounts)
    signals = {node: signal_approaches(node, links[node], xy, directed, assigned[node]) for node in zones}
    signals = {node: heads for node, heads in signals.items() if heads}
    junction_count = len(signals)
    for node, index in crossing_nodes.items():
        zones[node] = names.index(sites[index]["district"])
        signals[node] = crossing_heads(node, sites[index], xy, links, directed)
    nodes, edges = build_network(xy, links, directed, zones, signals, names)
    topis = json.loads(args.topis.read_text())
    apartments = json.loads(args.apartments.read_text())
    if set(apartments) != set(names) or not all(apartments.values()):
        raise ValueError("Apartment counts must cover all 25 districts.")
    profiles = traffic_profiles(topis, names, manifest["districts"], apartments)
    compact_signals = []
    district_counts = defaultdict(Counter)
    source_counts = Counter()
    for node, approaches in signals.items():
        counts = Counter(head[3] for head in approaches)
        status = "survey" if counts[1] or counts[2] or node in confirmed else "estimated"
        district_counts[names[zones[node]]].update({status: 1, "heads": len(approaches)})
        source_counts.update(counts)
        phases = 1 + max(head[4] for head in approaches)
        compact_signals.append([*xy[node], phases, [head[:5] for head in approaches],
                                int(node in confirmed), zones[node], crossing_nodes.get(node, -1)])
    assert len(district_counts) == 25
    assert all(nodes[end][3] for _, end, *_ in edges)
    result = {"nodes": nodes, "edges": edges, "signals": compact_signals,
              "periods": list(topis["periods_kst"]), "profiles": profiles}
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    report = {"eligible_junctions": junction_count, "narrow_two_street_junctions_skipped": narrow_skipped,
              "linked_pedestrian_crossings": len(crossing_nodes), "junctions_by_district": district_counts,
              "approach_heads": {"estimated": source_counts[0], "seoul": source_counts[1], "ngii": source_counts[2]},
              "cits_confirmed_junctions": len(confirmed.intersection(signals)),
              "vehicle_edges": len(edges), "vehicle_nodes": len(nodes), "traffic_profiles": profiles,
              "cits_source": "https://data.seoul.go.kr/dataList/OA-21674/L/1/datasetView.do",
              "apartment_source": "https://www.data.go.kr/data/15106861/fileData.do",
              "station_directions_including_expressways": len(topis["stations"]),
              "signal_mounts": {"source": SIGNAL_SOURCE, "sha256": sha256(args.mounts.read_bytes()).hexdigest()},
              "ngii": {"source": NGII_SOURCE, "input_layers": [p.name for p in args.ngii]},
              "topis": {"source": topis["source"], "year": topis["year"], "periods_kst": topis["periods_kst"]}}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print({key: report[key] for key in ("eligible_junctions", "approach_heads", "cits_confirmed_junctions", "vehicle_edges")})


if __name__ == "__main__":
    main()
