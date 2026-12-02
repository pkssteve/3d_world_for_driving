"""Indexed triangle layers for district tiles and glTF 2.0 export."""

from array import array
from collections import defaultdict
import json
from pathlib import Path
import struct
import sys

import numpy as np
from shapely import constrained_delaunay_triangles
from shapely.geometry import Polygon


COLORS = {
    "Ground": (.67, .67, .56), "Water": (.20, .49, .67), "Vegetation": (.24, .46, .27),
    "Road": (.23, .25, .27), "RoadLine": (.89, .88, .80), "Sidewalk": (.61, .58, .50),
    "CenterLineYellow": (.95, .70, .12),
    "Crosswalk": (.90, .85, .74), "Rail": (.44, .37, .29), "Buildings": (.62, .69, .73),
    "Trees": (.27, .46, .25), "Poles": (.28, .30, .33), "TrafficLight": (.13, .15, .16),
    "MunicipalMounts": (.29, .34, .36), "MunicipalPedestrianSignals": (.12, .22, .28),
}


def parts(shape):
    """Yield polygon pieces after clipping, discarding lines and empty pieces."""
    if shape.is_empty:
        return
    if shape.geom_type == "Polygon":
        yield shape
    elif shape.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in shape.geoms:
            yield from parts(part)


def ccw_triangle(points):
    a, b, c = points
    if (b[0] - a[0]) * (c[1] - a[1]) < (b[1] - a[1]) * (c[0] - a[0]):
        return a, c, b
    return a, b, c


class Layer:
    """Reuse millimeter-aligned positions within a layer."""

    def __init__(self):
        self.indices = array("I")
        self.positions = array("f")
        self._points = {}

    def face(self, points, *, upward=None):
        keys = [struct.unpack("<fff", struct.pack("<fff", round(float(x), 3),
                 round(float(z), 3), -round(float(y), 3))) for x,y,z in points]
        a, b, c = keys
        dx, dy, dz = (b[i]-a[i] for i in range(3))
        ex, ey, ez = (c[i]-a[i] for i in range(3))
        normal_y = dz*ex-dx*ez
        if max(abs(dy*ez-dz*ey), abs(normal_y), abs(dx*ey-dy*ex)) < 1e-10:
            return
        if upward is not None:
            if abs(normal_y) < 1e-10:
                return
            if (normal_y > 0) != upward:
                keys[1], keys[2] = keys[2], keys[1]
        indices = []
        for key in keys:
            index = self._points.get(key)
            if index is None:
                index = len(self.positions) // 3
                self._points[key] = index
                self.positions.extend(key)
            indices.append(index)
        self.indices.extend(indices)

    def surface(self, shape, z, *, reverse=False):
        for polygon in parts(shape):
            if polygon.area < .000005:
                continue
            for triangle in constrained_delaunay_triangles(polygon).geoms:
                snapped = [tuple(round(v, 3) for v in point) for point in list(triangle.exterior.coords)[:3]]
                a, b, c = ccw_triangle(snapped)
                points = (a, c, b) if reverse else (a, b, c)
                self.face([(x, y, z(x, y) if callable(z) else z) for x, y in points], upward=not reverse)

    def building(self, polygon, top, bottom):
        self.surface(polygon, top)
        self.surface(polygon, bottom, reverse=True)
        # CCW exterior and CW holes put the interior on the left of each ring.
        from shapely.geometry.polygon import orient
        polygon = orient(polygon)
        for ring in (polygon.exterior, *polygon.interiors):
            for (x0, y0), (x1, y1) in zip(ring.coords, list(ring.coords)[1:]):
                a, b = (x0, y0, bottom), (x1, y1, bottom)
                c, d = (x1, y1, top), (x0, y0, top)
                self.face((a, b, c))
                self.face((a, c, d))


def plane(points):
    """Return linear height over a triangle's horizontal coordinates."""
    a, b, c = ccw_triangle(points)
    dx, dy = b[0] - a[0], b[1] - a[1]
    ex, ey = c[0] - a[0], c[1] - a[1]
    determinant = dx * ey - dy * ex
    if determinant <= 1e-11:
        return None
    dz1, dz2 = b[2] - a[2], c[2] - a[2]
    slope_x = (dz1 * ey - dz2 * dy) / determinant
    slope_y = (dx * dz2 - ex * dz1) / determinant

    def height(x, y):
        return a[2] + slope_x * (x - a[0]) + slope_y * (y - a[1])

    return Polygon([point[:2] for point in (a, b, c)]), height


