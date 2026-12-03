"""Measure the built district roofs and public props around native Mapo routes."""

import argparse
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

import carla
import numpy as np
from pyproj import Transformer
import shapely
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform

from _district_geo import PROJECTION, local_boundary
from _output import write_json
from _tile_mesh import parts


def read_json(path):
    return json.loads(path.read_text())


def read_road_lines(payload, catalog):
    network = carla.Map("MapoRouteStreetscape", payload.decode())
    lengths = {int(row.get("id")): float(row.get("length"))
               for row in ET.fromstring(payload).findall("road")}
    line_cache = {}
    routes = []
    for row in catalog["lane_connected_routes"]:
        positions = []
        for key in map(tuple,row["road_lane_path"]):
            if key not in line_cache:
                road, lane = key
                length = lengths[road]
                sample_count = ceil(length / 4.)
                lane_points = []
                for index in range(sample_count+1):
                    s = .001 + (length-.002) * index/sample_count
                    waypoint = network.get_waypoint_xodr(road,lane,s)
                    if waypoint is None:
                        raise ValueError(f"Missing native route sample at {key}.")
                    center = waypoint.transform.location
                    lane_points.append((center.x,-center.y))
                if lane > 0:
                    lane_points.reverse()
                line_cache[key] = lane_points
            positions.extend(line_cache[key])
        routes.append(LineString(positions))
    return routes


def read_glb(path):
    payload = path.read_bytes()
    magic, version, size, json_bytes, kind = struct.unpack_from("<4sIIII", payload)
    if (magic, version, size, kind) != (b"glTF", 2, len(payload), 0x4E4F534A):
        raise ValueError(f"Invalid tile GLB {path}.")
    json_end = 20+json_bytes
    binary_size, binary_kind = struct.unpack_from("<II",payload,json_end)
    if binary_kind != 0x004E4942 or json_end+8+binary_size != size:
        raise ValueError(f"Invalid tile binary chunk {path}.")
    return json.loads(payload[20:json_end]), memoryview(payload)[json_end+8:]


def accessor(document, binary, index, kind, dtype, columns):
    item = document["accessors"][index]
    view = document["bufferViews"][item["bufferView"]]
    if (item["type"] != kind or item["componentType"] != (5126 if kind == "VEC3" else 5125)
            or view.get("byteStride") not in (None,4*columns) or view["buffer"] != 0):
        raise ValueError("Expected packed district mesh indices and float positions.")
    start = view.get("byteOffset",0) + item.get("byteOffset",0)
    return np.frombuffer(binary,dtype=dtype,count=item["count"]*columns,offset=start).reshape((-1,columns))


def roof_footprints(path, region):
    doc, binary = read_glb(path)
    roofs = []
    for mesh in doc["meshes"]:
        if mesh["name"] != "Buildings":
            continue
        for patch in mesh["primitives"]:
            index = patch["attributes"]["POSITION"]
            bounds = doc["accessors"][index]
            minimum, maximum = bounds["min"], bounds["max"]
            if not region.intersects(shapely.box(minimum[0], -maximum[2], maximum[0], -minimum[2])):
                continue
            vertices = accessor(doc,binary,index,"VEC3","<f4",3)
            indices = accessor(doc,binary,patch["indices"],"SCALAR","<u4",1).reshape((-1,3))
            triangles = vertices[indices].astype(np.float64)
            upward = np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])[:,1] > 1.e-9
            projected = np.stack((triangles[upward,:,0], -triangles[upward,:,2]),axis=-1)
            if len(projected):
                roofs.extend(shapely.polygons(projected))
    return shapely.union_all(roofs).intersection(region)


def selected_objects(path, proposals):
    data = read_json(path)
    if data["projection"] != PROJECTION:
        raise ValueError("The facility coordinates must match the district map projection.")
    objects = {layer: [Point(obj["x"],obj["y"]) for obj in values]
               for layer,values in data["features"].items()}
    if proposals is not None:
        project = Transformer.from_crs(4326,PROJECTION,always_xy=True)
        records = read_json(proposals)["features"]
        projected = [transform(project.transform,shape(row["geometry"])) for row in records]
        objects["separate_building_proposals"] = projected
        objects["separate_proposals_with_source_height_or_floors"] = [
            geom for geom,row in zip(projected,records,strict=True)
            if row["properties"].get("height_m") is not None or row["properties"].get("num_floors") is not None]
    return objects


def overlap_area(index, region):
    ids = index.query(region,predicate="intersects")
    return sum(float(value) for value in shapely.area(shapely.intersection(index.geometries[ids],region)))


