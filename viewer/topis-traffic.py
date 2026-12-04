"""Aggregate the official 12 monthly Seoul TOPIS traffic-count workbooks."""
import argparse
from collections import defaultdict
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re

from openpyxl import load_workbook
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import transform
from shapely import STRtree

PERIODS = {"morning": range(6, 10), "day": range(10, 18), "night": range(18, 24), "dawn": range(6)}
SOURCE = "https://topis.seoul.go.kr/refRoom/openRefRoom_2.do"


def district_map(scene, projection):
    districts = json.loads((scene / "seoul-boundaries.geojson").read_text())["features"]
    project = Transformer.from_crs(4326, projection, always_xy=True)
    names = [feature["properties"]["name"] for feature in districts]
    areas = [transform(project.transform, shape(feature["geometry"])) for feature in districts]
    return names, STRtree(areas), project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("workbooks", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.scene / "manifest.json").read_text())
    names, areas, project = district_map(args.scene, manifest["projection"])
    workbooks = sorted(args.workbooks.glob("*.xlsx"))
    if len(workbooks) != 12:
        raise ValueError("The annual average requires all 12 monthly workbooks.")
    locations, counts, sum_counts = {}, defaultdict(lambda: [0] * 24), defaultdict(lambda: [0] * 24)
    files = {}
    for file in workbooks:
        files[file.name] = sha256(file.read_bytes()).hexdigest()
        with closing(load_workbook(file, read_only=True, data_only=True)) as book:
            rows = book.worksheets[1].values
            header = next(rows)
            date_at, station_at, direction_at = (header.index(k) for k in ("일자", "지점번호", "방향"))
            hourly_at = header.index("0시")
            if tuple(header[hourly_at:hourly_at + 24]) != tuple(f"{h}시" for h in range(24)):
                raise ValueError(f"Unexpected TOPIS hourly layout in {file}.")
            dates = set()
            for row in rows:
                date, station, direction = row[date_at], row[station_at], row[direction_at]
                if not isinstance(date, int) or not isinstance(station, str) or direction not in ("유출", "유입"):
                    continue
                key = station, direction
                if (key, date) in dates:
                    raise ValueError(f"Duplicate station-direction date {key, date}")
                dates.add((key, date))
                for hour, value in enumerate(row[hourly_at:hourly_at + 24]):
                    # The workbook legend uses an empty cell for incomplete counts.
                    if isinstance(value, (int, float)) and value >= 0:
                        sum_counts[key][hour] += value
                        counts[key][hour] += 1
            locations_sheet = book.worksheets[2].values
            header = next(locations_sheet)
            station_at, label_at, lat_at, lon_at, address_at = (header.index(k) for k in
                ("지점번호", "지점명칭", "위도", "경도", "주소"))
            direction_at = header.index("방향") if "방향" in header else None
            station = None
            for row in locations_sheet:
                station = row[station_at] or station
                lat, lon, address = row[lat_at], row[lon_at], row[address_at]
                if not station or not lat or not lon:
                    continue
                directions = [row[direction_at]] if direction_at is not None else ["유입", "유출"]
                x, y = project.transform(float(lon), float(lat))
                if not (-60000 < x < 60000 and -60000 < y < 60000):
                    continue
                match = areas.query(Point(x, y), predicate="covered_by")
                named = next((name for name in names if name in (address or "").split()), None)
                if len(match) or named:
                    for direction in directions:
                        if direction in ("유입", "유출"):
                            locations[station, direction] = (row[label_at],
                                names[int(match[0])] if len(match) else named, [round(x, 1), round(-y, 1)])

    stations = []
    for key, (label, district, xy) in sorted(locations.items()):
        samples = counts[key]
        # A minimum for every hour stops an incomplete detector profile dominating a district.
        if min(samples) < 30:
            continue
        volume = [sum_counts[key][hour] / samples[hour] for hour in range(24)]
        means = [round(sum(volume[hour] for hour in hours) / len(hours), 2) for hours in PERIODS.values()]
        stations.append({"station": key[0], "direction": key[1], "name": label,
                         "district": district, "xy": xy, "vehicles_per_hour": means,
                         "minimum_observed_days": min(samples)})
    if len(stations) < 120:
        raise ValueError(f"Insufficient valid geocoded measurements: {len(stations)}")
    result = {"source": SOURCE, "year": 2025, "periods_kst": {k: list(v) for k, v in PERIODS.items()},
              "monthly_workbook_sha256": files, "stations": stations}
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{len(stations)} measured station-directions across {len({s['district'] for s in stations})} districts.")


if __name__ == "__main__":
    main()
