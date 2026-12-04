"""Remove the old Lotte World Tower blocks from one viewer tile."""
import argparse
from array import array
import json
from math import floor
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "seoul"))
from _tile_mesh import Layer, read_glb, write_glb


# The building outline from this world is centered on this OSM building location.
LON, LAT = 127.102676, 37.512552
HEIGHT = 555
DISTRICT = "송파구"


def replace_shell(points, triangles, x, z):
    corners = points[triangles]
    offset = corners[:, :, (0, 2)] - (x, z)
    # Remove only high parts of the original tower within its footprint. The adjoining
    # podium, mall roofs and neighboring buildings retain their original triangles.
    in_tower = (np.abs(offset) <= [55, 54]).all(axis=(1, 2))
    old_shell = in_tower & (corners[:, :, 1].max(axis=1) >= 120)
    if not old_shell.any() or not np.isclose(corners[old_shell, :, 1].max(), 272):
        raise ValueError("The surveyed tile no longer matches the original tower mesh.")
    return triangles[~old_shell], int(old_shell.sum())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("metadata", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.scene / "manifest.json").read_text())
    x, y = Transformer.from_crs(4326, manifest["projection"], always_xy=True).transform(LON, LAT)
    tile_size = manifest["tile_size_m"]
    col, row = floor(x / tile_size), floor(y / tile_size)
    key = f"{col}_{row}"
    path = f"tile_{key}.glb"
    tile, = [entry for entry in manifest["tiles"] if Path(entry["path"]).name == path]
    with TemporaryDirectory(dir=args.output.parent) as scratch, ZipFile(args.scene / tile["bundle"]) as source:
        source_path = Path(scratch) / "source.glb"
        source_path.write_bytes(source.read(tile["path"]))
        converted = {}
        old_faces = 0
        for name, (vertices, faces) in read_glb(source_path).items():
            if name == "Buildings":
                faces, old_faces = replace_shell(vertices, faces, x, -y)
            layer = Layer()
            layer.positions = array("f", vertices.reshape(-1))
            layer.indices = array("I", faces.reshape(-1))
            converted[name] = layer
        out = Path(scratch) / path
        write_glb(out, converted, "© OpenStreetMap contributors")
        with ZipFile(args.output, "w", ZIP_DEFLATED, compresslevel=6) as result:
            result.write(out, path)
    args.metadata.write_text(json.dumps({
        "id": "lotte-world-tower", "district": DISTRICT, "position": [round(x, 3), 0, round(-y, 3)],
        "height": HEIGHT, "tile": key, "removedTriangles": old_faces, "previousHeight": 272,
        "source": "https://www.kpf.com/project/lotte-world-tower",
    }, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
