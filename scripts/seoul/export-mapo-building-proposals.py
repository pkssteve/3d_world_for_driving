"""Export screened building outlines as an optional review layer for Mapo-gu."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from pyproj import Transformer
from shapely import STRtree
from shapely.geometry import box, shape
from shapely.ops import transform

from _district_geo import PROJECTION
from _output import write_json
from _tile_mesh import COLORS, Layer, parts, read_glb, write_glb


SOURCE = "doi:10.5281/zenodo.8174931"
ATTRIBUTION = ("Overture Maps Foundation · ODbL 1.0; East Asian Buildings, Qian Shi et al. · CC BY 4.0 "
               "https://doi.org/10.5281/zenodo.8174931")
DISPLAY_HEIGHT_M = 6.
LAYER = "BuildingProposals"


def export(district, footprints, output):
    manifest_bytes = (district / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest["projection"] != PROJECTION:
        raise ValueError("The district does not use the Mapo-gu geometry projection.")
    rows = json.loads(footprints.read_text())["features"]
    identifiers = [str(row["id"]) for row in rows]
    if not identifiers or len(set(identifiers)) != len(identifiers):
        raise ValueError("Use screened outlines with unique feature IDs.")
    for row in rows:
        metadata = row["properties"]["source_metadata"]
        if not any(item.get("dataset") == SOURCE and item.get("license") == "CC-BY-4.0" for item in metadata):
            raise ValueError("Each screened outline must include its East Asian Buildings source attribution.")

    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    geometry = [transform(projection.transform, shape(row["geometry"])) for row in rows]
    if any(not polygon.is_valid or polygon.area <= 0 for polygon in geometry):
        raise ValueError("Each outline must have a valid positive area.")
    index = STRtree(geometry)
    (output / "tiles").mkdir(parents=True)
    counts = Counter()
    tiles = []
    total_area = 0.
    COLORS[LAYER] = (.87, .49, .16)
    for tile in manifest["tiles"]:
        layer = Layer()
        tile_ids = []
        envelope = box(*tile["bounds_m"])
        for index_value in index.query(envelope, predicate="intersects"):
            clipped = geometry[index_value].intersection(envelope)
            if clipped.area < .001:
                continue
            identity = identifiers[index_value]
            counts[identity] += 1
            tile_ids.append(identity)
            total_area += clipped.area
            for polygon in parts(clipped):
                layer.building(polygon, DISPLAY_HEIGHT_M, 0.)
        if not tile_ids:
            continue
        destination = output / tile["path"]
        metadata = write_glb(destination, {LAYER: layer}, ATTRIBUTION)
        vertices, faces = read_glb(destination)[LAYER]
        if (len(faces) != metadata[LAYER]["triangles"] or abs(float(vertices[:, 1].min())) > .001
                or abs(float(vertices[:, 1].max()) - DISPLAY_HEIGHT_M) > .001):
            raise ValueError(f"Review mesh failed a geometry round-trip in {destination.name}.")
        tiles.append({"path": tile["path"], "footprints": tile_ids, "triangles": len(faces),
                      "sha256": sha256(destination.read_bytes()).hexdigest()})

    source_area = sum(polygon.area for polygon in geometry)
    if len(counts) != len(identifiers) or abs(source_area - total_area) > .001:
        raise ValueError("Tile clipping lost screened outline area.")
    result = {"baseline_manifest_sha256": sha256(manifest_bytes).hexdigest(), "tiles": tiles,
              "footprints": len(counts), "tiles_with_proposals": len(tiles), "horizontal_area_m2": total_area,
              "display_height_m": DISPLAY_HEIGHT_M, "projection": PROJECTION, "attribution": ATTRIBUTION}
    write_json(output / "manifest.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", type=Path, required=True)
    parser.add_argument("--footprints", type=Path, required=True, help="Screened building-footprints.geojson from the review kit.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new folder for the review layer.")
    result = export(args.district, args.footprints, args.output)
    print(f"Exported {result['footprints']} proposals in {result['tiles_with_proposals']} tiles.")


if __name__ == "__main__":
    main()
