"""Build a local OpenDRIVE network and low-poly scene from OSM and Seoul facility files."""

import argparse
import csv
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import carla
import numpy as np
from openpyxl import load_workbook
from pyproj import Transformer
from shapely import constrained_delaunay_triangles
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union

from _output import write_json


DRIVING = ('motorway', 'motorway_link', 'trunk', 'trunk_link', 'primary', 'primary_link',
           'secondary', 'secondary_link', 'tertiary', 'tertiary_link', 'unclassified',
           'residential', 'living_street', 'service')
PATHS = {'footway': 1.2, 'pedestrian': 2.0, 'path': .9, 'cycleway': 1.2, 'steps': .8}
MATERIALS = {'Ground': [.23,.31,.25], 'Road': [.17,.185,.20], 'Sidewalk': [.46,.47,.43],
             'RoadLine': [.86,.87,.78], 'Buildings': [.58,.65,.69], 'Poles': [.25,.29,.31],
             'TrafficLight': [.075,.097,.11], 'SignalLens': [.16,.59,.25]}


class Mesh:
    def __init__(self):
        self.vertices = []
        self.faces = []

    def face(self, points):
        start = len(self.vertices)
        self.vertices.extend(points)
        self.faces.append(list(range(start, len(self.vertices))))

    def surface(self, polygon, z):
        for triangle in constrained_delaunay_triangles(polygon).geoms:
            self.face([(x, y, z) for x, y in list(triangle.exterior.coords)[:-1]])

    def building(self, polygon, height, base):
        self.surface(polygon, height)
        self.surface(polygon, base)
        for ring in (polygon.exterior, *polygon.interiors):
            for (x0,y0), (x1,y1) in zip(ring.coords, list(ring.coords)[1:]):
                self.face([(x0,y0,base),(x1,y1,base),(x1,y1,height),(x0,y0,height)])

    def solid(self, x, y, width, depth, low, high):
        polygon = box(x-width/2,y-depth/2,x+width/2,y+depth/2)
        self.building(polygon, high, low)


def tags(element):
    return {tag.get('k'): tag.get('v') for tag in element.findall('tag')}


def measure_number(value):
    match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:m)?\s*', value)
    return float(match[1]) if match else None


def heights(attrs):
    height = measure_number(attrs.get('height', ''))
    floors = measure_number(attrs.get('building:levels', ''))
    if height and 1 <= height <= 350:
        source = 'osm_height'
    elif floors and floors <= 100:
        height, source = max(2., floors * 3.2), 'osm_levels'
    else:
        height, source = (3.4 if attrs.get('building') in ('garage', 'shed') else 9.), 'default'
    base = measure_number(attrs.get('min_height','')) or 0.
    return height, source, base if base < height - 1. else 0.


def polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == 'Polygon':
        yield geometry
    elif geometry.geom_type in ('MultiPolygon', 'GeometryCollection'):
        for part in geometry.geoms:
            yield from polygons(part)


def collect_buildings(root, ways, extent, mesh):
    count = {'osm_height': 0, 'osm_levels': 0, 'default': 0}
    used = set()

    def add(outline, attrs):
        polygons_in_extent = [part for part in polygons(outline.buffer(0)) if part.area >= 2 and extent.intersects(part)]
        if not polygons_in_extent:
            return
        geometry = [clipped for part in polygons_in_extent for clipped in polygons(part.intersection(extent))
                    if clipped.area >= 2]
        if geometry:
            height, source, base = heights(attrs)
            for part in geometry:
                mesh.building(part, height, base)
            count[source] += 1

    for element in root.findall('relation'):
        attrs = tags(element)
        if attrs.get('type') != 'multipolygon' or attrs.get('building', 'no') == 'no':
            continue
        outer_members = [item.get('ref') for item in element.findall('member')
                         if item.get('type') == 'way' and item.get('role') == 'outer']
        inner_members = [item.get('ref') for item in element.findall('member')
                         if item.get('type') == 'way' and item.get('role') == 'inner']
        outer = unary_union(list(polygonize([LineString(ways[key][0]) for key in outer_members
                                             if key in ways and len(ways[key][0]) >= 2])))
        inner = unary_union(list(polygonize([LineString(ways[key][0]) for key in inner_members
                                             if key in ways and len(ways[key][0]) >= 2])))
        if not outer.is_empty:
            add(outer.difference(inner), attrs)
            used.update(outer_members)
    for key, (coords, attrs) in ways.items():
        if key not in used and attrs.get('building', 'no') != 'no' and len(coords) >= 4 and coords[0] == coords[-1]:
            add(Polygon(coords), attrs)
    return count


