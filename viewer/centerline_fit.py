"""Fit surveyed yellow dividers to the center of unambiguous ground roads."""

from dataclasses import dataclass
from math import ceil

import numpy as np
from shapely import STRtree, get_coordinates, line_interpolate_point, points as point_geometries
from shapely.geometry import LineString

MIN_RUN_M = 7.5
MIN_JOIN_M = 3.2
SAMPLE_M = .9
MIN_TANGENT = .95
MIN_MOVEMENT_M = .04


@dataclass
class RoadAxes:
    tree: STRtree
    directions: np.ndarray
    limits: np.ndarray
    segments: np.ndarray
    eligible: np.ndarray
    way_ids: np.ndarray


def positions_along(trace, stations):
    # Negative Shapely stations count from the far end. Use the near endpoint
    # when averaging a tangent through the start of a marking.
    return get_coordinates(line_interpolate_point(trace, np.clip(stations, 0., trace.length)))


def fitted_centerline(trace, roads, white=None):
    """Use the rendered road axes before painting or clipping at any seam."""
    if trace.length < MIN_JOIN_M:
        return trace, None
    original = np.array(trace.coords, dtype=float)[:, :2]
    original_stations = np.r_[0., np.cumsum(np.linalg.norm(np.diff(original, axis=0), axis=1))]
    # Keep original vertices as well as evenly spaced probes. Any unsupported
    # span then has precisely the original position and geometry.
    probe = np.linspace(0., trace.length, ceil(trace.length / SAMPLE_M) + 1)
    stations = np.unique(np.round(np.r_[probe, original_stations], decimals=6))
    points = positions_along(trace, stations)
    tangents = positions_along(trace, stations + 1.15) - positions_along(trace, stations - 1.15)
    tangents /= np.maximum(.01, np.linalg.norm(tangents, axis=1))[:, None]
    locations = line_interpolate_point(trace, stations)
    samples, segments = roads.tree.query(locations, predicate="dwithin", distance=5.1)
    heading = np.abs(np.sum(tangents[samples] * roads.directions[segments], axis=1))
    good = heading >= MIN_TANGENT
    samples, segments = samples[good], segments[good]
    if not len(samples):
        return trace, None

    axes = roads.segments[segments]
    travel = axes[:, 1] - axes[:, 0]
    t = np.sum((points[samples] - axes[:, 0]) * travel, axis=1) / np.sum(travel**2, axis=1)
    projections = axes[:, 0] + np.clip(t, 0., 1.)[:, None] * travel
    deltas = projections - points[samples]
    distances = np.linalg.norm(deltas, axis=1)
    # A clamped projection beyond the end of a segment is not an alternate
    # carriageway. This matters where OSM ways split at an intersection.
    end_slack = .25 / np.linalg.norm(travel, axis=1)
    within = (distances <= roads.limits[segments]) & (t >= -end_slack) & (t <= 1. + end_slack)
    samples, segments = samples[within], segments[within]
    projections, distances = projections[within], distances[within]
    order = np.lexsort((segments, distances, samples))
    samples, segments = samples[order], segments[order]
    projections, distances = projections[order], distances[order]
    _, first = np.unique(samples, return_index=True)
    if not len(first):
        return trace, None
    at = samples[first]
    chosen = segments[first]
    target = projections[first]
    lateral = distances[first]
    accepted = roads.eligible[chosen].copy()

    # A distinct parallel road near the same alignment makes the projected
    # center ambiguous. Adjacent pieces of one axis agree at their join.
    for i, (start, stop) in enumerate(zip(first, np.r_[first[1:], len(samples)], strict=True)):
        other = slice(start + 1, stop)
        separating = np.linalg.norm(projections[other] - target[i], axis=1) > .85
        competing = roads.way_ids[segments[other]] != roads.way_ids[chosen[i]]
        close = (distances[other] - lateral[i]) < .66
        if np.any(separating & competing & close):
            accepted[i] = False
    # Retain the surveyed divider where moving it onto the road axis would
    # put it next to a surveyed white boundary.
    if white is not None:
        moved = accepted & (lateral >= .40)
        if moved.any():
            indices = np.flatnonzero(moved)
            rows, _ = white.query(point_geometries(target[indices]), predicate="dwithin", distance=.90)
            accepted[indices[rows]] = False

    usable = np.zeros(len(stations), dtype=bool)
    usable[at[accepted]] = True
    fitted = points.copy()
    fitted[at] = target
    # Reject discontinuous projections instead of interpolating between nearby
    # roads. Longitudinally connected roads can meet at the same point.
    interval = np.diff(stations)
    jump = np.linalg.norm(np.diff(fitted, axis=0), axis=1) > (1.20 * interval + .30)
    bad = np.flatnonzero(jump & usable[:-1] & usable[1:])
    usable[bad] = False
    usable[bad + 1] = False
    bounds = np.flatnonzero(np.diff(np.r_[False, usable, False]))
    correction = np.zeros(len(stations))
    for start, stop in zip(bounds[::2], bounds[1::2], strict=True):
        whole_trace = start == 0 and stop == len(stations)
        if stations[stop - 1] - stations[start] < (MIN_JOIN_M if whole_trace else MIN_RUN_M):
            continue
        width = np.ones(stop - start)
        if start:
            width = np.minimum(width, (stations[start:stop] - stations[start]) / 3.5)
        if stop < len(stations):
            width = np.minimum(width, (stations[stop - 1] - stations[start:stop]) / 3.5)
        # Ease back into the source only inside the feature. At shared feature
        # ends both reliable markings meet the same road axis.
        correction[start:stop] = width * width * (3. - 2. * width)
    delta = fitted - points
    shifted = points + delta * correction[:, None]
    magnitude = np.linalg.norm(delta, axis=1)
    changed = magnitude * correction >= MIN_MOVEMENT_M
    if not np.any(changed):
        return trace, None
    # Very dense projections at curves can collapse two adjacent points.
    keep = np.r_[True, np.linalg.norm(np.diff(shifted, axis=0), axis=1) >= .001]
    # Drop redundant probes along the fitted axis at sub-centimeter tolerance.
    result = LineString(shifted[keep]).simplify(.008)
    if not result.is_simple or not .90 * trace.length <= result.length <= 1.10 * trace.length:
        return trace, None
    fully_fitted = changed & (correction >= .999)
    return result, (magnitude[fully_fitted], magnitude[changed] * correction[changed])
