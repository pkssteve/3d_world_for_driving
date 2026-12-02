"""Add finer flat road surfaces to selected Mapo tiles without rebuilding the scene."""

import argparse
from array import array
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

import carla
import numpy as np
from shapely import STRtree, box, polygons, union_all

from _district_geo import local_boundary, OSM_ATTRIBUTION
from _opendrive_io import opendrive_elements
from _output import write_json
from _tile_mesh import Layer, read_glb, write_glb


class RoadFootprints:
    def __init__(self):
        self.counts = Counter()
        self.by_height = defaultdict(list)

    def surface(self, layer, polygon, height):
        if layer == "Road":
            self.by_height[height].append(polygon)
        return True


def refine_roads(source, selected):
    make_roads = runpy.run_path(str(Path(__file__).with_name("build-mapo.py")))["make_roads"]
    scene = RoadFootprints()
    pending = selected.copy()
    header = ""
    for element in opendrive_elements(source):
        if element.tag == "header":
            header = ET.tostring(element, encoding="unicode")
        if element.tag != "road" or int(element.get("id")) not in pending:
            continue
        road_id = int(element.get("id"))
        profiles = element.findall("elevationProfile/elevation")
        if (any(float(p.get(key, "0")) for p in profiles for key in "bcd")
                or len({float(p.get("a", "0")) for p in profiles}) > 1):
            raise ValueError(f"Road {road_id} needs a graded surface rebuild.")
        # Lane coordinates remain valid in a detached road. Connections and signals are untouched on disk.
        for link in element.findall("link") + element.findall("signals"):
            element.remove(link)
        for lane in element.findall("lanes/laneSection/*/lane"):
            if (link := lane.find("link")) is not None:
                lane.remove(link)
        element.set("junction", "-1")
        isolated = f'<OpenDRIVE>{header}{ET.tostring(element, encoding="unicode")}</OpenDRIVE>'
        network = carla.Map(f"Mapo-road-{road_id}", isolated)
        make_roads(scene, [element], network, 1., 1.)
        pending.remove(road_id)
        if not pending:
            break
    if pending:
        raise ValueError(f"No OpenDRIVE roads matched {sorted(pending)}.")
    return {height: union_all(surfaces) for height, surfaces in scene.by_height.items()}


def update_tile(source, target, tile, region, footprints):
    existing = read_glb(source)
    layers = {}
    for name, (vertices, indices) in existing.items():
        layer = Layer()
        layer.positions = array("f", vertices.ravel())
        layer.indices = array("I", indices.ravel())
        layers[name] = layer
    vertices, indices = existing["Road"]
    faces = vertices[indices]
    bounds = region.intersection(box(*tile["bounds_m"]))
    road = layers["Road"]
    original_count = len(road.indices) // 3
    added_area = 0.
    for height, footprint in footprints.items():
        wanted = bounds.intersection(footprint)
        if wanted.is_empty:
            continue
        at_height = faces[np.all(np.abs(faces[:, :, 1] - height) < .002, axis=1)]
        at_height = polygons(at_height[:, :, [0, 2]] * [1, -1])
        overlapping = STRtree(at_height).query(wanted, predicate="intersects")
        covered = union_all(at_height[overlapping], grid_size=.001)
        addition = wanted.difference(covered, grid_size=.001)
        road.surface(addition, height)
        added_area += addition.area
    if len(road.indices) // 3 <= original_count:
        raise ValueError(f"Road surface refinement added no faces in {source.name}.")
    metadata = {**tile, "layers": write_glb(target, layers, OSM_ATTRIBUTION), "bytes": target.stat().st_size}
    return {"tile": metadata, "added_horizontal_road_area_m2": added_area}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--boundary", type=Path, required=True)
    parser.add_argument("--tile", action="append", required=True, help="Tile index such as 6_-7.")
    parser.add_argument("--road", type=int, action="append", required=True, help="OpenDRIVE road ID.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest_bytes = (args.district / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    tiles = {Path(tile["path"]).stem.removeprefix("tile_"): tile for tile in manifest["tiles"]}
    if any(name not in tiles for name in args.tile):
        parser.error("Each --tile must match a tile in the district manifest.")
    if args.output.exists():
        raise FileExistsError(args.output)
    region = local_boundary(args.boundary)
    footprints = refine_roads(args.district / manifest["opendrive"], set(args.road))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as working:
        replacement = Path(working) / "replacement"
        (replacement / "tiles").mkdir(parents=True)
        results = []
        for name in sorted(set(args.tile)):
            tile = tiles[name]
            results.append(update_tile(args.district / tile["path"], replacement / tile["path"], tile, region, footprints))
        write_json(replacement / "tile-refinement.json", {"map": manifest["map"], "roads": sorted(set(args.road)),
                    "base_manifest_sha256": sha256(manifest_bytes).hexdigest(), "road_sampling_m": 1., "replacements": results})
        replacement.rename(args.output)


if __name__ == "__main__":
    main()
