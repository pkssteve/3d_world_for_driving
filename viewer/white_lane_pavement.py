"""Recover pavement edges where a pair of surveyed lane lines shows a wider road."""

from math import ceil

import numpy as np
from shapely import covers, distance, get_coordinates, line_interpolate_point, line_locate_point, points, union_all
from shapely.geometry import GeometryCollection, LineString
from shapely.ops import substring

MIN_RUN_M = 7.5
SIDE_REACH_M = 1.65
LANE_REACH_M = 3.15


def positions(lines, stations):
    return get_coordinates(line_interpolate_point(lines, stations))


def supported_runs(trace, road, survey, own):
    steps = max(2, ceil(trace.length / 1.45))
    spacing = trace.length / steps
    stations = (np.arange(steps) + .5) * spacing
    xy = positions(trace, stations)
    direction = positions(trace, np.minimum(trace.length, stations + .56)) - positions(trace, np.maximum(0., stations - .56))
    direction /= np.maximum(np.linalg.norm(direction, axis=1)[:, None], .002)
    normal = direction[:, ::-1] * [-1., 1.]
    left = covers(road, points(xy + normal * SIDE_REACH_M))
    right = covers(road, points(xy - normal * SIDE_REACH_M))
    near = (left != right) & (distance(points(xy), road.boundary) < 1.0)
    probes = np.flatnonzero(near)
    if not probes.size:
        return []
    inward = np.where(left[probes, None], normal[probes], -normal[probes])
    nearer_line = points(xy[probes] + LANE_REACH_M * inward)
    rows, others = survey.query(nearer_line, predicate="dwithin", distance=.9)
    different = others != own
    rows, others = rows[different], others[different]
    if not rows.size:
        return []
    neighbors = survey.geometries[others]
    at = line_locate_point(neighbors, nearer_line[rows])
    tangents = positions(neighbors, at + .6) - positions(neighbors, np.maximum(0., at - .6))
    norms = np.maximum(np.linalg.norm(tangents, axis=1), .002)
    alignment = np.abs(np.sum(tangents * direction[probes[rows]], axis=1) / norms)
    allowed = np.zeros(steps, dtype=bool)
    allowed[probes[rows[alignment >= .93]]] = True
    runs = []
    for inward_side in (left, right):
        limits = np.flatnonzero(np.diff(np.r_[False, allowed & inward_side, False]))
        for start, end in zip(limits[::2], limits[1::2], strict=True):
            if (end - start) * spacing >= MIN_RUN_M:
                runs.append(substring(trace, start * spacing, end * spacing))
    return runs


def recover_pavement(envelope, road, blocked, survey, styles, white_start):
    if road.is_empty:
        return GeometryCollection(), 0, 0., set()
    nearby = envelope.buffer(2.0)
    band = road.boundary.buffer(1.0)
    # A stitched map boundary is not the edge of a lane.
    interior = envelope.buffer(-1.65)
    clear_width = road.buffer(2.1).difference(blocked)
    shapes = []
    sources = set()
    count = 0
    meters = 0.
    for index in survey.query(nearby, predicate="intersects"):
        if index < white_start or styles[index] != "dashed":
            continue
        stroke = survey.geometries[index]
        if not stroke.intersects(band):
            continue
        local = stroke.intersection(interior)
        pieces = (local,) if isinstance(local, LineString) else getattr(local, "geoms", ())
        for piece in pieces:
            if not isinstance(piece, LineString) or piece.length < MIN_RUN_M:
                continue
            for run in supported_runs(piece, road, survey, index):
                patch = run.buffer(1.48, quad_segs=3).intersection(clear_width).difference(road)
                if patch.area > .22:
                    shapes.append(patch)
                    sources.add(int(index))
                    count += 1
                    meters += run.length
    return union_all(shapes, grid_size=.002).buffer(0), count, meters, sources
