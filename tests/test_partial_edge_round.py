"""Delete just the straight section of a continuous rounded perimeter."""
from copy import deepcopy
from math import isclose, pi
from pathlib import Path
import sys
import tempfile
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

from UI.model.heal_worker import encode
from UI.model.partial_edge_round import try_partial_round, verify_partial_round
from UI.model.split_face_review import same_patch_locus


def _plate():
    box = cad.Box(50, 30, 8)
    blank = cad.fillet(box.edges().filter_by(cad.Axis.Z), 5)
    return cad.fillet(blank.edges().group_by(cad.Axis.Z)[-1], 1.2).solid()


def _front(body):
    rails = [f for f in body.faces().filter_by(cad.GeomType.CYLINDER) if isclose(f.radius, 1.2)]
    return max(rails, key=lambda f: f.center().Y)


class PartialEdgeRoundTest(unittest.TestCase):
    def test_corner_between_rounded_rims_keeps_the_two_toroidal_ends(self):
        blank = _plate()
        body = cad.fillet(blank.edges().group_by(cad.Axis.Z)[0], .7).solid()
        pick = max((f for f in body.faces().filter_by(cad.GeomType.CYLINDER) if isclose(f.radius, 5)),
                   key=lambda f: f.center().X + f.center().Y)
        after = try_partial_round(body, (pick,))
        self.assertTrue(verify_partial_round(body, (pick,), after))
        self.assertAlmostEqual(after.volume - body.volume, (8 - 1.2 - .7) * 25 * (1 - pi / 4))
        self.assertTrue(after.is_inside((24.99, 14.99, 0)))
        self.assertFalse(after.is_inside((-24.99, 14.99, 0)))
        self.assertEqual(len(after.faces().filter_by(cad.GeomType.TORUS)), 8)

    def test_only_the_straight_span_is_filled_and_both_ends_are_closed(self):
        body = _plate()
        pick = _front(body)
        body.mesh(.1, .5)
        original = encode(body.wrapped)
        after = try_partial_round(body, (pick,))
        self.assertIsInstance(after, cad.Solid)
        self.assertTrue(after.is_valid and after.is_manifold)
        self.assertTrue(verify_partial_round(body, (pick,), after))
        self.assertEqual(encode(body.wrapped), original)
        for face in body.faces():
            self.assertIsNotNone(BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()))
        section = 1.2 ** 2 * (1 - pi / 4)
        self.assertAlmostEqual(after.volume - body.volume, 40 * section, places=6)
        caps = [f for f in after.faces() if f.geom_type == cad.GeomType.PLANE and isclose(f.area, section)]
        self.assertEqual(len(caps), 2)
        for side in (-1, 1):
            cap, = [f for f in caps if f.center().X * side > 0]
            self.assertAlmostEqual(cap.normal_at().X, side)
            self.assertAlmostEqual(cap.center().X, side * 20)
            self.assertFalse(body.is_inside((side * 19.99, 14.99, 3.99)))
            self.assertTrue(after.is_inside((side * 19.99, 14.99, 3.99)))
            self.assertFalse(after.is_inside((side * 20.01, 14.99, 3.99)))
        self.assertFalse(after.is_inside((0, -14.99, 3.99)))

    def test_demo_top_rim_keeps_both_tori_bottom_rounds_and_planar_partition(self):
        from UI.model.snapshot import load_snapshot

        graph = load_snapshot(ROOT / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad', include_feature_graph=True)[-1]
        body = graph.latest_solid.solids()[0]
        bounds = body.bounding_box()
        pick, = [f for f in body.faces().filter_by(cad.GeomType.CYLINDER)
                 if isclose(f.bounding_box().max.Z, bounds.max.Z, abs_tol=1.e-6)
                 and isclose(f.bounding_box().min.X, bounds.min.X, abs_tol=1.e-6)]
        after = try_partial_round(body, (pick,))
        self.assertTrue(verify_partial_round(body, (pick,), after))
        self.assertAlmostEqual(after.volume - body.volume, 71.2 * .8 ** 2 * (1 - pi / 4), places=6)
        for face in body.faces():
            self.assertEqual(any(same_patch_locus(face, f) for f in after.faces()), face != pick)

    def test_rotated_step_without_feature_history(self):
        shape = _plate().rotate(cad.Axis.Y, 33).rotate(cad.Axis.Z, 11).translate((4, 26, -32))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'plate.step'
            cad.export_step(shape, path)
            body = cad.import_step(path).solid()
        pick = _front(body)
        after = try_partial_round(body, (pick,))
        self.assertTrue(verify_partial_round(body, (pick,), deepcopy(after)))
        self.assertAlmostEqual(after.volume - body.volume, 40 * 1.2 ** 2 * (1 - pi / 4), places=6)

    def test_equal_volume_cannot_hide_a_different_pick_or_a_displaced_hole(self):
        body = (_plate() - cad.Cylinder(2, 12).translate((7, 0, 0))).solid()
        pick = _front(body)
        opposite = min(body.faces().filter_by(cad.GeomType.CYLINDER), key=lambda f: f.center().Y)
        after = try_partial_round(body, (pick,))
        self.assertTrue(verify_partial_round(body, (pick,), after))
        self.assertFalse(verify_partial_round(body, (opposite,), after))
        moved_hole = after.mirror(cad.Plane.YZ).solid()
        self.assertAlmostEqual(after.volume, moved_hole.volume)
        self.assertFalse(verify_partial_round(body, (pick,), moved_hole))

    def test_overhanging_stock_blocks_the_restored_corner(self):
        foot = cad.Box(3, 3, 2).translate((0, 15.5, 0))
        post = cad.Box(3, 1, 4).translate((0, 16.5, 2))
        lip = cad.Box(3, 2.4, .15).translate((0, 15.8, 3.8))
        body = (_plate() + foot + post + lip).solid()
        pick = _front(body)
        self.assertAlmostEqual(pick.area, 40 * 1.2 * pi / 2)
        self.assertTrue(body.is_inside((0, 14.95, 3.8)))
        original = encode(body.wrapped)
        self.assertIsNone(try_partial_round(body, (pick,)))
        self.assertEqual(encode(body.wrapped), original)

    def test_declines_foreign_faces_mixed_picks_and_unrelated_rounds(self):
        body = _plate()
        pick = _front(body)
        corner = body.faces().filter_by(cad.GeomType.TORUS)[0]
        vertical = next(f for f in body.faces().filter_by(cad.GeomType.CYLINDER) if isclose(f.radius, 5))
        for selected in ((), (corner,), (vertical,), (pick, corner), (deepcopy(pick),)):
            self.assertIsNone(try_partial_round(body, selected))
            self.assertFalse(verify_partial_round(body, selected, body))
        stock = cad.Box(70, 50, 12).translate((0, 0, -2))
        pocket = (stock - body.rotate(cad.Axis.X, 180).translate((0, 0, 3))).solid()
        self.assertIsNone(try_partial_round(pocket, (_front(pocket),)))


if __name__ == '__main__':
    unittest.main()
