"""Combine Seoul's published bus coordinates with mapped metro entrances."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from math import atan2, floor, hypot
from pathlib import Path
from zipfile import ZipFile

import openpyxl
from pyproj import Transformer
from shapely import STRtree, points
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform

BUS_SOURCE = "https://data.seoul.go.kr/dataList/OA-15067/S/1/datasetView.do"
RAIL_SOURCE = "https://www.data.go.kr/data/15171250/fileData.do"
OSM = "https://www.openstreetmap.org/copyright"


def surface_roads(path):
    roads = []
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as items:
        for row in items:
            way = json.loads(row)
            tags = way["tags"]
            if tags.get("tunnel") not in (None, "no") or tags.get("layer", "0") != "0":
                continue
            roads.append(LineString(way["xy_m"]))
    return roads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("osm", type=Path)
    parser.add_argument("bus", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--rail",type=Path)
    args = parser.parse_args()
    scene = args.scene
    manifest = json.loads((scene/"manifest.json").read_text())
    tf = Transformer.from_crs(4326,manifest["projection"],always_xy=True)
    boundaries = json.loads((scene/"seoul-boundaries.geojson").read_text())["features"]
    district_shapes = [transform(tf.transform,shape(b["geometry"])) for b in boundaries]
    district_tree = STRtree(district_shapes)
    roads = surface_roads(scene/"seoul-motor-ways.zip")
    road_index = STRtree(roads)
    transit_data = json.loads(args.osm.read_text())["transit"]
    rail_centers, exits, shelters = [], [], []
    for id_,kind,(lon,lat),tags in transit_data:
        x,y = tf.transform(lon,lat)
        if kind=="bus":
            if tags.get("shelter")=="yes":
                shelters.append(Point(x,y))
            continue
        name=tags.get("name:ko") or tags.get("name") or ""
        if kind=="subway_entrance":
            exits.append((float(x),float(y),str(tags.get("ref","")),name))
        elif name and tags.get("station") not in ("funicular","monorail","aerialway"):
            rail_centers.append((float(x),float(y),name.removesuffix("역")+"역",str(id_)))
    if args.rail:
        with args.rail.open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                lon = float(row["환승역X좌표"])
                lat = float(row["환승역Y좌표"])
                name = row["역한글명칭"]
                x,y = tf.transform(lon,lat)
                rail_centers.append((x,y,name.removesuffix("역")+"역","seoul"))
    station_index = STRtree(points([(x,y) for x,y,_,_ in rail_centers]))
    shelter_index = STRtree(shelters)
    by_cell = defaultdict(list)
    counts = Counter()
    districts = defaultdict(Counter)

    def add(kind,x,y,label,ref,canopy):
        origin = Point(x,y)
        where = district_tree.query(origin,predicate="covered_by")
        if not len(where):
            return False
        owner = boundaries[int(where[0])]["properties"]["name"]
        near = roads[int(road_index.nearest(origin))]
        dist = near.project(origin)
        behind, ahead = near.interpolate(max(0,dist-2)), near.interpolate(min(near.length,dist+2))
        angle = atan2(ahead.y-behind.y,ahead.x-behind.x)
        nearest = near.interpolate(dist)
        norm_x,norm_y=x-nearest.x,y-nearest.y
        # Positive local z faces the travel lane, negative z faces the sidewalk behind the shelter.
        if norm_x * (ahead.y-behind.y) - norm_y*(ahead.x-behind.x) > 0:
            angle += 3.141592653589793
        by_cell[f"{floor(x/160)},{floor(-y/160)}"].append(
            [round(x,2),round(-y,2),round(angle,5),kind,label,ref,int(canopy)])
        counts[kind]+=1
        districts[owner][kind]+=1
        return True

    table = openpyxl.load_workbook(args.bus,read_only=True,data_only=True)
    seen = set()
    skipped = Counter()
    for uid,ars,name,lon,lat,typ in list(table.active.values)[1:]:
        if typ in ("가상정류장","한강선착장") or not name or not lon or not lat or uid in seen:
            skipped[typ]+=1
            continue
        seen.add(uid)
        x,y = tf.transform(float(lon),float(lat))
        covered = bool(len(shelter_index.query(Point(x,y),predicate="dwithin",distance=14))) or typ=="중앙차로"
        if not add("bus",x,y,name,str(ars).zfill(5),covered):
            skipped["시 경계 밖"]+=1

    station_labels, nearby = set(), defaultdict(int)
    for x,y,ref,name in exits:
        n = station_index.nearest(Point(x,y))
        if n is None:
            continue
        cx,cy,station,_ = rail_centers[int(n)]
        if not name and hypot(cx-x,cy-y)>390:
            continue
        label = name if "역" in name else station
        unique_key = (round(x/5),round(y/5),ref)
        if unique_key in station_labels:
            continue
        station_labels.add(unique_key)
        if add("exit",x,y,label,ref,True):
            nearby[station]+=1
    for x,y,name,identity in rail_centers:
        mark = (name,round(x/150),round(y/150))
        if mark in station_labels or nearby[name] and identity!="seoul":
            continue
        station_labels.add(mark)
        add("station",x,y,name,"",False)

    args.output.write_text(json.dumps(by_cell,separators=(",",":"),ensure_ascii=False)+"\n")
    args.report.write_text(json.dumps({"counts":counts,"districts":districts,"excluded_bus_rows":skipped,
        "bus":BUS_SOURCE,"station":RAIL_SOURCE if args.rail else OSM,"entrances":OSM},
        ensure_ascii=False,indent=2)+"\n")
    print(dict(counts))


if __name__=="__main__":
    main()
