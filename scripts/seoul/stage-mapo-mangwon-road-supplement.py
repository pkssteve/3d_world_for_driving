"""Fill the small road surface gap under the isolated Mangwon through route."""

import argparse
from hashlib import sha256
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import carla
import numpy as np
from shapely import STRtree, polygons, union_all
from shapely.geometry import Point, Polygon

from _output import reuse_file, write_json
from _tile_mesh import Layer, read_glb, write_glb


def local_surface(layer, area, flat=False):
    vertices, indices = layer
    faces = vertices[indices]
    if flat:
        faces = faces[np.all(np.abs(faces[:, :, 1]) < .002, axis=1)]
    projected = polygons(faces[:, :, [0, 2]] * [1, -1])
    tree = STRtree(projected)
    return union_all(tree.geometries[tree.query(area,predicate="intersects")],grid_size=.001)


def route_ribbon(payload):
    root = ET.fromstring(payload)
    network = carla.Map("MangwonRoadSupplement",payload.decode())
    ribbons, centers, probes = [], [], []
    for road,lane in ((80177,-3),(83344,-1),(66308,-2)):
        length = float(root.find(f"road[@id='{road}']").get("length"))
        if road == 80177:
            start,end = max(length-3.,.001),length-.001
        elif road == 83344:
            start,end = .001,length-.001
        else:
            start,end = .001,5.
        if not 0. <= start < end < length:
            raise ValueError(f"The source road {road} must retain its required sampling span.")
        left,right = [],[]
        intervals = ceil((end-start)/.10)
        for i in range(intervals+1):
            station = start+(end-start)*i/intervals
            wp = network.get_waypoint_xodr(road,lane,station)
            if wp is None or abs(wp.transform.location.z) > .002:
                raise ValueError("The surface patch supports the original flat Mangwon through geometry.")
            pose = wp.transform
            lateral = pose.get_right_vector()
            x,y = pose.location.x,-pose.location.y
            nx,ny = lateral.x,-lateral.y
            radius = wp.lane_width/2.
            left.append((x-radius*nx,y-radius*ny))
            right.append((x+radius*nx,y+radius*ny))
            centers.append(Point(x,y))
            probes.extend(Point(x+offset*nx,y+offset*ny) for offset in (-1.,0.,1.))
        ribbons.append(Polygon(left+right[::-1]))
    if any(not road.is_valid for road in ribbons):
        raise ValueError("The surveyed candidate must retain simple driveable lane ribbons.")
    return union_all(ribbons,grid_size=.001),centers,probes


def stage(source, fixture, output):
    payload = fixture.read_bytes()
    required,centers,probes = route_ribbon(payload)
    area = required.buffer(2.)
    old_layers = read_glb(source)
    base = local_surface(old_layers["Road"],area,flat=True)
    addition = required.difference(base,grid_size=.001)
    overlap = {name:float(local_surface(old_layers[name],area).intersection(addition).area)
               for name in ("Buildings","Sidewalk","Crosswalk","MunicipalMounts","MunicipalPedestrianSignals")}
    if any(size > .0001 for size in overlap.values()) or not 1. < addition.area <= 40.:
        raise ValueError(f"The patch exceeds the scope of an unobstructed road gap: {addition.area:.3f} m², {overlap}.")
    road = Layer()
    road.surface(addition,0.)
    layers = write_glb(output,{"Road":road},"© OpenStreetMap contributors, ODbL 1.0. Seoul A058_L marking-guided geometry experiment.")
    supplement = local_surface(read_glb(output)["Road"],area,flat=True)
    combined = union_all([base,supplement],grid_size=.001)
    original, revised = base.buffer(.002), combined.buffer(.002)
    before_center,before_width = (sum(original.covers(point) for point in items) for items in (centers,probes))
    after_center,after_width = (sum(revised.covers(point) for point in items) for items in (centers,probes))
    if after_center != len(centers) or after_width != len(probes):
        raise ValueError("The independent mesh must cover all accepted local lane samples when placed over the source tile.")
    return {"scope":"Additive flat experimental road surface under the surveyed Mangwon through lane. Existing tile preserved.",
            "source_tile":source.name,"source_tile_sha256":sha256(source.read_bytes()).hexdigest(),
            "fixture_sha256":sha256(payload).hexdigest(),"surface_patch":output.name,
            "patch_sha256":sha256(output.read_bytes()).hexdigest(),"layer":layers,
            "added_area_m2":addition.area,"obstructed_area_m2":overlap,
            "new_surface_overlap_existing_area_m2":supplement.intersection(base).area,
            "road_center_samples":len(centers),"supported_before":before_center,"supported_after":after_center,
            "vehicle_width_samples_at_offsets_m":[-1.,0.,1.],"vehicle_width_samples":len(probes),
            "vehicle_width_supported_before":before_width,"vehicle_width_supported_after":after_width,
            "xy_sample_tolerance_m":.002}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source-tile","fixture","output","report"):
        parser.add_argument(f"--{name}",type=Path,required=True)
    args = parser.parse_args()
    if args.output.exists() or args.report.exists():
        raise FileExistsError("Use new paths for the additive road supplement and report.")
    with TemporaryDirectory(dir=args.output.parent) as working:
        provisional = Path(working)/args.output.name
        report = stage(args.source_tile,args.fixture,provisional)
        reuse_file(provisional,args.output)
    write_json(args.report,report)


if __name__ == "__main__":
    main()
