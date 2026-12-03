"""Match archived Seoul crossing polygons to current Mapo crossing records by identifier."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct
from zipfile import ZipFile

from openpyxl import load_workbook
from pyproj import CRS, Transformer
import shapefile
from shapely import make_valid
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform

from _district_geo import PROJECTION, local_boundary


LOCATIONS_URL = "https://data.seoul.go.kr/dataList/OA-23081/F/1/datasetView.do"
SURVEY_URL = "https://data.seoul.go.kr/dataList/OA-15554/F/1/datasetView.do"


def digest(path):
    checksum = sha256()
    with path.open("rb") as stream:
        while data := stream.read(1024*1024):
            checksum.update(data)
    return checksum.hexdigest()


def current_points(path):
    with ZipFile(path) as zipfile:
        if zipfile.testzip() is not None:
            raise ValueError("The Seoul crossing workbook failed ZIP CRC validation.")
    projection = Transformer.from_crs(5186,PROJECTION,always_xy=True)
    workbook = load_workbook(path,read_only=True,data_only=True)
    result = {}
    try:
        rows = workbook.active.iter_rows(values_only=True)
        columns = next(rows)
        keys = ("자치구","횡단보도관리번호","교차로관리번호","교차로명","보행등유무","X좌표","Y좌표")
        positions = [columns.index(key) for key in keys]
        for row in rows:
            district,identity,intersection,title,lights,x,y = (row[index] for index in positions)
            if district == "마포구" and identity and x is not None and y is not None:
                if identity in result:
                    raise ValueError(f"Duplicate crossing ID {identity} in the current workbook.")
                result[identity] = {"source_intersection_id":intersection,"source_intersection_title":title,
                    "pedestrian_signal_reported":lights == "유","location":Point(*projection.transform(x,y))}
    finally:
        workbook.close()
    if not result:
        raise ValueError("The current facility file contains no Mapo crossing positions.")
    return result


def dbf_fields(table):
    first = table.read(32)
    header,length = struct.unpack_from("<HH",first,8)
    columns = {}
    start = 1
    for _ in range((header-33)//32):
        record = table.read(32)
        name = record[:11].split(b"\0",1)[0].decode("ascii")
        columns[name] = slice(start,start+record[16])
        start += record[16]
    if start != length or not {"MGRNU","STAT_CDE"} <= columns.keys():
        raise ValueError("The crosswalk geometry dBase table lacks documented facility fields.")
    return header,length,columns


def extract(survey, boundary, current):
    with ZipFile(survey) as source:
        if source.testzip() is not None:
            raise ValueError("The archived Seoul facility source failed ZIP CRC validation.")
        member, = [name for name in source.namelist() if name.startswith("A004_A") and name.endswith(".zip")]
        contents = source.read(member)
    with ZipFile(BytesIO(contents)) as source:
        if source.testzip() is not None:
            raise ValueError("The A004_A polygon archive failed ZIP CRC validation.")
        crs = CRS.from_wkt(source.read("A004_A.prj").decode("ascii"))
        forward = Transformer.from_crs(crs,PROJECTION,always_xy=True).transform
        reverse = Transformer.from_crs(PROJECTION,crs,always_xy=True).transform
        bounds = transform(reverse,boundary.buffer(1.)).bounds
        counts = Counter()
        matched = []
        with (source.open("A004_A.shp") as geometry, source.open("A004_A.dbf") as table,
              shapefile.Reader(shp=geometry) as reader):
            header,size,columns = dbf_fields(table)
            for row in reader.iterShapes(bbox=bounds):
                polygon = transform(forward,shape(row.__geo_interface__))
                if not polygon.is_valid:
                    polygon = make_valid(polygon)
                    counts["geometry_topology_corrected"] += 1
                if not polygon.intersects(boundary):
                    continue
                counts["older_mapo_polygons"] += 1
                table.seek(header+row.oid*size)
                contents_row = table.read(size)
                if len(contents_row) != size:
                    raise ValueError("The geometry and facility table records are misaligned.")
                identity = contents_row[columns["MGRNU"]].decode("ascii").strip()
                if contents_row[0] == ord("*") or identity not in current:
                    continue
                counts["older_id_in_current_table"] += 1
                feature = current[identity]
                point = feature["location"]
                distance = polygon.distance(point)
                if (distance > 2. or polygon.geom_type not in ("Polygon","MultiPolygon")
                        or not 3. <= polygon.area <= 350.):
                    continue
                counts["older_polygon_current_center_within_2m"] += 1
                counts["pedestrian_signal_reported_with_polygon"] += feature["pedestrian_signal_reported"]
                matched.append({"type":"Feature","id":identity,"geometry":mapping(polygon),
                    "properties":{**{key:value for key,value in feature.items() if key != "location"},
                        "current_center_enu_m":[point.x,point.y],"source_center_offset_m":distance,
                        "source_area_m2":polygon.area,
                        "source_field_status":contents_row[columns["STAT_CDE"]].decode("ascii").strip()}})
    return matched,{"geometry_nested_sha256":sha256(contents).hexdigest(),"geometry_projection":crs.to_string(),
                    "verified_current_center_count":len(current),"counts":dict(counts)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("locations","survey-archive","boundary","output"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("Use a new path for the local crossing geometry collection.")
    rows,report = extract(args.survey_archive,local_boundary(args.boundary),current_points(args.locations))
    output = {"type":"FeatureCollection","local_projection":PROJECTION,"source":{**report,
        "geometry_catalog_url":SURVEY_URL,"geometry_archive_sha256":digest(args.survey_archive),
        "current_locations_url":LOCATIONS_URL,"current_locations_archive_sha256":digest(args.locations)},"features":rows}
    payload = (json.dumps(output,ensure_ascii=False,separators=(",",":"))+"\n").encode()
    args.output.write_bytes(gzip.compress(payload,mtime=0) if args.output.suffix == ".gz" else payload)


if __name__ == "__main__":
    main()
