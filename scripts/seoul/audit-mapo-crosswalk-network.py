"""Compare Seoul crossing lines, recorded endpoints, and the existing Mapo pedestrian mesh."""

import argparse
from collections import Counter
import csv
from functools import lru_cache
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from pyproj import Transformer
from shapely import STRtree, from_wkt, polygons
from shapely.geometry import Point, shape
from shapely.ops import transform

from _district_geo import PROJECTION
from _output import write_json
from _tile_mesh import read_glb


PUBLIC_DATA = "https://data.seoul.go.kr/dataList/{}/S/1/datasetView.do"
SEPARATED_FIELDS = ("고가도로", "지하철네트워크", "교량", "터널", "육교", "건물내")


def read_network(path, dataset):
    payload = path.read_bytes()
    reader = csv.DictReader(StringIO(payload.decode("cp949")))
    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True).transform
    links, nodes, source_rows = {}, {}, []
    for row in reader:
        if row["시군구명"] != "마포구" or row["시군구코드"] != "1144000000":
            raise ValueError("Download the Seoul worksheet using its Mapo-gu district filter.")
        kind = row["노드링크 유형"]
        if kind == "NODE":
            identifier = row["노드 ID"]
            if identifier in nodes:
                raise ValueError(f"Duplicate pedestrian node {identifier}.")
            nodes[identifier] = transform(projection, from_wkt(row["노드 WKT"]))
        elif kind == "LINK":
            identifier = row["링크 ID"]
            if identifier in links:
                raise ValueError(f"Duplicate pedestrian link {identifier}.")
            line = transform(projection, from_wkt(row["링크 WKT"]))
            links[identifier] = {"geometry": line, "nodes": (row["시작노드 ID"], row["종료노드 ID"]),
                                 "type": row["링크 유형 코드"], "crosswalk": row.get("횡단보도") == "1",
                                 "grade_separated": any(row.get(key, "") not in ("", "0") for key in SEPARATED_FIELDS)}
        else:
            raise ValueError(f"Unexpected Seoul pedestrian row type {kind}.")
        source_rows.append((kind, identifier, row))
    if not links or not nodes:
        raise ValueError("The Seoul pedestrian file is empty or incomplete.")
    canonical = sha256()
    for _, _, row in sorted(source_rows):
        canonical.update(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
        canonical.update(b"\n")
    return links, nodes, {"catalog_url": PUBLIC_DATA.format(dataset), "bytes": len(payload),
                         "archive_sha256": sha256(payload).hexdigest(), "rows_sorted_sha256": canonical.hexdigest(),
                         "nodes": len(nodes), "links": len(links)}


def spatial_index(records):
    return list(records), STRtree([record["geometry"] for record in records.values()])


def nearest_links(endpoint, records, ids, tree):
    identifier = ids[int(tree.nearest(endpoint))]
    link = records[identifier]
    return {"id": identifier, "distance_m": endpoint.distance(link["geometry"]), "type": link["type"]}


def compare(crossing_id, crossing, link_id, link, nodes, separate, walkable):
    geometry = link["geometry"]
    if geometry.geom_type != "LineString" or geometry.is_empty or not geometry.length:
        return None
    endpoints = [Point(geometry.coords[0]), Point(geometry.coords[-1])]
    references = [nodes.get(node_id) for node_id in link["nodes"]]
    errors = None
    if all(reference is not None for reference in references):
        direct = [point.distance(other) for point, other in zip(endpoints, references)]
        reverse = [point.distance(other) for point, other in zip(reversed(endpoints), references)]
        errors = min((direct, reverse), key=sum)
    inside = geometry.intersection(crossing).length
    return {"crosswalk_id": crossing_id, "major_crosswalk_link": link_id, "published_link_type": link["type"],
            "source_endpoint_nodes": list(link["nodes"]), "source_endpoint_node_errors_m": errors,
            "source_link_length_m": geometry.length, "distance_to_survey_m": crossing.distance(geometry),
            "length_in_survey_m": inside, "fraction_in_survey": inside / geometry.length,
            "separate_walkable_approaches": [nearest_links(point, *separate) for point in endpoints],
            "all_walkable_approaches": [nearest_links(point, *walkable) for point in endpoints]}


def sidewalks_near(district):
    manifest = json.loads((district / "manifest.json").read_text())
    tile_m = manifest["tile_size_m"]
    files = {tuple(map(int, Path(row["path"]).stem.split("_")[1:])): district / row["path"]
             for row in manifest["tiles"]}

    @lru_cache(maxsize=6)
    def get_index(tile):
        layer = read_glb(files[tile]).get("Sidewalk")
        if layer is None:
            return None
        vertices, faces = layer
        mesh = polygons(vertices[faces][:, :, [0, 2]] * [1, -1])
        return STRtree(mesh), mesh

    def nearest(endpoint):
        distances = []
        for x in range(int((endpoint.x - 6) // tile_m), int((endpoint.x + 6) // tile_m) + 1):
            for y in range(int((endpoint.y - 6) // tile_m), int((endpoint.y + 6) // tile_m) + 1):
                if (x, y) not in files:
                    continue
                indexed = get_index((x, y))
                if indexed is not None:
                    tree, mesh = indexed
                    index = tree.nearest(endpoint)
                    if index is not None:
                        distances.append(mesh[index].distance(endpoint))
        return min(distances, default=None)

    return nearest


def audit(major, nodes, network, survey, nearby_sidewalk, focus):
    walkable = {key: row for key, row in network.items()
                if row["type"].startswith("1") and not row["grade_separated"] and not row["crosswalk"]}
    separate = {key: row for key, row in walkable.items() if row["type"].startswith("10")}
    major_ids, major_index = spatial_index(major)
    walkable_spatial = walkable, *spatial_index(walkable)
    separate_spatial = separate, *spatial_index(separate)
    if not walkable or not separate:
        raise ValueError("The published network must contain shared and separated pedestrian approaches.")
    candidates = []
    for crossing_id, crossing in sorted(survey.items()):
        for index in major_index.query(crossing, predicate="intersects"):
            link_id = major_ids[index]
            result = compare(crossing_id, crossing, link_id, major[link_id], nodes, separate_spatial, walkable_spatial)
            if result and result["length_in_survey_m"] >= 2.:
                candidates.append(result)
    verified = [row for row in candidates if row["fraction_in_survey"] >= .65
                and row["source_endpoint_node_errors_m"] is not None and max(row["source_endpoint_node_errors_m"]) <= .25]
    mapped = []
    for row in verified:
        line = major[row["major_crosswalk_link"]]["geometry"]
        distances = [nearby_sidewalk(Point(line.coords[side])) for side in (0, -1)]
        if all(distance is not None and distance <= 2. for distance in distances):
            mapped.append({**row, "existing_sidewalk_distances_m": distances})
    focused = []
    for crossing_id in focus:
        crossing = survey[crossing_id]
        link_id = major_ids[int(major_index.nearest(crossing))]
        focused.append(compare(crossing_id, crossing, link_id, major[link_id], nodes, separate_spatial, walkable_spatial))
    flags = {key for key, row in network.items() if row["crosswalk"]}
    return {"survey_crossings": len(survey), "network_crosswalk_flags": len(flags),
            "major_links_sharing_a_flagged_network_id": len(major.keys() & flags),
            "pairs_with_2m_or_more_in_survey": len(candidates), "verified_crossing_line_node_pairs": len(verified),
            "pairs_near_separated_published_approaches_at_both_ends": sum(
                max(point["distance_m"] for point in row["separate_walkable_approaches"]) <= 2. for row in verified),
            "verified_pairs_near_existing_mesh_sidewalk_at_both_ends": len(mapped),
            "verified_crosswalk_ids_near_existing_mesh_sidewalk_at_both_ends": len({row["crosswalk_id"] for row in mapped}),
            "mesh_approach_candidates": sorted(mapped, key=lambda row: (row["crosswalk_id"], row["major_crosswalk_link"])),
            "focused_crossings": focused}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pedestrian-network", "major-crosswalks", "survey", "district", "report"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--crosswalk", action="append", default=[])
    args = parser.parse_args()
    if args.report.exists():
        raise FileExistsError("Choose a new crosswalk audit report path.")
    broad, _, broad_source = read_network(args.pedestrian_network, "OA-21208")
    major, nodes, major_source = read_network(args.major_crosswalks, "OA-21209")
    payload = args.survey.read_bytes()
    features = json.loads(gzip.decompress(payload) if args.survey.suffix == ".gz" else payload)["features"]
    survey = {row["id"]: shape(row["geometry"]) for row in features}
    if len(survey) != len(features) or not set(args.crosswalk) <= survey.keys():
        raise ValueError("Use unique crosswalk IDs from the verified Mapo survey polygons.")
    report = audit(major, nodes, broad, survey, sidewalks_near(args.district), args.crosswalk)
    write_json(args.report, {"sources": {"network": broad_source, "major_crosswalks": major_source,
                                         "survey_sha256": sha256(payload).hexdigest()}, **report})


if __name__ == "__main__":
    main()
