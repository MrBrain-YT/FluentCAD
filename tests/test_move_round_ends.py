"""Inclined cap movement on certified cones, tubes and spherical bands."""
import math
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.move_face_groups import FaceMotion
from UI.model.move_prismatic_ends import MOVE_PRISMATIC_ENDS
from UI.model.move_round_ends import MOVE_ROUND_ENDS, MOVE_ROUND_ENDS_ARCHIVE, review_round_end_motions
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot, save_snapshot
import test_fusion_fillet_flow as flow_fixture
from test_move_prismatic_ends import cap_index, end_faces, move
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record


class RoundEndMovementTest(unittest.TestCase):
    def test_two_inclined_ends_retain_bore_and_original_conical_radii(self):
        body = cad.Solid.make_cone(6., 4., 10.).cut(cad.Solid.make_cone(2., 1.5, 10.))
        low, high = (cap_index(body, sense) for sense in (-1, 1))
        moves = [move(low, translate=(0., 0., 1.), rotate=(-8., 0., 0.)),
                 move(high, translate=(0., 0., 2.), rotate=(0., 11., 0.), pivot=(0., 0., 10.))]
        moved, owners = review_round_end_motions(body, moves)
        reverse, reordered = review_round_end_motions(body, moves[::-1])
        self.assertEqual(owners, reordered)
        self.assertEqual(owners, (0,))
        self.assertAlmostEqual(moved.volume, reverse.volume, places=7)
        self.assertTrue(moved.is_valid)
        self.assertEqual(len(moved.faces()), 4)
        bottom, top = end_faces(moved)
        self.assertEqual([len(face.inner_wires()) for face in (bottom, top)], [1, 1])
        self.assertAlmostEqual(bottom.normal_at().Z, -math.cos(math.radians(8.)))
        self.assertAlmostEqual(top.normal_at().Z, math.cos(math.radians(11.)))
        native = [support_of(side) for side in moved.faces() if side.geom_type == cad.GeomType.CONE]
        radii = [sorted(s.radius(s.station(cad.Vector(0, 0, z))) for s in native) for z in (0., 10.)]
        np.testing.assert_allclose(radii, [(2., 6.), (1.5, 4.)], atol=1e-8)
        self.assertFalse(moved.is_inside((0., 0., 5.)))
        self.assertTrue(moved.is_inside((3., 0., 5.)))
        self.assertAlmostEqual(body.bounding_box().max.Z, 10.)

    def test_tilted_end_of_a_sphere_keeps_real_sphere_and_fixed_disk(self):
        body = cad.Solid.make_sphere(9., cad.Plane.XY, -30., 40.)
        low, high = (cap_index(body, sense) for sense in (-1, 1))
        anchor = 9. * math.sin(math.radians(40.))
        moved, _ = review_round_end_motions(body, [
            move(high, rotate=(0., 16., 0.), pivot=(0., 0., anchor))])
        bottom, top = end_faces(moved)
        self.assertAlmostEqual(bottom.center(cad.CenterOf.MASS).Z, body.faces()[low].center(cad.CenterOf.MASS).Z)
        self.assertAlmostEqual(bottom.area, body.faces()[low].area, places=8)
        self.assertAlmostEqual(top.normal_at().Z, math.cos(math.radians(16.)), places=9)
        curve, = top.edges()
        self.assertEqual(curve.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(curve.radius, math.sqrt(81. - (anchor * math.cos(math.radians(16.)))**2))
        surface, = [face for face in moved.faces() if face.geom_type == cad.GeomType.SPHERE]
        self.assertAlmostEqual(BRepAdaptor_Surface(surface.wrapped, True).Sphere().Radius(), 9.)

    def test_round_tilt_refuses_crossed_sections_apex_pole_and_partial_walls(self):
        cone = cad.Solid.make_cone(6., 4., 10.)
        high = cap_index(cone, 1)
        sphere = cad.Solid.make_sphere(9., cad.Plane.XY, -30., 40.)
        sector = cad.Solid.make_cylinder(4., 10., angle=180.)
        cases = [
            (cone, move(high, translate=(0., 0., -9.), rotate=(0., 30., 0.), pivot=(0., 0., 10.)), 'overlap'),
            (cone, move(high, translate=(0., 0., 21.)), 'pole, apex'),
            (sphere, move(cap_index(sphere, 1), translate=(0., 0., 6.)), 'does not intersect'),
            (sector, move(cap_index(sector, 1), translate=(0., 0., 2.)), 'unbroken round walls'),
        ]
        for stock, motion, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    review_round_end_motions(stock, [motion])

    def test_round_recipe_saves_distinct_version_and_rejects_mixed_modes(self):
        source = _frozen(cad.Solid.make_cone(6., 4., 10.))
        graph = FeatureGraph([source])
        top = cap_index(graph.latest_solid, 1)
        settings = record(graph.latest_solid, source.id, graph.body_names[source.id],
                          FaceMotion((top,), (0., 0., 1.), (0., 10., 0.), (0., 0., 10.)))
        step = Feature.create('Inclined conical end', 'move_planar_faces',
                               {**settings, MOVE_ROUND_ENDS: True}, source.id)
        result = graph.inserting(1, [step])
        self.assertAlmostEqual(end_faces(result.latest_solid)[1].normal_at().Z, math.cos(math.radians(10.)))
        with self.assertRaisesRegex(RebuildError, 'single mode'):
            graph.inserting(1, [Feature.create('Ambiguous round end', 'move_planar_faces',
                                               {**settings, MOVE_ROUND_ENDS: True, MOVE_PRISMATIC_ENDS: True}, source.id)])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Round end.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), result.to_data())
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_ROUND_ENDS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**manifest, 'version': 293})
            with ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'round end move archive version'):
                load_snapshot(path, include_feature_graph=True)


class RoundEndMovementViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_select_round_stock_and_reopen_exact_tilt_with_no_scratch_model_changes(self):
        owner, manager = self.owner, self.owner.action_manager
        root = _frozen(cad.Solid.make_cone(6., 4., 10.))
        graph = FeatureGraph([root])
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertFalse(dialog.form.isRowVisible(dialog.end_stock))
        dialog.prismatic_ends.setChecked(True)
        self.assertTrue(dialog.form.isRowVisible(dialog.end_stock))
        top = cap_index(manager.current_part, 1)
        with patch.object(manager, '_get_face_under_mouse', return_value=(top, None)):
            dialog.scene_click()
        dialog.motion['rotation'][1].setValue(12.)
        dialog.refresh()
        self.assertFalse(dialog.ok.isEnabled())
        dialog.end_stock.setCurrentIndex(dialog.end_stock.findData(MOVE_ROUND_ENDS))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertIs(dialog.parameters()[MOVE_ROUND_ENDS], True)
        dialog.ok.click()
        result = manager.parametric_graph
        change = owner.open_face_edit('move_planar_faces', editing=result.features[-1])
        self.addCleanup(dispose_viewport_test_widget, change)
        self.assertTrue(change.ok.isEnabled(), change.message.text())
        self.assertEqual(change.end_stock.currentData(), MOVE_ROUND_ENDS)
        self.assertAlmostEqual(end_faces(change.result_shape)[1].normal_at().Z, math.cos(math.radians(12.)))
        change.reject()
        self.assertIs(manager.parametric_graph, result)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
