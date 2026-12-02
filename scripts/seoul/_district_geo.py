"""Shared metric frame and administrative extent for the district workflow."""

import json

from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform


# Match the Sangam pilot's local OpenDRIVE origin. Mesh Y points north.
ORIGIN_LON = 126.88925
ORIGIN_LAT = 37.57930
MAPO_RELATION = 2419949
OSM_ATTRIBUTION = "© OpenStreetMap contributors"
OSM_LICENSE = "ODbL-1.0"
PROJECTION = (f"+proj=tmerc +lat_0={ORIGIN_LAT:.8f} +lon_0={ORIGIN_LON:.8f} "
              "+ellps=WGS84 +units=m +no_defs")


def boundary(path):
    source = json.loads(path.read_text(encoding="utf-8"))
    geometry = shape(source["geometry"])
    if (source["properties"].get("osm_relation") != MAPO_RELATION
            or geometry.geom_type not in ("Polygon", "MultiPolygon")
            or not geometry.is_valid or geometry.is_empty):
        raise ValueError("Expected the valid Mapo-gu administrative boundary.")
    west, south, east, north = geometry.bounds
    if not (126.8 < west < east < 127.0 and 37.5 < south < north < 37.62):
        raise ValueError("Unexpected Mapo-gu coordinates.")
    return geometry


def local_boundary(path, window=None):
    projection = Transformer.from_crs(4326, PROJECTION, always_xy=True)
    district = transform(projection.transform, boundary(path))
    if window is None:
        return district
    clip = shape(json.loads(window.read_text(encoding="utf-8"))["geometry"])
    if clip.geom_type not in ("Polygon", "MultiPolygon") or clip.is_empty or not clip.is_valid:
        raise ValueError("Expected a valid geographic polygon for the test window.")
    clip = transform(projection.transform, clip)
    if not district.buffer(.01).covers(clip):
        raise ValueError("The test window must lie inside the Mapo-gu district boundary.")
    return district.intersection(clip)