def road_surfaces(network, data, extent, pavement, painted):
    lanes = 0
    flat_roads, flat_markings = [], []
    for road in data.findall('road'):
        points = road.findall('lanes/laneSection')
        if not points:
            continue
        ends = [float(section.get('s')) for section in points[1:]] + [float(road.get('length'))]
        for section, end in zip(points, ends, strict=True):
            start = float(section.get('s'))
            if end - start < .01:
                continue
            samples = np.linspace(start+.001, end-.001, max(2, math.ceil((end-start)/2)+1))
            for lane in section.findall('./left/lane') + section.findall('./right/lane'):
                if lane.get('type') != 'driving':
                    continue
                left, right, line = [], [], []
                for s in samples:
                    waypoint = network.get_waypoint_xodr(int(road.get('id')), int(lane.get('id')), float(s))
                    if waypoint is None:
                        continue
                    loc = waypoint.transform.location
                    normal = waypoint.transform.get_right_vector()
                    half = waypoint.lane_width / 2
                    left.append((loc.x-half*normal.x, -loc.y+half*normal.y, loc.z))
                    right.append((loc.x+half*normal.x, -loc.y-half*normal.y, loc.z))
                    line.append((loc.x+(half-.10)*normal.x, -loc.y-(half-.10)*normal.y, loc.z+.018))
                if len(left) < 2:
                    continue
                lanes += 1
                for index in range(1, len(left)):
                    patch = [left[index-1], right[index-1], right[index], left[index]]
                    outline = Polygon([point[:2] for point in patch]).buffer(0)
                    if outline.is_empty or not extent.intersects(outline):
                        continue
                    flat = max(abs(point[2]) for point in patch) < .002
                    if flat:
                        flat_roads.append(outline)
                    else:
                        pavement.face(patch)
                    if road.get('junction') == '-1':
                        a,b = line[index-1],line[index]
                        strip = LineString([a[:2], b[:2]]).buffer(.045, cap_style='flat')
                        if flat:
                            flat_markings.append(strip)
                        else:
                            for segment in polygons(strip):
                                painted.surface(segment, (a[2]+b[2])/2+.01)
    # Resolve millimeter gaps at the inset samples on adjoining lane sections.
    flat_surface = unary_union(flat_roads).buffer(.004, join_style='mitre').intersection(extent)
    for part in polygons(flat_surface):
        pavement.surface(part, 0.)
    for part in polygons(unary_union(flat_markings).intersection(extent)):
        painted.surface(part, .028)
    return lanes


