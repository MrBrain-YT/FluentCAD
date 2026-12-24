"""Inclined cap motion preserves the exact extrusion footprint and through holes."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS, MOVE_FACE_GROUPS_VERSION
from UI.model.move_prismatic_ends import (
    MOVE_PRISMATIC_ENDS, MOVE_PRISMATIC_ENDS_ARCHIVE, PrismaticEndMotion, review_prismatic_end_motions,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


def pierced_stock():
    solid = cad.Solid.make_box(16., 12., 10.)
    hole = cad.Solid.make_cylinder(1.7, 10., cad.Plane((4., 5., 0.)))
    return solid.cut(hole)


def cap_index(shape, sense):
    indices = [i for i, face in enumerate(shape.faces())
               if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z * sense > 1.-1.e-9]
    index, = indices
    return index


def end_faces(shape):
    return sorted((face for face in shape.faces()
                   if face.geom_type == cad.GeomType.PLANE and abs(face.normal_at().Z) > .5),
                  key=lambda face: face.normal_at().Z)


def move(index, *, translate=(0., 0., 0.), rotate=(0., 0., 0.), pivot=(0., 0., 0.)):
    return PrismaticEndMotion(index, translate, rotate, pivot)


class PrismaticEndGeometryTest(unittest.TestCase):
    def test_two_independent_inclined_ends_retain_exact_perimeter_volume_and_bore(self):
        body = pierced_stock()
        high, low = (cap_index(body, sense) for sense in (1, -1))
        motions = (move(high, translate=(0., 0., 2.), rotate=(0., 8., 0.), pivot=(8., 6., 10.)),
                   move(low, translate=(0., 0., 1.), rotate=(-5., 0., 0.), pivot=(8., 6., 0.)))
        area = 16. * 12. - math.pi * 1.7**2
        x = (16.*12.*8. - math.pi*1.7**2*4.) / area
        y = (16.*12.*6. - math.pi*1.7**2*5.) / area
        height = 11. - math.tan(math.radians(8.))*(x-8.) + math.tan(math.radians(5.))*(y-6.)
        for order in (motions, motions[::-1]):
            moved, owners = review_prismatic_end_motions(body, order)
            self.assertEqual(owners, (0,))
            self.assertTrue(moved.is_valid)
            self.assertEqual(len(moved.faces()), len(body.faces()))
            self.assertAlmostEqual(moved.volume, area * height, places=6)
            bottom, top = end_faces(moved)
            self.assertAlmostEqual(bottom.normal_at().Z, -math.cos(math.radians(5.)), places=9)
            self.assertAlmostEqual(top.normal_at().Z, math.cos(math.radians(8.)), places=9)
            for cap in (bottom, top):
                hole, = cap.inner_wires()
                ellipse, = hole.edges()
                self.assertEqual(ellipse.geom_type, cad.GeomType.ELLIPSE)
                self.assertAlmostEqual(cap.area * abs(cap.normal_at().Z), area, places=7)
            native_bore, = [face for face in moved.faces() if face.geom_type == cad.GeomType.CYLINDER]
            self.assertEqual(native_bore.geom_type, cad.GeomType.CYLINDER)
        self.assertAlmostEqual(body.volume, area*10., places=6)

    def test_single_inclined_round_cap_keeps_opposite_disk_and_untouched_body(self):
        cylinder = cad.Solid.make_cylinder(5., 8.)
        sibling = cad.Solid.make_sphere(2., cad.Plane((24., 0., 2.)))
        model = cad.Part([cylinder, sibling])
        target = cap_index(model, 1)
        moved, owners = review_prismatic_end_motions(model, [move(target, translate=(0., 0., 2.),
                                                                 rotate=(0., 12., 0.), pivot=(0., 0., 8.))])
        self.assertEqual(owners, (0,))
        self.assertTrue(moved.solids()[1].is_same(sibling))
        round_stock = moved.solids()[0]
        self.assertAlmostEqual(round_stock.volume, math.pi*25.*10., places=6)
        bottom, top = end_faces(round_stock)
        np.testing.assert_allclose(tuple(bottom.center(cad.CenterOf.MASS)), (0., 0., 0.), atol=1e-8)
        self.assertAlmostEqual(bottom.area, math.pi*25.)
        self.assertEqual(top.edges()[0].geom_type, cad.GeomType.ELLIPSE)
        self.assertAlmostEqual(top.normal_at().Z, math.cos(math.radians(12.)), places=9)

    def test_caps_must_remain_ordered_over_the_whole_footprint(self):
        body = pierced_stock()
        high, low = (cap_index(body, sense) for sense in (1, -1))
        for motions, message in (
                ((move(high, translate=(0., 0., -9.), rotate=(0., 15., 0.), pivot=(8., 6., 10.)),), 'cross or touch'),
                ((move(high, rotate=(0., 180., 0.)),), 'turn inward'),
                ((move(high, translate=(3., 0., 0.)),), 'support plane unchanged'),
                ((move(high, translate=(0., 0., 1.)), move(high, translate=(0., 0., 2.))), 'distinct planar'),
                ((move(low, translate=(0., 0., 11.)), move(high, translate=(0., 0., 0.1))), 'cross or touch'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_prismatic_end_motions(body, motions)
        self.assertEqual(len(body.faces()), 7)

    def test_group_recipe_replays_angle_and_keeps_versioned_original_support_witnesses(self):
        source = _frozen(pierced_stock())
        base = FeatureGraph([source], {'tilt': '8 deg'})
        shape = base.latest_solid
        top, bottom = (cap_index(shape, sense) for sense in (1, -1))
        names = base.body_names[source.id]
        rows = [record(shape, source.id, names, motion) for motion in (
            FaceMotion((top,), (0., 0., 2.), (0., 'tilt', 0.), (8., 6., 10.)),
            FaceMotion((bottom,), (0., 0., 1.), (-5., 0., 0.), (8., 6., 0.)),
        )]
        step = Feature.create('Inclined ends', 'move_planar_faces', {
            MOVE_FACE_GROUPS: rows, MOVE_PRISMATIC_ENDS: True}, source.id)
        candidate = base.inserting(1, [step])
        self.assertEqual(candidate.body_names[step.id], names)
        self.assertEqual(candidate.reviewed_touched[step.id], names)
        self.assertAlmostEqual(end_faces(candidate.latest_solid)[1].normal_at().Z, math.cos(math.radians(8.)))
        candidate.set_parameters({'tilt': '19 deg'})
        self.assertAlmostEqual(end_faces(candidate.latest_solid)[1].normal_at().Z, math.cos(math.radians(19.)))
        bad = {**rows[0], 'target_faces': [{**rows[0]['target_faces'][0], 'track_survivors': True}]}
        with self.assertRaisesRegex(RebuildError, 'pinned body-local'):
            base.inserting(1, [Feature.create('Unpinned caps', 'move_planar_faces',
                                             {MOVE_FACE_GROUPS: [bad, rows[1]], MOVE_PRISMATIC_ENDS: True}, source.id)])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Moved ends.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), candidate.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_PRISMATIC_ENDS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': MOVE_FACE_GROUPS_VERSION})
            with ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'prismatic end move archive version'):
                load_snapshot(path, include_feature_graph=True)


class PrismaticEndViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_face_tool_tilts_exact_end_previews_and_restores_mode_on_reopen(self):
        owner, manager = self.owner, self.owner.action_manager
        root = _frozen(pierced_stock())
        graph = FeatureGraph([root], {'inclination': '10 deg'})
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.axial_caps.setChecked(True)
        dialog.prismatic_ends.setChecked(True)
        self.assertFalse(dialog.axial_caps.isChecked())
        top = cap_index(manager.current_part, 1)
        with patch.object(manager, '_get_face_under_mouse', return_value=(top, None)):
            dialog.scene_click()
        self.assertTrue(dialog.motion['rotation'][1].apply_input('inclination'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(dialog.parameters()[MOVE_PRISMATIC_ENDS], True)
        self.assertAlmostEqual(end_faces(dialog.result_shape)[1].normal_at().Z, math.cos(math.radians(10.)))
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        applied = manager.parametric_graph
        self.assertEqual(applied.features[-1].kind, 'move_planar_faces')
        change = owner.open_face_edit('move_planar_faces', editing=applied.features[-1])
        self.addCleanup(dispose_viewport_test_widget, change)
        self.assertTrue(change.prismatic_ends.isChecked())
        self.assertEqual(change.motion['rotation'][1].stored_expression(), 'inclination')
        self.assertTrue(change.ok.isEnabled(), change.message.text())
        change.reject()
        self.assertIs(manager.parametric_graph, applied)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
