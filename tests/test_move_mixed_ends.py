"""One exact Move Faces transaction for multiple native end-plane families."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS
from UI.model.move_mixed_ends import (
    MOVE_MIXED_ENDS, MOVE_MIXED_ENDS_ARCHIVE, end_plane_stock_mode, review_mixed_end_motions,
)
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS
from UI.model.move_round_ends import MOVE_ROUND_ENDS
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.transforms import body_index_for_face
import test_fusion_fillet_flow as flow_fixture
from test_move_prismatic_ends import end_faces, move, pierced_stock
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


def _model():
    prism = pierced_stock()
    cone = cad.Solid.make_cone(6., 4., 10.).cut(cad.Solid.make_cone(2., 1.5, 10.))
    cone = cone.translate((33., 3., 0.))
    witness = cad.Solid.make_sphere(2., cad.Plane((62., 0., 4.)))
    return prism, cone, witness


def _end(shape, body, sense=1):
    index, = (
        i for i, face in enumerate(shape.faces())
        if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z*sense > 1.-1.e-9
        and body_index_for_face(shape, i) == body
    )
    return index


def _motions(shape):
    return (
        move(_end(shape, 0), translate=(0., 0., 1.), rotate=(0., 8., 0.), pivot=(8., 6., 10.)),
        move(_end(shape, 1), translate=(0., 0., 2.), rotate=(-7., 0., 0.), pivot=(33., 3., 10.)),
        move(_end(shape, 1, -1), translate=(0., 0., 1.), rotate=(0., 5., 0.), pivot=(33., 3., 0.)),
    )


class MixedEndGeometryTest(unittest.TestCase):
    def test_three_independent_motions_keep_native_through_walls_and_untouched_solid(self):
        shape = cad.Part(_model())
        all_bodies = tuple(shape.solids())
        motions = _motions(shape)
        self.assertEqual(end_plane_stock_mode(all_bodies[0]), MOVE_PRISMATIC_ENDS)
        self.assertEqual(end_plane_stock_mode(all_bodies[1]), MOVE_ROUND_ENDS)
        result, owners = review_mixed_end_motions(shape, motions)
        reversed_result, reverse_owners = review_mixed_end_motions(shape, motions[::-1])
        self.assertEqual(owners, (0, 1))
        self.assertEqual(reverse_owners, owners)
        prism, cone, untouched = result.solids()
        self.assertTrue(result.is_valid)
        self.assertTrue(untouched.is_same(all_bodies[2]))
        self.assertAlmostEqual(prism.volume, reversed_result.solids()[0].volume)
        self.assertAlmostEqual(cone.volume, reversed_result.solids()[1].volume)
        area = 16.*12. - math.pi*1.7**2
        xbar = (16.*12.*8. - math.pi*1.7**2*4.) / area
        self.assertAlmostEqual(prism.volume, area*(11.-math.tan(math.radians(8.))*(xbar-8.)), places=6)
        for solid, kind, low, high in ((prism, cad.GeomType.CYLINDER, 0., 8.),
                                       (cone, cad.GeomType.CONE, 5., 7.)):
            bottom, top = end_faces(solid)
            self.assertAlmostEqual(bottom.normal_at().Z, -math.cos(math.radians(low)))
            self.assertAlmostEqual(top.normal_at().Z, math.cos(math.radians(high)))
            self.assertEqual(len(top.inner_wires()), 1)
            self.assertEqual(len(bottom.inner_wires()), 1)
            self.assertTrue(any(face.geom_type == kind for face in solid.faces()))
        self.assertFalse(prism.is_inside((4., 5., 5.)))
        self.assertFalse(cone.is_inside((33., 3., 5.)))
        self.assertTrue(cone.is_inside((36., 3., 5.)))
        self.assertAlmostEqual(shape.volume, sum(body.volume for body in all_bodies))

    def test_one_bad_stock_or_duplicate_invalidates_the_entire_compound(self):
        prism, _, witness = _model()
        damaged = cad.Solid.make_cone(6., 4., 10., angle=180.).translate((33., 3., 0.))
        shape = cad.Part([prism, damaged, witness])
        original = tuple(body.volume for body in shape.solids())
        primary = move(_end(shape, 0), translate=(0., 0., 1.))
        bad = move(_end(shape, 1), translate=(0., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'unbroken round walls'):
            review_mixed_end_motions(shape, [primary, bad])
        with self.assertRaisesRegex(ValueError, 'distinct planar ends'):
            review_mixed_end_motions(shape, [primary, primary])
        self.assertEqual(tuple(body.volume for body in shape.solids()), original)

    def test_cylindrical_stock_with_offset_hole_keeps_prismatic_family(self):
        wall = cad.Solid.make_cylinder(6., 10.)
        passage = cad.Solid.make_cylinder(1.7, 10., cad.Plane((2., 0., 0.)))
        body = wall.cut(passage)
        self.assertEqual(end_plane_stock_mode(body), MOVE_PRISMATIC_ENDS)
        result, owners = review_mixed_end_motions(body, [
            move(_end(body, 0), rotate=(0., 8., 0.), pivot=(0., 0., 10.)),
        ])
        self.assertEqual(owners, (0,))
        self.assertEqual(len(end_faces(result)[1].inner_wires()), 1)
        self.assertFalse(result.is_inside((2., 0., 5.)))
        self.assertTrue(result.is_inside((0., 0., 5.)))


class MixedEndHistoryTest(unittest.TestCase):
    def test_group_recipe_replays_exact_names_and_rejects_an_older_archive(self):
        source = _frozen(*_model())
        base = FeatureGraph([source])
        original = base.latest_solid
        names = base.body_names[source.id]
        rows = [record(original, source.id, names, FaceMotion((m.index,), m.translation, m.rotation, m.pivot))
                for m in _motions(original)]
        feature = Feature.create('Mixed end groups', 'move_planar_faces',
                                 {MOVE_FACE_GROUPS: rows, MOVE_MIXED_ENDS: True}, source.id)
        graph = base.inserting(1, [feature])
        self.assertEqual(graph.body_names[feature.id], names)
        self.assertTrue(graph.latest_solid.solids()[2].is_same(original.solids()[2]))
        self.assertNotEqual(graph.latest_solid.volume, original.volume)
        bad_rows = [*rows[:2], {**rows[1], 'translation': [0., 0., -9.]}]
        invalid = Feature.create('Conflicting groups', 'move_planar_faces',
                                 {MOVE_FACE_GROUPS: bad_rows, MOVE_MIXED_ENDS: True}, source.id)
        with self.assertRaisesRegex(RebuildError, 'two move groups'):
            base.inserting(1, [invalid])
        with TemporaryDirectory() as work:
            path = Path(work, 'Mixed end groups.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assertEqual(opened.body_names[feature.id], names)
            with ZipFile(path) as old:
                entries = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_MIXED_ENDS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': MOVE_MIXED_ENDS_ARCHIVE-1})
            with ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'mixed end move archive version'):
                load_snapshot(path, include_feature_graph=True)


class MixedEndViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_review_labels_stock_families_then_applies_all_groups_with_one_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        source = _frozen(*_model())
        graph = FeatureGraph([source])
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.prismatic_ends.setChecked(True)
        dialog.end_stock.setCurrentIndex(dialog.end_stock.findData(MOVE_MIXED_ENDS))
        for index, degrees in ((0, 8.), (1, 7.)):
            if index:
                dialog.add_set()
            face = _end(dialog.source, index)
            with patch.object(manager, '_get_face_under_mouse', return_value=(face, None)):
                dialog.scene_click()
            dialog.motion['rotation'][1].setValue(degrees)
            dialog.motion['translation'][2].setValue(2.)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog._mixed_end_labels(), {0: 'Uniform extrusion', 1: 'Complete round stock'})
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(len(dialog.parameters()[MOVE_FACE_GROUPS]), 2)
        self.assertIs(dialog.parameters()[MOVE_MIXED_ENDS], True)
        dialog.ok.click()
        result = manager.parametric_graph
        self.assertEqual(len(result.features), 2)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = owner.open_face_edit('move_planar_faces', editing=result.features[-1])
        self.addCleanup(dispose_viewport_test_widget, reopened)
        self.assertEqual(reopened.end_stock.currentData(), MOVE_MIXED_ENDS)
        self.assertTrue(reopened.ok.isEnabled(), reopened.message.text())
        reopened.reject()
        self.assertIs(manager.parametric_graph, result)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