def facilities(signal_file, crossing_file, local_crs, crossing_crs, extent, meshes):
    signal_transform = Transformer.from_crs(5186, local_crs, always_xy=True)
    crossing_transform = Transformer.from_crs(crossing_crs, local_crs, always_xy=True)
    to_wgs84 = Transformer.from_crs(local_crs, 4326, always_xy=True)
    features = {'seoul_signal_mounts': [], 'seoul_crosswalk_centers': [], 'seoul_pedestrian_lights': []}

    def add(group, raw_xy, transform, properties):
        try:
            x, y = transform.transform(*map(float, raw_xy))
        except (TypeError, ValueError):
            return
        if not (math.isfinite(x) and math.isfinite(y) and extent.covers(Point(x,y))):
            return
        lng,lat = to_wgs84.transform(x,y)
        features[group].append({'type':'Feature','geometry':{'type':'Point','coordinates':[lng,lat]},
                                'properties':properties})
        return x,y

    with signal_file.open(encoding='cp949', newline='') as file:
        for row in csv.DictReader(file):
            if not row.get('X좌표') or not row.get('Y좌표'):
                continue
            position = add('seoul_signal_mounts', (row['X좌표'], row['Y좌표']), signal_transform,
                           {'id':row['부착대관리번호'], 'direction_code':row['부착대방향'], 'type_code':row['신호등종류']})
            if position is not None:
                x,y = position
                meshes['Poles'].solid(x,y,.18,.18,0.,4.)
                meshes['TrafficLight'].solid(x,y,.64,.30,3.78,4.22)
                meshes['SignalLens'].solid(x,y-.16,.14,.03,3.9,4.08)
    workbook = load_workbook(crossing_file, read_only=True, data_only=True)
    try:
        for sheet, group in [('횡단보도','seoul_crosswalk_centers'), ('보행등','seoul_pedestrian_lights')]:
            for row in workbook[sheet].iter_rows(min_row=5, values_only=True):
                if isinstance(row[1], int):
                    add(group, row[-3:-1], crossing_transform, {'id':str(row[3]), 'district':row[2]})
    finally:
        workbook.close()
    return features


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('osm', 'signals', 'crossings', 'output'):
        parser.add_argument(f'--{key}', type=Path, required=True)
    parser.add_argument('--crossing-crs', required=True, help='CRS for XY from the Seoul crosswalk workbook.')
    args = parser.parse_args()
    root = ET.parse(args.osm).getroot()
    bounds = root.find('bounds')
    if bounds is None:
        raise ValueError('The OSM slice must specify its geographic bounds.')
    west,south,east,north = (float(bounds.get(key)) for key in ('minlon','minlat','maxlon','maxlat'))
    if not (-180 <= west < east <= 180 and -90 < south < north < 90):
        raise ValueError('The OSM geographic bounds are invalid.')
    lon,lat = (west+east)/2, (south+north)/2
    local_crs = f'+proj=tmerc +lat_0={lat:.8f} +lon_0={lon:.8f} +ellps=WGS84 +units=m +no_defs'
    project = Transformer.from_crs(4326, local_crs, always_xy=True)
    extent = box(*project.transform(west,south),*project.transform(east,north))
    points = {node.get('id'):project.transform(float(node.get('lon')),float(node.get('lat'))) for node in root.findall('node')}
    ways = {way.get('id'):([points[node.get('ref')] for node in way.findall('nd') if node.get('ref') in points],tags(way))
            for way in root.findall('way')}
    for element in root:
        for key in ('user','uid','changeset'):
            element.attrib.pop(key, None)
    settings = carla.Osm2OdrSettings()
    settings.set_osm_way_types(list(DRIVING))
    settings.proj_string = local_crs
    settings.center_map = settings.use_offsets = settings.all_junctions_with_traffic_lights = False
    settings.generate_traffic_lights = True
    settings.elevation_layer_height = 4.5
    xodr = carla.Osm2Odr.convert(ET.tostring(root, encoding='unicode'), settings)
    road_data = ET.fromstring(xodr)
    network = carla.Map('SangamDMC',xodr)
    origin = network.transform_to_geolocation(carla.Location())
    if not (abs(origin.longitude-lon) < 1e-6 and abs(origin.latitude-lat) < 1e-6):
        raise ValueError(f'Unexpected OpenDRIVE map origin {origin}.')
    meshes = {name:Mesh() for name in MATERIALS}
    meshes['Ground'].surface(extent.buffer(22), -.08)
    buildings = collect_buildings(root, ways, extent, meshes['Buildings'])
    lanes = road_surfaces(network, road_data, extent.buffer(20.), meshes['Road'], meshes['RoadLine'])
    for coords, attrs in ways.values():
        width = PATHS.get(attrs.get('highway'))
        if width and len(coords) > 1 and attrs.get('tunnel') != 'yes':
            path = LineString(coords).buffer(width, cap_style='flat').intersection(extent)
            for part in polygons(path):
                meshes['Sidewalk'].surface(part, .025)
    layers = facilities(args.signals, args.crossings, local_crs, args.crossing_crs, extent, meshes)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/'SangamDMC.xodr').write_text(xodr)
    ET.ElementTree(root).write(args.output/'source.osm', encoding='utf-8', xml_declaration=True)
    for name, features in layers.items():
        write_json(args.output/f'{name}.geojson', {'type':'FeatureCollection', 'features':features})
    write_json(args.output/'mesh.json', {name:{'vertices':mesh.vertices, 'faces':mesh.faces, 'color':MATERIALS[name]}
                                       for name,mesh in meshes.items() if mesh.faces})
    write_json(args.output/'manifest.json', {
        'bbox_wgs84':[west,south,east,north], 'extent_square_km':extent.area/1e6,
        'projection':local_crs, 'gltf_scene_units':'meters', 'building_height_sources':buildings,
        'road_segments_including_junction_connections':len(road_data.findall('road')),
        'junctions':len(road_data.findall('junction')), 'driving_lane_sections':lanes,
        'opendrive_signals':len(road_data.findall('.//road/signals/signal')),
        'carla_topology_edges':len(network.get_topology()), 'facilities':{key:len(rows) for key,rows in layers.items()},
        'sources':{'osm':'https://www.openstreetmap.org/copyright',
                   'seoul_signal_mounts':'https://data.seoul.go.kr/dataList/OA-15546/A/1/datasetView.do',
                   'seoul_crossings':'https://data.seoul.go.kr/dataList/OA-22364/F/1/datasetView.do'},
    })


if __name__ == '__main__':
    main()
