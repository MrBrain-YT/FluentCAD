"""Delete on independent B-reps, including parts with no edge treatment history."""
from math import pi
from pathlib import Path
import sys
import tempfile
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.delete_face_heal import heal_executor
from UI.model.direct_document_mode import enter_direct_document, finalize_direct_document_edit
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_worker import decode, request, solve
from UI.model.legacy_conversion import encode_body
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.solid_operations import import_step_body


def _worker_roundtrip(stock, selected):
    """Reproduce the viewport worker's loss of native shape identity."""
    return decode(solve(request(stock, selected)))


def _step(shape):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'stock.step'
        cad.export_step(shape, path)
        return import_step_body(str(path))


def _faces(shape, predicate):
    return tuple(i for i, face in enumerate(shape.faces()) if predicate(face))


def _frozen(shape):
    return FeatureGraph([Feature.create('Stock', 'frozen_body', {'brep': encode_body(shape)})])


class FaceDeleteModelsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(heal_executor(_worker_roundtrip))
        self.stock = cad.Box(24, 16, 8)
        self.bored = self.stock - cad.Cylinder(2, 12).translate((5, 0, 0))

    def assertSolid(self, shape, volume, faces):
        self.assertTrue(shape.is_valid)
        self.assertEqual(len(shape.solids()), 1)
        self.assertAlmostEqual(shape.volume, volume, delta=1.e-5)
        self.assertEqual(len(shape.faces()), faces)

    def test_step_bore_keeps_opposite_rim_and_through_passage(self):
        circles = self.bored.edges().filter_by(cad.GeomType.CIRCLE)
        for operation, kind in ((cad.chamfer, cad.GeomType.CONE), (cad.fillet, cad.GeomType.TORUS)):
            with self.subTest(operation=operation.__name__):
                source = _step(operation(circles, .75))
                bottom = operation([edge for edge in circles if edge.center().Z < 0], .75)
                top, = _faces(source, lambda f: f.geom_type == kind and f.center().Z > 0)
                result = prepare_face_delete(None, source, (top,))
                self.assertSolid(result, bottom.volume, 8)
                rim, = result.faces().filter_by(kind)
                self.assertLess(rim.center().Z, 0)
                self.assertFalse(result.is_inside((5, 0, 0)))
                self.assertTrue(result.is_inside((7.1, 0, 3.95)))
                self.assertFalse(result.is_inside((7.1, 0, -3.95)))

    def test_step_intersecting_bores_heal_as_one_selection(self):
        cross = cad.Cylinder(1, 30).rotate(cad.Axis.Y, 90)
        source = _step(self.stock - cross - cad.Cylinder(2, 30))
        walls = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER)
        self.assertEqual(len(walls), 3)
        result = prepare_face_delete(None, source, walls)
        self.assertSolid(result, self.stock.volume, 6)
        for point in ((-10, 0, 0), (10, 0, 0), (0, 0, 3)):
            self.assertFalse(source.is_inside(point))
            self.assertTrue(result.is_inside(point))

    def test_removing_cross_drill_rejoins_two_halves_of_the_retained_bore(self):
        cross = cad.Cylinder(1, 30).rotate(cad.Axis.Y, 90)
        source = _step(self.stock - cross - cad.Cylinder(2, 30))
        large, = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER and f.radius > 1.5)
        result = prepare_face_delete(None, source, (large,))
        self.assertSolid(result, self.stock.volume - 24 * pi, 7)
        through, = result.faces().filter_by(cad.GeomType.CYLINDER)
        self.assertAlmostEqual(through.radius, 1)
        self.assertAlmostEqual(through.area, 48 * pi, delta=1.e-5)
        self.assertFalse(result.is_inside((0, 0, 0)))
        self.assertTrue(result.is_inside((0, 0, 3)))

    def test_open_side_pocket_restores_both_top_and_end_faces(self):
        source = _step(self.stock - cad.Box(9, 8, 6).translate((10, 0, 4)))
        # A three-sided pocket has no closed inner wire on the top face.
        pocket = _faces(source, lambda f: f.bounding_box().min.X > 5 and f.bounding_box().min.Z > .9)
        self.assertEqual(len(pocket), 4)
        result = prepare_face_delete(None, source, pocket)
        self.assertSolid(result, self.stock.volume, 6)
        for point in ((6, 0, 3.9), (11.9, 0, 1.1)):
            self.assertFalse(source.is_inside(point))
            self.assertTrue(result.is_inside(point))

    def test_mixed_hole_and_single_bevel_preserve_other_three_corners(self):
        beveled = cad.chamfer(self.stock.edges().filter_by(cad.Axis.Z), 1)
        source = beveled - cad.Cylinder(2, 12).translate((5, 0, 0))
        graph = _frozen(source)
        picks = _faces(graph.latest_solid, lambda f: f.geom_type == cad.GeomType.CYLINDER
                       or (f.center().X < -11 and f.center().Y < -7))
        self.assertEqual(len(picks), 2)
        candidate = prepare_face_delete(graph, graph.latest_solid, picks)
        self.assertEqual(len(candidate.features), 2)
        for result in (candidate.latest_solid, FeatureGraph.from_data(candidate.to_data()).latest_solid):
            self.assertSolid(result, self.stock.volume - 12, 9)
            self.assertTrue(result.is_inside((5, 0, 0)))
            for x in (-11.9, 11.9):
                for y in (-7.9, 7.9):
                    self.assertEqual(result.is_inside((x, y, 0)), x < 0 and y < 0)

    def test_step_bevel_larger_than_both_supports_restores_only_one_corner(self):
        blank = cad.Box(10, 8, 6)
        source = _step(cad.chamfer(blank.edges().filter_by(cad.Axis.Z), 3.7))
        land, = _faces(source, lambda f: f.center().X < -4.99)
        with self.assertRaises(ValueError):
            prepare_face_delete(None, source, (land,))
        self.assertAlmostEqual(source.bounding_box().min.X, -5)
        self.assertAlmostEqual(source.volume, 315.72)
        pick, = _faces(source, lambda f: f.center().X < -3 and f.center().Y < -2)
        result = prepare_face_delete(None, source, (pick,))
        self.assertSolid(result, blank.volume - 3 * 6 * 3.7 ** 2 / 2, 9)
        self.assertAlmostEqual(result.bounding_box().min.X, -5)
        self.assertAlmostEqual(result.bounding_box().min.Y, -4)
        self.assertTrue(result.is_inside((-4.9, -3.9, 0)))
        self.assertFalse(result.is_inside((-4.9, 3.9, 0)))
        self.assertFalse(result.is_inside((4.9, -3.9, 0)))

    def test_step_closed_chain_and_corner_patches_restore_all_six_supports(self):
        for operation in (cad.chamfer, cad.fillet):
            for full in (False, True):
                with self.subTest(operation=operation.__name__, all_edges=full):
                    edges = self.stock.edges()
                    source = _step(operation(edges if full else edges.group_by(cad.Axis.Z)[-1], 1))
                    picks = _faces(source, lambda f: f.geom_type != cad.GeomType.PLANE
                                   or max(map(abs, f.normal_at())) < .99)
                    self.assertEqual(len(picks), 20 if full else 4)
                    result = prepare_face_delete(None, source, picks)
                    self.assertSolid(result, self.stock.volume, 6)
                    self.assertEqual(len(result.faces().filter_by(cad.GeomType.PLANE)), 6)
                    self.assertTrue(result.is_inside((11.9, 7.9, 3.9)))

    def test_direct_rounded_pocket_keeps_independent_hole_after_reopen(self):
        tool = cad.Box(8, 6, 6).translate((-4, 0, 4))
        pocket = cad.fillet(tool.edges().filter_by(cad.Axis.Z), 1)
        graph = enter_direct_document(_frozen(self.bored - pocket))
        source = graph.latest_solid
        picks = _faces(source, lambda f: f.bounding_box().min.X > -9 and f.bounding_box().max.X < 1)
        self.assertEqual(len(picks), 9)  # Four walls, four rounds and the floor.
        candidate = prepare_face_delete(graph, source, picks)
        saved = finalize_direct_document_edit(graph, candidate)
        reopened = FeatureGraph.from_data(saved.to_data())
        self.assertEqual([step.id for step in reopened.features], [graph.latest_solid_id])
        self.assertFalse(source.is_inside((-4, 0, 3)))
        for part in (candidate.latest_solid, reopened.latest_solid):
            self.assertSolid(part, self.bored.volume, 7)
            self.assertTrue(part.is_inside((-4, 0, 3)))
            self.assertFalse(part.is_inside((5, 0, 3)))

    def test_step_internal_round_removes_material_at_only_the_selected_corner(self):
        tool = cad.Box(8, 6, 6).translate((-4, 0, 4))
        pocket = cad.fillet(tool.edges().filter_by(cad.Axis.Z), 1)
        source = _step(self.bored - pocket)
        corner, = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER
                         and f.center().X < -4 and f.center().Y > 0)
        result = prepare_face_delete(None, source, (corner,))
        self.assertSolid(result, source.volume - 3 * (1 - pi / 4), 15)
        self.assertTrue(source.is_inside((-7.9, 2.9, 2)))
        self.assertFalse(result.is_inside((-7.9, 2.9, 2)))
        self.assertTrue(result.is_inside((-7.9, -2.9, 2)))
        self.assertFalse(result.is_inside((5, 0, 0)))

    def test_parametric_counterbore_and_drill_point_replay(self):
        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [24, 16, 8]})
        prefix = FeatureGraph([base])
        top, = _faces(prefix.latest_solid, lambda f: f.normal_at().Z > .99)
        ref = make_reference(base.id, prefix.latest_solid, 'face', top, prefix.body_names[base.id],
                             body_frame=True)
        drill = Feature.create('Hole', 'hole', {
            'face': ref, 'diameter': 4, 'depth': 4, 'drill_point': 'angle', 'tip_angle': 118,
            'hole_kind': 'counterbore', 'head_diameter': 6, 'head_depth': 2,
        }, base.id)
        graph = prefix.inserting(1, [drill])
        source = graph.latest_solid
        picks = _faces(source, lambda f: f.geom_type != cad.GeomType.PLANE or abs(f.center().Z - 2) < 1.e-7)
        self.assertEqual(len(picks), 4)
        candidate = prepare_face_delete(graph, source, picks)
        self.assertEqual(candidate.features[:-1], graph.features)
        self.assertEqual(candidate.features[-1].input_id, drill.id)
        self.assertEqual(len(candidate.features[-1].parameters['target_faces']), 4)
        for state in (candidate, FeatureGraph.from_data(candidate.to_data())):
            self.assertFalse(state.blocked)
            self.assertSolid(state.latest_solid, self.stock.volume, 6)
            self.assertFalse(state.results[drill.id].is_inside((0, 0, -.5)))
            self.assertTrue(state.latest_solid.is_inside((0, 0, -.5)))

    def test_two_bodies_edited_together_keep_third_body_and_order(self):
        edges = self.stock.edges().filter_by(cad.Axis.Z)
        left = cad.chamfer(edges, 1).solid().translate((-32, 0, 0))
        right = cad.fillet(edges, 1).solid().translate((32, 0, 0))
        graph = _frozen(cad.Part([left, self.bored.solid(), right]))
        source = graph.latest_solid
        picks = _faces(source, lambda f: abs(f.center().X) > 40 and f.center().Y > 6
                       and (f.geom_type == cad.GeomType.CYLINDER or max(map(abs, f.normal_at())) < .99))
        self.assertEqual(len(picks), 2)
        candidate = prepare_face_delete(graph, source, picks)
        self.assertTrue(candidate.latest_solid.solids()[1].is_same(source.solids()[1]))
        for state in (candidate, FeatureGraph.from_data(candidate.to_data())):
            self.assertEqual(state.body_names[state.latest_solid_id], graph.body_names[graph.latest_solid_id])
            a, b, c = state.latest_solid.solids()
            self.assertSolid(a, self.stock.volume - 3 * 4, 9)
            self.assertSolid(b, self.bored.volume, 7)
            self.assertSolid(c, self.stock.volume - 3 * 8 * (1 - pi / 4), 9)
            for body, x in ((a, -43.95), (c, 43.95)):
                self.assertTrue(body.is_inside((x, 7.95, 0)))
                self.assertFalse(body.is_inside((x, -7.95, 0)))

    def test_partial_pocket_cannot_apply_even_with_a_complete_hole_on_another_body(self):
        pocket = self.stock - cad.Box(8, 6, 6).translate((-4, 0, 4))
        graph = _frozen(cad.Part([self.bored.solid(), pocket.solid().translate((32, 0, 0))]))
        source, before = graph.latest_solid, graph.to_data()
        hole, = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER)
        floor, = _faces(source, lambda f: abs(f.center().Z - 1) < 1.e-7)
        walls = _faces(source, lambda f: abs(f.center().Z - 2.5) < 1.e-7)
        self.assertEqual(len(walls), 4)
        # OCCT alone can erase the entire pocket for a single wall pick.
        for partial in ((floor,), (walls[0],), walls, (*walls[1:], floor)):
            with self.subTest(partial=partial), self.assertRaises(ValueError):
                prepare_face_delete(graph, source, (hole, *partial))
            self.assertEqual(graph.to_data(), before)
            self.assertIs(graph.latest_solid, source)
            self.assertFalse(source.is_inside((5, 0, 0)))
            self.assertFalse(source.is_inside((28, 0, 3)))
            self.assertTrue(source.is_inside((28, 0, 0)))


if __name__ == '__main__':
    unittest.main()
