import unittest

import numpy as np
from shapely import STRtree, linestrings
from shapely.geometry import LineString

from centerline_fit import RoadAxes, fitted_centerline, positions_along


class CenterlineFitTest(unittest.TestCase):
    def setUp(self):
        segments = np.array([[[0., 0.], [30., 0.]], [[30., 0.], [58., 0.]],
                             [[0., 9.], [58., 9.]], [[0., 21.], [58., 21.]], [[0., 23.], [58., 23.]]])
        unit = segments[:, 1] - segments[:, 0]
        unit /= np.linalg.norm(unit, axis=1)[:, None]
        self.roads = RoadAxes(STRtree(linestrings(segments)), unit, np.full(5, 3.), segments,
                              np.array([True, True, False, True, True]), np.arange(5))
        self.approaches = [LineString([(1, 1.3), (18, .6)]),
                           LineString([(24, -.8), (39, -1.05), (57, -1.3)])]

    def test_crossing_approaches_align_across_connected_ways(self):
        for approach in self.approaches:
            fitted, measurements = fitted_centerline(approach, self.roads)
            self.assertIsNotNone(measurements)
            self.assertLess(max(abs(y) for _, y in fitted.coords), .002)

    def test_ambiguous_and_non_symmetric_roads_keep_the_surveyed_line(self):
        for line in [LineString([(2, 9.4), (50, 9.4)]), LineString([(2, 22), (50, 22)])]:
            fitted, measurements = fitted_centerline(line, self.roads)
            self.assertIsNone(measurements)
            self.assertTrue(fitted.equals_exact(line, 1e-6))

    def test_white_marking_protects_intentional_offset(self):
        guard = STRtree([LineString([(0., .23), (57., .23)])])
        approach = self.approaches[0]
        fitted, measurements = fitted_centerline(approach, self.roads, guard)
        self.assertIsNone(measurements)
        self.assertTrue(fitted.equals_exact(approach, 1e-6))

    def test_short_centerline_segment_next_to_crossing_uses_the_same_axis(self):
        fitted, measurements = fitted_centerline(LineString([(19, .75), (23, .79)]), self.roads)
        self.assertIsNotNone(measurements)
        self.assertLess(max(abs(y) for _, y in fitted.coords), .002)

    def test_tangent_sampling_stays_at_the_closest_end(self):
        curve = LineString([(4., 2.), (7., 2.), (7., 7.)])
        np.testing.assert_array_equal(positions_along(curve, [-.6, 9.]), [[4., 2.], [7., 7.]])


if __name__ == "__main__":
    unittest.main()
