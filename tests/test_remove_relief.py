"""Delete Face on complete relief selections, including retained openings."""
import unittest

import build123d as cad
from build123d.topology import SkipClean

from test_face_delete_models import _faces, _frozen, _step, _worker_roundtrip
from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import FeatureGraph
from UI.model.heal_worker import encode
from UI.model.remove_relief import try_remove_relief, verify_relief
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.split_face_review import same_patch_locus


def _relief_faces(part, raised):
    # Plane of the stock is z=5. Leave every island at z=5 and every
    # independent drill that continues into the plate outside the pick.
    def pick(face):
        bounds = face.bounding_box()
        if raised:
            return bounds.min.Z > 4.99 and bounds.max.Z > 5.01
        return .99 < bounds.min.Z < 4.99
    return _faces(part, pick)


def _ring(raised):
    ring = cad.Cylinder(8, 4) - cad.Cylinder(5, 6)
    return ring.translate((0, 0, 7 if raised else 3))


class RemoveReliefTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(heal_executor(_worker_roundtrip))
        self.plate = cad.Box(50, 30, 10) - cad.Cylinder(2, 20).translate((19, 10, 0))

    def assertRestored(self, part, stock):
        self.assertTrue(part.is_valid)
        self.assertTrue(part.solid().is_manifold)
        self.assertEqual(len(part.solids()), 1)
        self.assertAlmostEqual(part.volume, stock.volume, delta=1.e-5)
        self.assertEqual(len(part.faces()), len(stock.faces()))
        for face in stock.faces():
            self.assertTrue(any(same_patch_locus(face, other) for other in part.faces()), face.center())

    def test_island_hole_transferred_without_erasing_remote_seams(self):
        # A global same-domain cleanup also merges the extension of the
        # plate on the left. Those seams are not adjacent to the selection.
        with SkipClean():
            stock = (self.plate - cad.Cylinder(1, 24)) + cad.Box(10, 30, 10).translate((-30, 0, 0))
            source = (stock - _ring(False)).solid()
        self.assertEqual(len(stock.faces()), 12)
        ids = _relief_faces(source, False)
        selected = tuple(source.faces()[i] for i in ids)
        bore, = [f for f in source.faces() if f.geom_type == cad.GeomType.CYLINDER and f.radius == 1]
        result = try_remove_relief(source, selected)
        self.assertIsNotNone(result)
        self.assertRestored(result, stock)
        self.assertIn(bore, result.faces())
        self.assertTrue(verify_relief(source, selected, result))
        with heal_executor(lambda *_: self.fail('Keep the original remote seams')):
            self.assertRestored(prepare_face_delete(None, source, ids), stock)
        self.assertFalse(verify_relief(source, selected, stock.clean().solid()))

    def test_step_ring_with_drills_through_island_and_cap(self):
        drilled = self.plate - cad.Cylinder(1, 24) - cad.Cylinder(1, 24).translate((6.5, 0, 0))
        for raised in (False, True):
            with self.subTest(raised=raised):
                part = self.plate + _ring(True) if raised else self.plate - _ring(False)
                part = part - cad.Cylinder(1, 24) - cad.Cylinder(1, 24).translate((6.5, 0, 0))
                source = _step(part.rotate(cad.Axis.Y, 37))
                ids = _relief_faces(source.rotate(cad.Axis.Y, -37), raised)
                self.assertEqual(len(ids), 3)
                selected = tuple(source.faces()[i] for i in ids)
                before = encode(source.wrapped)
                local = try_remove_relief(source.solid(), selected)
                self.assertIsNotNone(local)
                self.assertTrue(verify_relief(source.solid(), selected[::-1], cad.Part([local]).solid()))
                self.assertEqual(encode(source.wrapped), before)
                healed = prepare_face_delete(None, source, ids)
                for result in (healed, local):
                    restored = result.rotate(cad.Axis.Y, -37)
                    self.assertRestored(restored, drilled)
                    for x, y in ((0, 0), (6.5, 0), (19, 10)):
                        for z in (-4.9, 4.9):
                            self.assertFalse(restored.is_inside((x, y, z)))
                    self.assertTrue(restored.is_inside((6.5, 1.1, 4.9)))

    def test_partial_or_shallow_bore_does_not_authorize_removing_a_wall(self):
        source = (self.plate + _ring(True)).solid()
        ids = _relief_faces(source, True)
        selected = tuple(source.faces()[i] for i in ids)
        self.assertEqual(len(ids), 3)
        for missing in selected:
            partial = tuple(f for f in selected if f != missing)
            self.assertIsNone(try_remove_relief(source, partial))
        shallow = (source - cad.Cylinder(1, 4).translate((6.5, 0, 9))).solid()
        picks = tuple(f for f in shallow.faces() if
                      (f.geom_type == cad.GeomType.CYLINDER and f.radius >= 5)
                      or (f.geom_type == cad.GeomType.PLANE and f.center().Z > 8.99))
        self.assertEqual(len(picks), 3)
        self.assertIsNone(try_remove_relief(shallow, picks))
        self.assertFalse(verify_relief(shallow, picks, self.plate.solid()))

    def test_blind_drill_retains_its_floor_below_pocket_or_boss(self):
        drill = cad.Cylinder(1, 12).translate((1, 0, 4))
        stock = self.plate - drill
        for raised in (False, True):
            with self.subTest(raised=raised):
                tool = cad.Cylinder(6, 4).translate((0, 0, 7 if raised else 3))
                source = (self.plate + tool if raised else self.plate - tool) - drill
                ids = _relief_faces(source, raised)
                self.assertEqual(len(ids), 2)
                with heal_executor(lambda *_: self.fail('Axial drill should be re-trimmed locally')):
                    result = prepare_face_delete(None, source, ids)
                self.assertRestored(result, stock)
                self.assertTrue(result.is_inside((1, 0, -2.01)))
                self.assertFalse(result.is_inside((1, 0, -1.99)))

    def test_external_pin_entering_the_pocket_cannot_be_buried(self):
        support = cad.Box(3, 3, 7).translate((15, 0, 8.5))
        beam = cad.Box(10, 3, 2).translate((10.5, 0, 11))
        pin = cad.Cylinder(.7, 8).translate((6.5, 0, 7))
        source = (self.plate - _ring(False) + support + beam + pin).solid()
        ids = _faces(source, lambda f: (f.geom_type == cad.GeomType.CYLINDER and f.radius > 4)
                     or (f.geom_type == cad.GeomType.PLANE and abs(f.center().Z - 1) < .01))
        self.assertEqual(len(ids), 3)
        selected = tuple(source.faces()[i] for i in ids)
        self.assertIsNone(try_remove_relief(source, selected))
        with self.assertRaises(ValueError):
            prepare_face_delete(None, source, ids)

    def test_step_engraved_and_raised_letters_with_multiple_islands(self):
        letters = cad.extrude(cad.Text('B8', 16, font='Arial'), 2)
        self.assertEqual(sum(len(f.inner_wires()) for f in letters.faces() if f.normal_at().Z > .99), 4)
        for raised in (False, True):
            with self.subTest(raised=raised):
                source = _step(self.plate + letters.translate((0, 0, 5)) if raised
                               else self.plate - letters.translate((0, 0, 3)))
                ids = _relief_faces(source, raised)
                self.assertGreater(len(ids), 10)
                with heal_executor(lambda *_: self.fail('Closed lettering should heal locally')):
                    self.assertRestored(prepare_face_delete(None, source, ids), self.plate)

    def test_native_wrap_at_shaft_seam_uses_curved_support(self):
        from test_native_emboss import feature, fixture

        graph, sketch, _ = fixture(cylinder=True, round_region=True)
        for depth in (-1., 1.):
            with self.subTest(depth=depth):
                wrap = feature(graph, sketch, cylinder=True, depth=depth)
                source = graph.inserting(len(graph.features), [wrap]).latest_solid
                ids = _faces(source, lambda f: f.geom_type == cad.GeomType.BSPLINE or
                             (f.geom_type == cad.GeomType.CYLINDER and abs(f.radius - 10) > .01))
                self.assertEqual(len(ids), 3)
                self.assertRestored(prepare_face_delete(None, source, ids), graph.latest_solid)

    def test_mirrored_array_only_selected_instances_replay(self):
        seed = (cad.Cylinder(4, 4) - cad.Cylinder(2, 6)).translate((-9, -6, 7))
        pair = seed + cad.mirror(seed, about=cad.Plane.YZ)
        opposite = cad.mirror(pair, about=cad.Plane.XZ)
        expected = self.plate.fuse(*opposite.solids())
        graph = _frozen(_step(expected.fuse(*pair.solids())))
        source = graph.latest_solid
        ids = tuple(i for i in _relief_faces(source, True) if source.faces()[i].center().Y < 0)
        self.assertEqual(len(ids), 6)
        candidate = prepare_face_delete(graph, source, ids)
        for state in (candidate, FeatureGraph.from_data(candidate.to_data())):
            self.assertFalse(state.blocked)
            self.assertRestored(state.latest_solid, expected)
            for x in (-9, 9):
                self.assertTrue(state.latest_solid.is_inside((x + 3, 6, 7)))
                self.assertFalse(state.latest_solid.is_inside((x + 3, -6, 7)))

    def test_side_pocket_slot_and_step_keep_remote_drill(self):
        tools = (cad.Box(18, 6, 4).translate((25, 0, 5)),
                 cad.Box(15, 35, 4).translate((0, 0, 5)),
                 cad.Box(20, 40, 4).translate((-20, 0, 5)))
        for tool, count in zip(tools, (4, 3, 2), strict=True):
            with self.subTest(walls=count - 1):
                source = _step(self.plate - tool)
                ids = _relief_faces(source, False)
                self.assertEqual(len(ids), count)
                self.assertRestored(prepare_face_delete(None, source, ids), self.plate)

    def test_shaft_keyways_across_end_and_with_round_ends(self):
        shaft = cad.Cylinder(10, 32) - cad.Cylinder(2, 40)
        slot = cad.Plane.XZ * cad.SlotOverall(22, 5, rotation=90)
        for tool in (cad.Box(6, 6, 28).translate((0, 10, 4)),
                     cad.extrude(slot, 6).translate((0, 13, 0))):
            with self.subTest(tool=tool.center()):
                source = _step(shaft - tool)
                ids = _faces(source, lambda f: f.bounding_box().min.Y > 6.99)
                self.assertIn(len(ids), (4, 5))
                self.assertRestored(prepare_face_delete(None, source, ids), shaft)

    def test_gusset_and_rib_joining_two_supports(self):
        bracket = self.plate + cad.Box(50, 4, 16).translate((0, -13, 13))
        triangle = cad.Plane.YZ * cad.Polygon((-11, 5), (-11, 20), (9, 5), align=None)
        for web in (cad.extrude(triangle, 4), cad.Box(4, 20, 7).translate((0, -1, 8.5))):
            with self.subTest(web=web.center()):
                source = _step(bracket + web)
                ids = _faces(source, lambda f: f.bounding_box().min.Z > 4.99 and f.bounding_box().size.X < 10)
                self.assertIn(len(ids), (3, 4))
                self.assertRestored(prepare_face_delete(None, source, ids), bracket)

    def test_concave_outline_pocket_and_pad(self):
        contour = cad.Polygon((-12, -6), (0, -6), (0, -2), (9, -2), (9, 6), (3, 6),
                              (3, 2), (-4, 2), (-4, 8), (-12, 8), align=None)
        tool = cad.extrude(contour, 4)
        for raised in (False, True):
            with self.subTest(raised=raised):
                part = self.plate + tool.translate((0, 0, 5)) if raised else self.plate - tool.translate((0, 0, 1))
                ids = _relief_faces(part, raised)
                self.assertEqual(len(ids), 11)
                self.assertRestored(prepare_face_delete(None, part, ids), self.plate)


if __name__ == '__main__':
    unittest.main()