def coverage(roof_index, proposal_index, obj_indices, region):
    roof_area = overlap_area(roof_index,region)
    extra_area = overlap_area(proposal_index,region)
    return {"area_m2":round(region.area,3),"rendered_roof_area_m2":round(roof_area,3),
            "rendered_roof_area_percent":round(100*roof_area/region.area,4) if not region.is_empty else 0.,
            "extra_footprint_m2_from_separate_proposals":round(extra_area,3),
            "coverage_percent_with_separate_proposals":round(100*(roof_area+extra_area)/region.area,4)
                if not region.is_empty else 0.,
            "objects":{key:len(index.query(region,predicate="intersects")) for key,index in obj_indices.items()}}


def run(args):
    manifest, catalog = read_json(args.manifest), read_json(args.catalog)
    opendrive = args.opendrive.read_bytes()
    if args.opendrive.suffix == ".gz":
        opendrive = gzip.decompress(opendrive)
    if manifest["projection"] != PROJECTION or manifest["map_coordinates"] != "meters, X east, Y south, Z up":
        raise ValueError("Use the checked Mapo district metric frame.")
    boundary = local_boundary(args.boundary)
    routes = read_road_lines(opendrive,catalog)
    route_regions = [line.buffer(max(args.radius_m)).intersection(boundary) for line in routes]
    scope = shapely.union_all(route_regions)
    meshes = []
    for tile in manifest["tiles"]:
        if "Buildings" not in tile["layers"]:
            continue
        roof = roof_footprints(args.manifest.parent/tile["path"],scope)
        if not roof.is_empty:
            meshes.append(roof)
    footprint_union = shapely.union_all(meshes)
    roof_index = shapely.STRtree(list(parts(footprint_union)))
    objects = selected_objects(args.facilities,args.proposals)
    indices = {key:shapely.STRtree(points) for key,points in objects.items()}
    proposed_union = shapely.union_all(objects.get("separate_building_proposals",[])).intersection(scope)
    proposal_index = shapely.STRtree(list(parts(proposed_union.difference(footprint_union))))
    regions = {}
    for radius in args.radius_m:
        areas = [line.buffer(radius).intersection(boundary) for line in routes]
        combined = shapely.union_all(areas)
        rows = []
        for route, area in zip(catalog["lane_connected_routes"],areas,strict=True):
            rows.append({"origin_junction_id":route["origin_junction_id"], "destination_junction_id":route["destination_junction_id"],
                         "public_signal_ids":route["candidate_cits_ids"], **coverage(roof_index,proposal_index,indices,area)})
        regions[str(radius)] = {"distinct_feature_footprints_and_points":coverage(roof_index,proposal_index,indices,combined),
            "routes_with_each_feature":{key:sum(row["objects"][key]>0 for row in rows) for key in objects},
            "routes_with_roof_area":sum(row["rendered_roof_area_m2"]>0 for row in rows),
            "routes_with_roof_or_separate_proposal_area":sum(
                row["rendered_roof_area_m2"]>0 or row["extra_footprint_m2_from_separate_proposals"]>0 for row in rows),
            "median_per_route_roof_area_percent":float(np.median([row["rendered_roof_area_percent"] for row in rows])),
            "per_route":rows}
    return {"scope":"Planar route-neighborhood coverage from placed GLB roof geometry and attributed public source features.",
            "native_route_fixture_sha256":sha256(opendrive).hexdigest(),
            "native_route_catalog_sha256":sha256(args.catalog.read_bytes()).hexdigest(),
            "mesh_manifest_sha256":sha256(args.manifest.read_bytes()).hexdigest(),
            "facility_source_sha256":sha256(args.facilities.read_bytes()).hexdigest(),
            "separate_proposal_sha256":sha256(args.proposals.read_bytes()).hexdigest() if args.proposals else None,
            "route_count":len(routes),"maximum_waypoint_sampling_step_m":4.,
            "relevant_mesh_tiles":len(meshes),"distinct_input_features":{key:len(items) for key,items in objects.items()},
            "buffers_m":regions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("opendrive","catalog","manifest","boundary","facilities","output"):
        parser.add_argument(f"--{field}",type=Path,required=True)
    parser.add_argument("--proposals",type=Path)
    parser.add_argument("--radius-m",type=float,nargs="+",default=[25.,50.])
    args = parser.parse_args()
    if any(not np.isfinite(radius) or radius<=0. for radius in args.radius_m):
        parser.error("Choose positive route neighborhood distances.")
    report = run(args)
    write_json(args.output,report)
    print(f"Measured {report['route_count']} routes across {report['relevant_mesh_tiles']} neighborhood tiles.")


if __name__ == "__main__":
    main()
