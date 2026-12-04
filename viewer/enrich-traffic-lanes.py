"""Attach direction-by-direction lane counts to the existing Seoul signal network."""
import argparse
from collections import Counter
import json
from pathlib import Path
from zipfile import ZipFile

from shapely.geometry import LineString, Point
from road_width import road_width


def count(text):
    return int(text) if text.isdigit() and 0 < int(text) < 15 else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", type=Path)
    parser.add_argument("roads", type=Path)
    parser.add_argument("directional", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    data = json.loads(args.network.read_text())
    directional = json.loads(args.directional.read_text())
    rules = {}
    with ZipFile(args.roads) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for row in rows:
            way = json.loads(row)
            tags = way["tags"]
            one_way = tags.get("oneway", "no") not in ("no", "0", "false")
            total = count(tags.get("lanes", "")) or (1 if one_way else 2)
            width = road_width(tags) / total
            surveyed = directional.get(str(way["id"]), ["", "", ""])
            forward, backward, middle = map(count, surveyed)
            if not one_way:
                usable = max(2, total - middle)
                forward = min(usable - 1, forward or (usable - backward if backward else (usable + 1) // 2))
                backward = min(usable - forward, backward or max(1, usable - forward))
                line = LineString([(x, -y) for x, y in way["xy_m"]]) if forward != backward else None
            else:
                forward = backward = total
                line = None
            rules[way["id"]] = (forward, backward, width, one_way, line)
    counts = Counter()
    multilanes = set()
    for edge in data["edges"]:
        start, end, _, _, _, _, _, way, _ = edge
        forward, backward, width, one_way, line = rules[way]
        form = forward
        if line is not None:
            a, b = data["nodes"][start][:2], data["nodes"][end][:2]
            if line.project(Point(a)) > line.project(Point(b)):
                form = backward
        # The original path is the rightmost lane of one-way roads, and the
        # innermost lane on bidirectional roads.
        direction = -1 if one_way else 1
        edge.extend([form, round(direction * width, 3)])
        counts[form] += 1
        if form > 1:
            multilanes.add(way)
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    result = {"edges": len(data["edges"]), "directional_edges_by_lane_count": counts,
              "multi_lane_way_records": len(multilanes), "source_directional_lane_tags": len(directional)}
    args.report.write_text(json.dumps(result, indent=2)+"\n")
    print(result)


if __name__ == "__main__":
    main()
