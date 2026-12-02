"""Export the pilot surfaces in CARLA RecastBuilder's axes and area classes."""

import argparse
import json
from pathlib import Path
import runpy
import xml.etree.ElementTree as ET

from pyproj import Transformer
from shapely.geometry import LineString, box


AREA = {'Ground': 'block', 'Road': 'road', 'Sidewalk': 'sidewalk',
        'Buildings': 'block', 'Poles': 'block', 'Crosswalk': 'crosswalk'}
FLOORS = {'Ground', 'Road', 'Sidewalk', 'Crosswalk'}


def crosswalk_mesh(osm, manifest):
    builder = runpy.run_path(str(Path(__file__).with_name('build-pilot.py')))
    root = ET.parse(osm).getroot()
    project = Transformer.from_crs(4326, manifest['projection'], always_xy=True)
    west, south, east, north = manifest['bbox_wgs84']
    boundary = box(*project.transform(west, south), *project.transform(east, north))
    nodes = {node.get('id'): (float(node.get('lon')), float(node.get('lat'))) for node in root.findall('node')}
    result = builder['Mesh']()
    for way in root.findall('way'):
        tags = builder['tags'](way)
        if tags.get('footway') != 'crossing' or tags.get('tunnel') == 'yes':
            continue
        refs = [ref.get('ref') for ref in way.findall('nd')]
        if len(refs) < 2 or any(ref not in nodes for ref in refs):
            continue
        trace = LineString([project.transform(*nodes[ref]) for ref in refs])
        surface = trace.buffer(builder['PATHS']['footway'], cap_style='flat').intersection(boundary)
        for part in builder['polygons'](surface):
            result.surface(part, .045)
    return {'vertices': result.vertices, 'faces': result.faces}


def floor_face(vertices, face):
    points = [vertices[index] for index in face]
    area = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1], strict=True))
    return face if area > 0 else reversed(face)


def write_obj(output, groups):
    offset = 1
    for name, area in AREA.items():
        if name not in groups:
            continue
        vertices, faces = (groups[name][field] for field in ('vertices', 'faces'))
        for east, north, height in vertices:
            output.write(f'v {east:.6f} {height:.6f} {-north:.6f}\n')
        output.write(f'usemtl {area}\n')
        for face in faces:
            indices = floor_face(vertices, face) if name in FLOORS else face
            output.write('f ' + ' '.join(str(offset + index) for index in indices) + '\n')
        offset += len(vertices)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('mesh', 'osm', 'manifest', 'output'):
        parser.add_argument(f'--{flag}', required=True, type=Path)
    args = parser.parse_args()
    groups = json.loads(args.mesh.read_text())
    if any(not groups[name]['faces'] for name in ('Road', 'Sidewalk')):
        raise ValueError('The pilot must provide driving and pedestrian surfaces.')
    if 'Crosswalk' not in groups:
        groups['Crosswalk'] = crosswalk_mesh(args.osm, json.loads(args.manifest.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as output:
        write_obj(output, groups)


if __name__ == '__main__':
    main()
