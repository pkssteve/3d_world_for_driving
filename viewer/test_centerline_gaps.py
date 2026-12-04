import json
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from shapely import STRtree
from shapely.geometry import LineString, box

V = runpy.run_path(str(Path(__file__).with_name("repair-centerline-gaps.py")))


class CenterlineGapTest(unittest.TestCase):
    def test_bracketed_gap_is_found_but_unmarked_end_is_ignored(self):
        line = LineString([(0, 0), (22, 0)])
        paint = STRtree([box(1., -.075, 8., .075), box(11., -.075, 20., .075)])
        [gap] = V["rendered_holes"](line, "solid", paint)
        self.assertGreater(gap.path.length, 3.)
        self.assertLess(gap.path.length, 5.)
        self.assertLess(gap.path.bounds[0], 8.)
        self.assertGreater(gap.path.bounds[2], 11.)

    def test_gap_between_matching_ends_is_found(self):
        traces = [LineString([(0, 0), (8, 0)]), LineString([(11, 0), (21, 0)])]
        paint = STRtree([box(0, -.075, 8, .075), box(11, -.075, 21, .075)])
        ends = V["endpoints_for"](traces, ["solid", "solid"], paint)
        [join] = V["witnessed_joins"](ends, paint)
        self.assertAlmostEqual(join.path.length, 3.48, places=2)
        ends = V["endpoints_for"](traces, ["solid", "dashed"], paint)
        self.assertEqual(list(V["witnessed_joins"](ends, paint)), [])

    def test_crossing_and_white_line_block_new_paint(self):
        path = LineString([(3., 0), (7., 0)])
        candidate = V["Candidate"](path, "solid", "surveyed_solid")
        empty = {label: [] for label in ("raised", "Buildings", "Water", "Rail", "Sidewalk",
                                          "crosswalks", "surveyed_crosswalks", "white")}
        def nearby(**change):
            return SimpleNamespace(surveyed_turn_openings=STRtree([]),
                                   nearby=lambda _: {**empty, "ground": [box(0, -2, 10, 2)], **change})
        self.assertEqual(V["supported_patch"](candidate, nearby(crosswalks=[box(4, -2, 5, 2)]))[1], "crosswalk")
        self.assertEqual(V["supported_patch"](candidate, nearby(white=[box(4, .02, 5, .17)]))[1], "white_lane")
        self.assertIsNone(V["supported_patch"](candidate, nearby())[1])

    def test_each_verified_turn_opening_blocks_centerline_fill(self):
        source = json.loads(V["SURVEYED_TURN_OPENINGS"].read_text())
        index = V["surveyed_turn_opening_index"](source["projection"])
        self.assertEqual(len(index.geometries), 6)
        self.assertEqual(len(V["surveyed_turn_opening_index"]("different coordinate system").geometries), 0)
        tiles = SimpleNamespace(surveyed_turn_openings=index)
        for opening in source["openings"]:
            with self.subTest(way_id=opening["osm_way_id"]):
                path = LineString([(x, -z) for x, z in opening["viewer_xz"]])
                candidate = V["Candidate"](path, "double_solid", "matching_survey_ends")
                self.assertEqual(V["supported_patch"](candidate, tiles), (None, "surveyed_turn_opening"))

    def test_both_strokes_are_required_in_a_double_centerline(self):
        path = LineString([(0, 0), (5, 0)])
        paint = STRtree([box(0, .075, 5, .185), box(0, -.185, 3, -.075)])
        self.assertEqual(V["presence"](path, np.array([1., 4.]), "double_solid", paint).tolist(), [True, False])


if __name__ == "__main__":
    unittest.main()
