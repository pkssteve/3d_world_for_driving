"""Render the road-supported portion of verified Seoul crosswalk polygons as a separate mesh."""

import argparse
import gzip
from hashlib import sha256
import json
from math import ceil, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from shapely import STRtree, polygons, union_all
from shapely.geometry import Polygon, shape

from _output import reuse_file, write_json
from _tile_mesh import Layer, read_glb, write_glb


def local_surface(mesh, area, flat=False):
    if mesh is None:
        return Polygon()
    vertices, indices = mesh
    faces = vertices[indices]
    if flat:
        faces = faces[np.all(np.abs(faces[:,:,1]) <= .002,axis=1)]
    xy = polygons(faces[:,:,[0,2]]*[1,-1])
    tree = STRtree(xy)
    return union_all(xy[tree.query(area,predicate="intersects")],grid_size=.001)


def stripe_footprints(original, supported):
    rectangle = original.minimum_rotated_rectangle
    a,b,c,d,_ = np.asarray(rectangle.exterior.coords)
    dx,dy = max((b-a,d-a),key=lambda v:hypot(*v))
    extent = hypot(dx,dy)
    along = np.array([dx,dy])/extent
    normal = np.array([-dy,dx])/extent
    width = min(hypot(*(b-a)),hypot(*(d-a)))
    center = np.array(rectangle.centroid.coords[0])
    corner = center-extent*along*.5-(width+.004)*normal*.5
    strips = []
    for i in range(ceil(extent)):
        first = corner+i*along
        last = first+min(.50,extent-i)*along
        bands = Polygon([first,last,last+(width+.004)*normal,first+(width+.004)*normal])
        strips.append(bands.intersection(supported,grid_size=.001))
    return union_all(strips,grid_size=.001)


def stage(tile, collection, crosswalk_ids, output):
    payload = collection.read_bytes()
    features = json.loads(gzip.decompress(payload) if collection.suffix == ".gz" else payload)
    selected = {f["id"]:f for f in features["features"] if f["id"] in crosswalk_ids}
    if set(selected) != set(crosswalk_ids):
        raise ValueError("Use explicit crosswalk IDs present in the verified facility and polygon collection.")
    layers = read_glb(tile)
    paint = Layer()
    reports = []
    for key,feature in selected.items():
        source = shape(feature["geometry"])
        if source.is_empty or source.geom_type not in ("Polygon","MultiPolygon") or not source.is_valid:
            raise ValueError(f"The source crossing {key} must have a valid surveyed area.")
        area = source.buffer(2.)
        flat = local_surface(layers["Road"],area,flat=True)
        crossing = local_surface(layers.get("Crosswalk"),area)
        obstacles = union_all([local_surface(layers.get(name),area) for name in ("Buildings","Water","Rail")],grid_size=.001)
        supported = source.intersection(flat,grid_size=.001).difference(obstacles,grid_size=.001)
        wanted = supported.difference(crossing,grid_size=.001)
        if wanted.is_empty:
            continue
        stripes = stripe_footprints(source,wanted)
        paint.surface(stripes,.038)
        reports.append({"crosswalk_id":key,"surveyed_area_m2":source.area,
                        "flat_road_supported_area_m2":supported.area,
                        "supported_fraction":supported.area/source.area,
                        "existing_crosswalk_overlap_m2":source.intersection(crossing).area,
                        "paint_area_m2":stripes.area,
                        "source_center_to_polygon_m":feature["properties"]["source_center_offset_m"],
                        "pedestrian_signal_reported":feature["properties"]["pedestrian_signal_reported"]})
    if not paint.indices:
        raise ValueError("The supplied crossing polygons reveal no new supported road paint.")
    meshes = write_glb(output,{"Crosswalk":paint},"Seoul traffic-facility crosswalk geometry with simulated marking pattern. © OpenStreetMap contributors, ODbL 1.0, for underlying road support.")
    return {"scope":"Separate paint mesh from published crosswalk boundaries over flat Mapo roads.",
            "source_tile":tile.name,"source_tile_sha256":sha256(tile.read_bytes()).hexdigest(),
            "source_collection_sha256":sha256(payload).hexdigest(),"crosswalks":reports,
            "stripe_rendering_width_m":.50,"stripe_rendering_period_m":1.,"paint_height_above_flat_road_m":.038,
            "mesh":meshes,"glb_sha256":sha256(output.read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-tile","collection","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    parser.add_argument("--crosswalk",action="append",required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use new paths for the supplemental mesh and report.")
    with TemporaryDirectory(dir=args.output.parent) as working:
        staged = Path(working)/args.output.name
        record = stage(args.source_tile,args.collection,args.crosswalk,staged)
        reuse_file(staged,args.output)
    write_json(args.report,record)


if __name__ == "__main__":
    main()