def empty_layers():
    return defaultdict(Layer)


def unique_triangles(indices):
    """Keep the first winding of each face while dropping repeated vertex triples."""
    _, first = np.unique(np.sort(indices, axis=1), axis=0, return_index=True)
    return indices[np.sort(first)]


def write_glb(path: Path, layers, attribution):
    data = bytearray()
    views, accessors, meshes, materials, nodes = [], [], [], [], []

    def accessor(values, kind, bounds=None):
        size = 4
        result = {
            "bufferView": len(views), "type": kind,
            "componentType": 5126 if values.typecode == "f" else 5125,
            "count": len(values) // (3 if kind == "VEC3" else 1),
        }
        if bounds:
            result.update(min=bounds[0], max=bounds[1])
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(values) * size})
        if sys.byteorder != "little":
            values.byteswap()
        data.extend(values.tobytes())
        accessors.append(result)
        return len(accessors) - 1

    totals = {}
    for layer, mesh in sorted(layers.items()):
        if not mesh.indices:
            continue
        materials.append({"name": layer, "pbrMetallicRoughness": {
            "baseColorFactor": (*COLORS[layer], 1.0), "metallicFactor": 0., "roughnessFactor": .9}})
        bounds = ([min(mesh.positions[axis::3]) for axis in range(3)],
                  [max(mesh.positions[axis::3]) for axis in range(3)])
        positions = accessor(mesh.positions, "VEC3", bounds)
        faces = unique_triangles(np.asarray(mesh.indices).reshape(-1, 3))
        indices = accessor(array("I", faces.reshape(-1)), "SCALAR")
        meshes.append({"name": layer, "primitives": [{"attributes": {"POSITION": positions},
                       "indices": indices, "material": len(materials) - 1}]})
        nodes.append({"name": layer, "mesh": len(meshes) - 1, "extras": {"semantic_class": layer}})
        totals[layer] = {"triangles": len(faces), "vertices": len(mesh.positions) // 3}

    doc = {"asset": {"version": "2.0", "generator": "Mapo-gu driving environment", "copyright": attribution},
           "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes,
           "meshes": meshes, "materials": materials, "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(data)}]}
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
    payload += b" " * (-len(payload) % 4)
    with path.open("xb") as stream:
        stream.write(struct.pack("<4sIIII", b"glTF", 2, 28 + len(payload) + len(data), len(payload), 0x4E4F534A))
        stream.write(payload)
        stream.write(struct.pack("<II", len(data), 0x004E4942))
        stream.write(data)
    return totals


def read_glb(path):
    """Read the layer arrays of a GLB tile from this exporter."""
    with path.open("rb") as stream:
        magic, version, total = struct.unpack("<4sII", stream.read(12))
        if magic != b"glTF" or version != 2 or total != path.stat().st_size:
            raise ValueError(f"Invalid GLB header in {path}.")
        length, kind = struct.unpack("<II", stream.read(8))
        if kind != 0x4E4F534A:
            raise ValueError(f"Missing GLB JSON in {path}.")
        doc = json.loads(stream.read(length))
        length, kind = struct.unpack("<II", stream.read(8))
        if kind != 0x004E4942:
            raise ValueError(f"Missing GLB buffer in {path}.")
        raw = stream.read(length)
        if length != len(raw) or stream.read(1):
            raise ValueError(f"Unexpected GLB buffer length in {path}.")

    def values(index, components, dtype, component_type):
        accessor = doc["accessors"][index]
        view = doc["bufferViews"][accessor["bufferView"]]
        if accessor["componentType"] != component_type:
            raise ValueError(f"Unexpected GLB attribute type in {path}.")
        array = np.frombuffer(raw, dtype=dtype, count=accessor["count"] * components, offset=view["byteOffset"])
        return array.reshape(-1, components) if components > 1 else array

    result = {}
    for node in doc["nodes"]:
        tag = node["extras"]["semantic_class"]
        primitive, = doc["meshes"][node["mesh"]]["primitives"]
        vertices = values(primitive["attributes"]["POSITION"], 3, "<f4", 5126)
        indices = values(primitive["indices"], 1, "<u4", 5125)
        if not indices.size or indices.size % 3 or indices.max() >= len(vertices) or not np.isfinite(vertices).all():
            raise ValueError(f"Invalid triangle indices or vertex positions in {path} ({tag}).")
        result[tag] = (vertices, indices.reshape(-1, 3))
    return result
