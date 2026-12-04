import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from shapely import STRtree
from shapely.geometry import LineString, box

V = runpy.run_path(str(Path(__file__).with_name("realign-centerline-joints.py")))


class CenterlineJointTest(unittest.TestCase):
    def test_triangles_join_to_one_stroke_and_parallel_lines_are_ambiguous(self):
        self.assertAlmostEqual(V["classify"]([(-.08, -.01), (-.01, .07)])[0], -.005)
        self.assertEqual(V["classify"]([(-.18, -.06), (.06, .18)])[1], 2)
        self.assertEqual(V["classify"]([(-1.6, -1.45), (1.45, 1.6)])[1], -1)

    def test_shifted_solid_ends_are_rebuilt_on_one_axis(self):
        road = LineString([(0., 0.), (30., 0.)])
        old = STRtree([box(0., -.68, 13., -.52), box(16., .57, 30., .73)])
        [joint] = V["joints"](road, old)
        self.assertGreater(joint.step_m, 1.2)
        line, cut = V["replacement"](joint)
        new = V["PAINT"]["REFERENCE"]["stripe_geometry"](line, "solid")
        old_shape = V["PAINT"]["polygonal"](old.geometries)
        rebuilt = STRtree([old_shape.difference(cut).union(new)])
        [row], rejected = V["verify"]([(joint, line, cut, new)], rebuilt)
        self.assertEqual(rejected, [])
        self.assertGreater(row["missing_before_m"], 2.)
        self.assertEqual(row["missing_after_m"], 0.)
        self.assertLess(row["offset_after_m"], .20)

    def test_an_intentional_gap_between_aligned_strokes_is_ignored(self):
        road = LineString([(0., 0.), (30., 0.)])
        old = STRtree([box(0., -.075, 13., .075), box(16., -.075, 30., .075)])
        self.assertEqual(list(V["joints"](road, old)), [])

    def test_crosswalk_approaches_are_aligned_without_joining_through_crosswalk(self):
        road = LineString([(0., 0.), (30., 0.)])
        old = STRtree([box(0., -.68, 13., -.52), box(16., .57, 30., .73)])
        [joint] = V["joints"](road, old)
        path, window = V["replacement"](joint)
        crossing = box(14.3, -3., 14.7, 3.)
        geometry = {label: [] for label in ("surveyed_crosswalks", "white", "raised",
                                             "Buildings", "Water", "Rail", "Sidewalk")}
        geometry.update(ground=[box(-1., -5., 31., 5.)], crosswalks=[crossing])
        tiles = SimpleNamespace(surveyed_turn_openings=STRtree([]), nearby=lambda _: geometry)
        cut, strokes = V["crossing_approaches"](joint, path, window, tiles, STRtree([]))
        joint.keeps_opening = True
        self.assertFalse(strokes.intersects(crossing))
        old_geometry = V["PAINT"]["polygonal"](old.geometries)
        rebuilt = STRtree([old_geometry.difference(cut).union(strokes)])
        [record], failed = V["verify"]([(joint, path, cut, strokes)], rebuilt)
        self.assertEqual(failed, [])
        self.assertEqual(record["missing_before_m"], record["missing_after_m"])
        self.assertLess(record["offset_after_m"], .2)

    def test_offset_dashes_do_not_supply_long_solid_anchors(self):
        road = LineString([(0., 0.), (22., 0.)])
        old = STRtree([box(1., -.66, 3., -.51), box(7., -.69, 9., -.54),
                       box(12., .54, 14., .69), box(17., .57, 19., .72)])
        self.assertEqual(list(V["joints"](road, old)), [])


if __name__ == "__main__":
    unittest.main()
