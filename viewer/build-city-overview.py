"""Derive one low-detail, continuous Seoul mesh from the existing 701 detailed tiles."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import json
from math import ceil, floor
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from shapely import union_all
from shapely.geometry import LineString, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "seoul"))
from _tile_mesh import COLORS, Layer, parts, read_glb, unique_triangles
from road_width import road_width


# Ground stays exactly clipped. Open spaces, routes and buildings are coarsened separately.
STEPS = {
    "Ground": (0., 0.), "Water": (5., 0.), "Vegetation": (20., 0.),
}
ARTERIALS = {"motorway", "trunk", "primary", "secondary", "tertiary",
             "motorway_link", "trunk_link", "primary_link", "secondary_link"}


def simplify(layer, values):
    points, faces = values
    horizontal, vertical = STEPS[layer]
    if horizontal:
        points = points.copy()
        points[:, (0, 2)] = np.rint(points[:, (0, 2)] / horizontal) * horizontal
    if vertical:
        points = points.copy()
        points[:, 1] = np.rint(points[:, 1] / vertical) * vertical
    if not len(faces):
        return None
    used, remap = np.unique(faces, return_inverse=True)
    points, merged = np.unique(points[used], axis=0, return_inverse=True)
    faces = merged[remap].reshape(-1, 3)
    a, b, c = np.moveaxis(points[faces], 1, 0)
    faces = faces[np.any(np.cross(b - a, c - a) != 0, axis=1)]
    if not len(faces):
        return None
    faces = unique_triangles(faces)
    used, reindex = np.unique(faces, return_inverse=True)
    return points[used], reindex.reshape(-1, 3)


def arterial_tiles(path, cells, size):
    valid, result = set(cells), defaultdict(list)
    with ZipFile(path) as archive, archive.open("seoul-motor-ways.ndjson") as rows:
        for raw in rows:
            way = json.loads(raw)
            tags = way["tags"]
            if tags["highway"] not in ARTERIALS or tags.get("tunnel") not in (None, "no"):
                continue
            route = LineString(way["xy_m"]).simplify(5.)
            if route.length <= 1.:
                continue
            width = max(7., road_width(tags))
            ribbon = route.buffer(width / 2, cap_style="square", join_style="mitre", mitre_limit=2.)
            left, bottom, right, top = ribbon.bounds
            for col in range(floor(left / size), ceil(right / size)):
                for row in range(floor(bottom / size), ceil(top / size)):
                    key = col, row
                    if key not in valid:
                        continue
                    area = ribbon.intersection(box(col * size, row * size, (col + 1) * size, (row + 1) * size))
                    if not area.is_empty:
                        result[key].append(area)
    return result


def road_mesh(shapes):
    if not shapes:
        return None
    mesh = Layer()
    mesh.surface(union_all(shapes), .08)
    if not mesh.indices:
        return None
    return np.asarray(mesh.positions).reshape(-1, 3), np.asarray(mesh.indices).reshape(-1, 3)


def building_mesh(values, col, row, size, road_surface):
    if values is None:
        return None
    points, faces = values
    roofs = points[faces]
    level = np.ptp(roofs[:, :, 1], axis=1) < .005
    roofs = roofs[level & (roofs[:, 0, 1] > 2)]
    if not len(roofs):
        return None
    areas = np.cross(roofs[:, 1] - roofs[:, 0], roofs[:, 2] - roofs[:, 0])[:, 1] / 2
    roofs, areas = roofs[areas > .05], areas[areas > .05]
    if not len(roofs):
        return None
    xz = roofs.mean(axis=1)[:, (0, 2)]
    cell_size = size / 12
    east = np.minimum(11, np.maximum(0, np.floor((xz[:, 0] - col * size) / cell_size).astype(int)))
    north = np.minimum(11, np.maximum(0, np.floor((-xz[:, 1] - row * size) / cell_size).astype(int)))
    key = east + north * 12
    size_ = np.bincount(key, weights=areas, minlength=144)
    xs = np.bincount(key, weights=xz[:, 0] * areas, minlength=144)
    zs = np.bincount(key, weights=xz[:, 1] * areas, minlength=144)
    highs = np.zeros(144)
    np.maximum.at(highs, key, roofs[:, 0, 1])
    included = np.flatnonzero((size_ >= 38) | ((size_ >= 20) & (highs > 28)))
    if not len(included):
        return None
    mesh = Layer()
    for slot in included:
        radius = min(cell_size * .35, float(np.sqrt(size_[slot]) * .5))
        x, y = xs[slot] / size_[slot], -zs[slot] / size_[slot]
        x = max(col * size + radius, min((col + 1) * size - radius, x))
        y = max(row * size + radius, min((row + 1) * size - radius, y))
        # This overview summarizes building footprints and preserves the cell's skyline height.
        footprint = box(x - radius, y - radius, x + radius, y + radius)
        if road_surface is not None:
            footprint = footprint.difference(road_surface)
        for piece in parts(footprint):
            if piece.area >= 6.0:
                mesh.building(piece, float(highs[slot]), .04)
    if not mesh.indices:
        return None
    return np.asarray(mesh.positions).reshape(-1, 3), np.asarray(mesh.indices).reshape(-1, 3)


def write_overview(path, positions, colors, uv, indices, coverage):
    arrays = [np.concatenate(part).astype(dtype) for part, dtype in
              zip((positions, colors, uv, indices), ("<f4", "u1", "<f4", "<u4"), strict=True)]
    views, accessors = [], []
    offset = 0
    for values, kind, component in zip(arrays, ("VEC3", "VEC4", "VEC2", "SCALAR"), (5126, 5121, 5126, 5125), strict=True):
        accessor = {"bufferView": len(views), "componentType": component,
                    "count": len(values) if kind != "SCALAR" else values.size, "type": kind}
        if kind == "VEC3":
            accessor.update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        if component == 5121:
            accessor["normalized"] = True
        accessors.append(accessor)
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": values.nbytes})
        offset += values.nbytes
    data = {"asset": {"version": "2.0", "copyright": "© OpenStreetMap contributors"},
            "scene": 0, "scenes": [{"nodes": [0], "extras": coverage}],
            "nodes": [{"name": "Seoul", "mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "COLOR_0": 1, "TEXCOORD_0": 2},
                                       "indices": 3, "material": 0}]}],
            "materials": [{"pbrMetallicRoughness": {"metallicFactor": 0, "roughnessFactor": .9}}],
            "buffers": [{"byteLength": offset}], "bufferViews": views, "accessors": accessors}
    header = json.dumps(data, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    with path.open("wb") as stream:
        stream.write(struct.pack("<4sIIII", b"glTF", 2, 28 + len(header) + offset, len(header), 0x4E4F534A))
        stream.write(header)
        stream.write(struct.pack("<II", offset, 0x004E4942))
        for values in arrays:
            stream.write(memoryview(values).cast("B"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--base-overrides", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.scene / "manifest.json").read_text())
    cells = [tuple(map(int, Path(tile["path"]).stem.split("_")[1:])) for tile in manifest["tiles"]]
    min_col, min_row = map(min, zip(*cells))
    max_col, max_row = map(max, zip(*cells))
    width, height = max_col - min_col + 1, max_row - min_row + 1
    size = manifest["tile_size_m"]
    road_shapes = arterial_tiles(args.scene / "seoul-motor-ways.zip", cells, size)
    positions, colors, uvs, indices = [], [], [], []
    source, display = Counter(), Counter()
    vertices = 0
    coverage = {"minCol": min_col, "minRow": min_row, "maskWidth": width, "maskHeight": height, "tileCount": len(cells)}
    with ExitStack() as stack:
        archives = {name: stack.enter_context(ZipFile(args.scene / name))
                    for name in {tile["bundle"] for tile in manifest["tiles"]}}
        temp = Path(stack.enter_context(TemporaryDirectory(dir=args.output.parent))) / "tile.glb"
        override = stack.enter_context(ZipFile(args.base_overrides)) if args.base_overrides else None
        overridden = {Path(member).name: member for member in override.namelist()} if override else {}
        for tile, (col, row) in zip(manifest["tiles"], cells, strict=True):
            replacement = overridden.get(Path(tile["path"]).name)
            input_archive = override if replacement else archives[tile["bundle"]]
            temp.write_bytes(input_archive.read(replacement or tile["path"]))
            layers = read_glb(temp)
            if not {"Ground", "Water"}.intersection(layers):
                raise ValueError(f"Missing ground surface in {tile['path']}")
            for layer, arrays in layers.items():
                source[layer] += len(arrays[1])
            simplified = {layer: simplify(layer, layers[layer]) for layer in STEPS if layer in layers}
            arterial = road_shapes.get((col, row))
            simplified["Road"] = road_mesh(arterial)
            clearance = union_all(arterial).buffer(.30) if arterial else None
            simplified["Buildings"] = building_mesh(layers.get("Buildings"), col, row, size, clearance)
            for layer, mesh in simplified.items():
                if mesh is None:
                    continue
                points, faces = mesh
                # Identical UV on every vertex of a source tile ensures clean swaps to its detailed mesh.
                uvs.append(np.tile(((col - min_col + .5) / width, (row - min_row + .5) / height), (len(points), 1)))
                color = [round(c * 255) for c in COLORS[layer]] + [255]
                colors.append(np.tile(np.asarray(color, dtype="u1"), (len(points), 1)))
                positions.append(points)
                indices.append((faces + vertices).astype("<u4"))
                vertices += len(points)
                display[layer] += len(faces)
    write_overview(args.output, positions, colors, uvs, indices, coverage)
    result = {"tiles": len(cells), "districts": manifest["district_count"], "vertices": vertices,
              "detailed_triangles": sum(source.values()), "overview_triangles": sum(display.values()),
              "overview_by_layer": display, "arterial_tiles": len(road_shapes), "bytes": args.output.stat().st_size, "mask": coverage}
    args.report.write_text(json.dumps(result, indent=2) + "\n")
    print(result, flush=True)


if __name__ == "__main__":
    main()
