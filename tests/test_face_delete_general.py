"""Delete in solids where edge operation names do not identify the feature."""
from math import pi
from pathlib import Path
import unittest
from unittest.mock import patch

import build123d as cad

from test_face_delete_models import _faces, _frozen, _step, _worker_roundtrip
from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.smart_delete_faces import UnsupportedSelection, prepare_face_delete
from UI.model.snapshot import load_snapshot
from UI.model.split_face_review import same_patch_locus


class GeneralDeletionTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(heal_executor(_worker_roundtrip))

    def test_plate_perimeter_and_bore_bevels_preserve_the_opposite_round(self):
        blank = cad.Box(42, 16, 8) - cad.Cylinder(5.9, 12).translate((13, 0, 0))
        bore = blank.edges().filter_by(cad.GeomType.CIRCLE).sort_by(cad.Axis.Z)
        stock = cad.fillet([bore[-1]], 1)
        lower = stock.edges().group_by(cad.Axis.Z)[0]
        graph = _frozen(cad.chamfer(lower, 1))
        source = graph.latest_solid
        picks = _faces(source, lambda f: f.geom_type == cad.GeomType.CONE or
                       f.geom_type == cad.GeomType.PLANE and abs(f.normal_at().Z) > .1 and abs(f.normal_at().Z) < .9)
        self.assertEqual(len(picks), 5)
        opposite, = source.faces().filter_by(cad.GeomType.TORUS)
        for indices in (*((i,) for i in picks), picks):
            with self.subTest(picks=indices):
                result = prepare_face_delete(graph, source, indices)
                state = FeatureGraph.from_data(result.to_data())
                part = state.latest_solid
                self.assertTrue(part.is_valid)
                self.assertFalse(part.is_inside((13, 0, 0)))
                self.assertEqual(len(part.faces()), len(source.faces()) - len(indices))
                self.assertTrue(any(same_patch_locus(opposite, f) for f in part.faces()))
                if len(indices) == 5:
                    self.assertAlmostEqual(part.volume, stock.volume, places=6)

    def test_straight_span_between_two_toroidal_corners_replays_locally(self):
        stock = cad.Box(50, 30, 8)
        rounded = cad.fillet(stock.edges().filter_by(cad.Axis.Z), 5)
        graph = _frozen(cad.fillet(rounded.edges().group_by(cad.Axis.Z)[-1], 1.2))
        source = graph.latest_solid
        edge, = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER and f.center().Y > 14
                        and abs(f.center().X) < 1.e-5)
        with heal_executor(lambda *_: self.fail('Should restore just the straight span locally')):
            result = prepare_face_delete(graph, source, (edge,))
            replay = FeatureGraph.from_data(result.to_data())
        for state in (result, replay):
            part = state.latest_solid
            self.assertTrue(part.is_valid)
            self.assertAlmostEqual(part.volume - source.volume, 40 * 1.2**2 * (1 - pi / 4))
            self.assertTrue(part.is_inside((0, 14.95, 3.95)))
            self.assertFalse(part.is_inside((0, -14.95, 3.95)))
            self.assertEqual(len(part.faces().filter_by(cad.GeomType.TORUS)), 4)

    def test_socket_rim_preserves_the_planar_partition_and_other_bodies(self):
        project = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        graph = load_snapshot(project, include_feature_graph=True)[-1]
        source = graph.latest_solid
        base = source.solids()[0]
        height = base.bounding_box().max.Z
        rounds = {f for f in base.faces() if f.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.TORUS)
                  and abs(f.bounding_box().max.Z - height) < 1.e-5}
        self.assertEqual(len(rounds), 8)
        picks = _faces(source, lambda f: f in rounds)
        disc, = [f for f in base.faces() if f.geom_type == cad.GeomType.PLANE and len(f.edges()) == 1]
        edited = prepare_face_delete(graph, source, picks)
        self.assertTrue(all(a.is_same(b) for a, b in zip(source.solids()[1:],
                                                         edited.latest_solid.solids()[1:], strict=True)))
        for state in (edited, FeatureGraph.from_data(edited.to_data())):
            result = state.latest_solid
            self.assertTrue(result.is_valid)
            self.assertEqual(len(result.solids()), 15)
            self.assertEqual(len(result.faces()), len(source.faces()) - 8)
            self.assertTrue(any(same_patch_locus(disc, f) for f in result.solids()[0].faces()))

    def test_scoped_removal_on_full_round_box(self):
        box = cad.Box(20, 12, 8)
        stock = cad.fillet(box.edges(), .8)
        graph = _frozen(stock)
        source = graph.latest_solid
        chosen, = _faces(source, lambda f: f.geom_type == cad.GeomType.CYLINDER
                         and f.center().Y > 5 and f.center().Z > 3)
        result = prepare_face_delete(graph, source, (chosen,))
        self.assertEqual(len(result.features[-1].parameters['target_faces']), 1)
        for state in (result, FeatureGraph.from_data(result.to_data())):
            part = state.latest_solid
            self.assertTrue(part.is_valid)
            self.assertEqual(len(part.faces().filter_by(cad.GeomType.CYLINDER)), 11)
            self.assertEqual(len(part.faces().filter_by(cad.GeomType.SPHERE)), 6)
            self.assertTrue(part.is_inside((0, 5.98, 3.98)))
            self.assertFalse(part.is_inside((0, -5.98, 3.98)))
            self.assertFalse(part.is_inside((9.98, 5.98, 0)))

    def test_open_slots_can_rejoin_the_two_remaining_faces(self):
        box = cad.Box(20, 12, 8)
        for tool in (cad.Box(6, 4, 10).translate((0, 6, 0)), cad.Cylinder(2, 10).translate((0, 6, 0)),
                     cad.Box(5, 14, 4).translate((0, 0, 4))):
            part = box - tool
            picks = _faces(part, lambda f: abs(f.center().X) < 9.99 and abs(f.center().Y) < 5.99
                           and abs(f.center().Z) < 3.99)
            with self.subTest(picks=picks):
                result = prepare_face_delete(None, part, picks)
                self.assertTrue(result.is_valid)
                self.assertEqual(len(result.faces()), 6)
                self.assertAlmostEqual(result.volume, box.volume, places=5)

    def test_planar_openings_keep_unrelated_native_faces_without_worker(self):
        blank = cad.Box(50, 16, 8)
        stock = blank.cut(*(cad.Cylinder(1, 10).translate((x, 0, 0)) for x in range(-20, 21, 4)))
        picks = _faces(stock, lambda f: f.geom_type == cad.GeomType.CYLINDER)
        selected = picks[::2]
        with heal_executor(lambda *_: self.fail('Simple holes should not start a native job')):
            result = prepare_face_delete(None, stock, selected)
        self.assertAlmostEqual(result.volume, stock.volume + len(selected) * 8 * pi)
        for i in picks:
            self.assertEqual(stock.faces()[i] in result.faces(), i not in selected)

    def test_parametric_countersink_only_preserves_the_drill_tip(self):
        base = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [24, 16, 8]})
        prefix = FeatureGraph([base])
        part = prefix.latest_solid
        top, = _faces(part, lambda f: f.normal_at().Z > .99)
        ref = make_reference(base.id, part, 'face', top, prefix.body_names[base.id], body_frame=True)
        drill = Feature.create('Bore', 'hole', {
            'face': ref, 'diameter': 4, 'depth': 4, 'drill_point': 'angle', 'tip_angle': 118,
            'hole_kind': 'countersink', 'head_diameter': 6, 'head_angle': 90}, base.id)
        graph = prefix.inserting(1, [drill])
        stock = graph.latest_solid
        head, = _faces(stock, lambda f: f.geom_type == cad.GeomType.CONE and f.center().Z > 0)
        candidate = prepare_face_delete(graph, stock, (head,))
        for state in (candidate, FeatureGraph.from_data(candidate.to_data())):
            result = state.latest_solid
            tip, = result.faces().filter_by(cad.GeomType.CONE)
            self.assertLess(tip.center().Z, 0)
            self.assertAlmostEqual(result.volume - stock.volume, 7 * pi / 3, places=5)
            self.assertEqual(state.features[:-1], graph.features)

    def test_dense_array_reopens_with_only_the_picked_hole_filled(self):
        stock = cad.Box(200, 30, 8)
        xs = (-8, -4, 0, 4, 8)
        graph = _frozen(stock.cut(*(cad.Cylinder(1, 10).translate((x, 0, 0)) for x in xs)))
        part = graph.latest_solid
        pick, = _faces(part, lambda f: f.geom_type == cad.GeomType.CYLINDER and 2 < f.center().X < 6)
        from UI.model.geometry_references import _frame
        with patch('UI.model.geometry_references._frame', wraps=_frame) as frames:
            result = prepare_face_delete(graph, part, (pick,))
            self.assertEqual(frames.call_count, 1)
        for state in (result, FeatureGraph.from_data(result.to_data())):
            self.assertFalse(state.blocked)
            self.assertAlmostEqual(state.latest_solid.volume, stock.volume - 32 * pi, places=5)
            for x in xs:
                self.assertEqual(state.latest_solid.is_inside((x, 0, 0)), x == 4)

    def test_rotated_step_narrow_stock_is_not_a_bevel(self):
        box = cad.Box(10, 8, 6)
        shape = cad.chamfer(box.edges().filter_by(cad.Axis.Z), 3.7)
        part = _step(shape.rotate(cad.Axis.Z, 17).rotate(cad.Axis.Y, 32))
        pick = min(range(len(part.faces())), key=lambda i: part.faces()[i].area)
        with self.assertRaises(UnsupportedSelection):
            prepare_face_delete(None, part, (pick,))
        bevel = max(range(len(part.faces())), key=lambda i: part.faces()[i].area
                    if part.faces()[i].area < 31.5 else 0)
        healed = prepare_face_delete(None, part, (bevel,))
        self.assertAlmostEqual(healed.volume, 356.79, places=5)

    def test_delete_just_counterbore_on_blind_drilling(self):
        box = cad.Box(24, 16, 8)
        drilled = box - cad.Cylinder(2, 6).translate((5, 0, 2))
        stock = drilled - cad.Cylinder(3.2, 4).translate((5, 0, 4))
        picks = _faces(stock, lambda f: (f.geom_type == cad.GeomType.CYLINDER and f.radius > 3)
                       or (f.geom_type == cad.GeomType.PLANE and abs(f.center().Z - 2) < 1.e-6))
        result = prepare_face_delete(None, stock, picks)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.volume, drilled.volume, places=5)
        self.assertFalse(result.is_inside((5, 0, 2.5)))
        self.assertTrue(result.is_inside((7.5, 0, 2.5)))
        self.assertTrue(result.is_inside((5, 0, -2.5)))


if __name__ == '__main__':
    unittest.main()
