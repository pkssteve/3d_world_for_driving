"""Measure vehicle footprint occupancy on the original XY lane ribbons."""

from math import ceil

from shapely.geometry import LineString, MultiPoint, Point, Polygon
from shapely.ops import unary_union

from _mapo_runtime import road_lengths


INTERVAL_M = .125
LANE_BUFFER_M = .05


def ground_footprint(pose, bounding_box):
    return MultiPoint([(vertex.x, vertex.y) for vertex in bounding_box.get_world_vertices(pose)]).convex_hull


class PlannedLaneOccupancy:
    def __init__(self, network, road_lanes):
        lengths = road_lengths(network)
        self.max_center_error = self.max_wrong_label_center_error = self.max_outside_area = 0.
        self.previous_progress, self.initial_progress = None, None
        self.max_backward_step = 0.
        self.outside_ticks = self.ticks = self.wrong_labels = 0
        self.road_lanes = {tuple(row) for row in road_lanes}
        center_points, ribbons = [], []
        for road, lane in road_lanes:
            length = lengths[road]
            num_segments = ceil(length / INTERVAL_M)
            edges_left, edges_right = [], []
            for index in range(num_segments + 1):
                distance = min(index * length / num_segments, length - 1.e-4)
                s = distance if lane < 0 else max(1.e-4, length - distance)
                wp = network.get_waypoint_xodr(road, lane, s)
                if wp is None:
                    raise ValueError(f"Cannot sample the expected route lane {(road, lane, s)}.")
                center = wp.transform.location
                lateral = wp.transform.get_right_vector()
                half = wp.lane_width / 2.
                center_points.append((center.x, center.y))
                edges_left.append((center.x - lateral.x * half, center.y - lateral.y * half))
                edges_right.append((center.x + lateral.x * half, center.y + lateral.y * half))
            ribbons.append(Polygon(edges_left + edges_right[::-1]))
        if any(not lane.is_valid or lane.is_empty for lane in ribbons):
            raise ValueError("The expected lane ribbons need valid source geometry.")
        self.surface = unary_union(ribbons).buffer(LANE_BUFFER_M)
        self.centerline = LineString(center_points)

    def measure(self, pose, bounding_box, nearest_native_lane):
        center = Point(pose.location.x, pose.location.y)
        body = ground_footprint(pose, bounding_box)
        progress = self.centerline.project(center)
        error = self.centerline.distance(center)
        outside = body.difference(self.surface).area
        if self.initial_progress is None:
            self.initial_progress = progress
        elif self.previous_progress is not None:
            self.max_backward_step = max(self.max_backward_step, self.previous_progress - progress)
        self.previous_progress = progress
        self.max_center_error = max(self.max_center_error, error)
        self.max_outside_area = max(self.max_outside_area, outside)
        self.outside_ticks += outside > 1.e-5
        self.ticks += 1
        if tuple(nearest_native_lane) not in self.road_lanes:
            self.wrong_labels += 1
            self.max_wrong_label_center_error = max(self.max_wrong_label_center_error, error)
        return {"progress_m": progress, "center_error_m": error, "body_outside_area_m2": outside}

    def summary(self):
        return {"source_lane_sample_step_at_most_m": INTERVAL_M, "lane_boundary_buffer_m": LANE_BUFFER_M,
                "evaluated_ticks": self.ticks, "recorded_body_outside_ticks": self.outside_ticks,
                "maximum_body_outside_area_m2": self.max_outside_area,
                "maximum_center_error_m": self.max_center_error, "largest_backwards_step_m": self.max_backward_step,
                "nearer_non_route_labels": self.wrong_labels,
                "max_center_error_when_nearer_non_route_label_m": self.max_wrong_label_center_error,
                "net_forward_distance_m": self.previous_progress - self.initial_progress}
