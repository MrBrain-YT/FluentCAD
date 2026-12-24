"""Rebind a named sketch to a persistent earlier body face with one transaction."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints  # Installs the application path.

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_plane_preview import SketchPlanePreview
from UI.model.sketch_redefine_plane import compatible_redefine_face_supports, redefine_sketch_plane_from_face
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(stock_type='box'):
    datum = Feature.create('Original sketch datum', 'datum_plane', {'origin': [0., 0., -3.]})
    later_stock = Feature.create('Separate later stock', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
    dimensions = [12., 10., 'stock_height'] if stock_type == 'box' else [6., 'stock_height']
    stock = Feature.create('Source stock', 'primitive', {'type': stock_type, 'dimensions': dimensions})
    sketch = Feature.create('Named closed profile', 'planar_sketch', {
        'points': {'a': [0., 0.], 'b': [2., 0.], 'c': [2., 3.], 'd': [0., 3.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
        'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [0., 0.]}],
    }, datum.id)
    variables = {'stock_height': 5., 'rise': 2.}
    partial = FeatureGraph([stock, datum, sketch], variables)
    profile = partial.results[sketch.id]
    consumer = Feature.create('Driven extrusion', 'extrude', {
        'profile_key': profile.profile_keys[0], 'profile_index': 0, 'profile_count': 1,
        'profile_witness': sketch_profile_witness(profile, 0), 'distance': 'rise',
    }, sketch.id)
    full = FeatureGraph([stock, datum, sketch, consumer, later_stock], variables)
    return full, stock, sketch, consumer, later_stock


def planar_face(graph, source, direction):
    return next(i for i, face in enumerate(graph.results[source.id].faces())
                if face.geom_type == cad.GeomType.PLANE and face.normal_at().dot(cad.Vector(direction)) > .9999)


class EarlierFaceRedefinitionTest(unittest.TestCase):
    def test_pins_earlier_top_face_without_moving_unrelated_features_and_replays(self):
        graph, stock, sketch, extrude, later = fixture()
        choose = planar_face(graph, stock, (0., 0., 1.))
        choices = compatible_redefine_face_supports(graph, sketch.id)
        self.assertEqual([(item.source_id, item.index, item.rotation) for item in choices], [(stock.id, choose, 0.)])
        self.assertEqual(graph.latest_solid_id, later.id)
        before = graph.to_data()
        plan = redefine_sketch_plane_from_face(graph, sketch.id, stock.id, choose)
        rebuilt = plan.graph
        support = rebuilt.feature_step(rebuilt.feature_step(sketch.id).input_id)
        self.assertEqual(support.kind, 'datum_plane')
        self.assertEqual(support.input_id, stock.id)
        self.assertEqual(tuple(step.id for step in rebuilt.features if step.id != support.id),
                         tuple(step.id for step in graph.features))
        self.assertEqual(rebuilt.features[2].id, support.id)
        ref = support.parameters['face']
        self.assertEqual(ref['version'], 3)
        self.assertTrue(ref['body_frame'])
        self.assertFalse(ref['track_survivors'])
        self.assertEqual(resolve_reference(ref, rebuilt.results[stock.id], stock.id,
                                           body_names=rebuilt.body_names[stock.id]), choose)
        self.assertEqual(plan.support_face.key, choices[0].key)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(rebuilt.feature_step(sketch.id).parameters, sketch.parameters)
        self.assertEqual(rebuilt.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertEqual(rebuilt.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertEqual(rebuilt.results[later.id].center(), graph.results[later.id].center())
        self.assertAlmostEqual(rebuilt.results[extrude.id].volume, graph.results[extrude.id].volume)
        self.assertAlmostEqual(rebuilt.results[extrude.id].center().Z, 3.5)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Earlier face support.fcad')
            save_snapshot(filename, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), rebuilt.to_data())
        opened.set_parameters({'stock_height': 7., 'rise': 3.})
        self.assertAlmostEqual(opened.results[sketch.id].plane.origin.Z, 3.5)
        self.assertAlmostEqual(opened.results[extrude.id].center().Z, 5.)
        self.assertAlmostEqual(opened.results[extrude.id].volume, 18.)

    def test_rotated_support_is_opt_in_and_rotates_downstream_solid_exactly(self):
        graph, stock, sketch, extrude, _ = fixture()
        choose = planar_face(graph, stock, (1., 0., 0.))
        self.assertNotIn(choose, {item.index for item in compatible_redefine_face_supports(graph, sketch.id)})
        self.assertIn(choose, {item.index for item in compatible_redefine_face_supports(
            graph, sketch.id, allow_reorient=True)})
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'allow rotated or tilted supports'):
            redefine_sketch_plane_from_face(graph, sketch.id, stock.id, choose)
        self.assertEqual(graph.to_data(), before)
        plan = redefine_sketch_plane_from_face(graph, sketch.id, stock.id, choose, allow_reorient=True)
        self.assertAlmostEqual(plan.tilt, 90.)
        face = graph.results[stock.id].faces()[choose]
        new_plane = plan.graph.results[sketch.id].plane
        before_center = graph.results[sketch.id].plane.to_local_coords(graph.results[extrude.id].center())
        new_center = new_plane.to_local_coords(plan.graph.results[extrude.id].center())
        self.assertAlmostEqual(new_plane.z_dir.dot(face.normal_at()), 1.)
        np.testing.assert_allclose(tuple(before_center), tuple(new_center), atol=1e-8)

    def test_later_curved_hidden_and_invalid_face_indices_fail_atomically(self):
        graph, source, sketch, _, late = fixture('cylinder')
        curved = next(i for i, face in enumerate(graph.results[source.id].faces())
                      if face.geom_type == cad.GeomType.CYLINDER)
        self.assertNotIn(curved, {item.index for item in compatible_redefine_face_supports(
            graph, sketch.id, allow_reorient=True)})
        before = graph.to_data()
        for source_id, index, error in (
                (late.id, 0, 'evaluated before this sketch'),
                (source.id, True, 'evaluated before this sketch'),
                (source.id, -1, 'evaluated before this sketch'),
                (source.id, curved, 'nondegenerate planar face')):
            with self.subTest(source_id=source_id, index=index), self.assertRaisesRegex(ValueError, error):
                redefine_sketch_plane_from_face(graph, sketch.id, source_id, index, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        suppressed = graph.with_suppression([source.id], True)
        self.assertEqual(compatible_redefine_face_supports(suppressed, sketch.id), ())

    def test_rejects_face_rebinding_if_an_unsupported_consumer_uses_the_sketch(self):
        graph, stock, sketch, extrude, _ = fixture()
        body_move = Feature.create('Unsupported shared consumer', 'move', {'translation': [4., 1., 0.]}, extrude.id)
        graph = FeatureGraph([*graph.features, body_move], graph.parameters, previous=graph)
        before = graph.to_data()
        choose = planar_face(graph, stock, (0., 0., 1.))
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane_from_face(graph, sketch.id, stock.id, choose)
        self.assertEqual(graph.to_data(), before)


class NativeEarlierFaceRedefinitionTest(unittest.TestCase):
    def test_dialog_previews_last_historical_face_outline_not_later_solid_and_cleans_up(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, _, _ = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        preview = SketchPlanePreview(plotter, graph, sketch.id)
        self.addCleanup(preview.close)
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=preview.show)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.use_face.isChecked())
        i = planar_face(graph, stock, (0., 0., 1.))
        key = f'face:{stock.id}:{i}'
        self.assertEqual(dialog.plane.count(), 2)
        self.assertIn('Source stock', dialog.plane.itemText(dialog.plane.findData(key)))
        dialog.plane.setCurrentIndex(dialog.plane.findData(key))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('Purple shows the source face', dialog.review_label.text())
        self.assertTrue(np.allclose(preview.pending[0].points[:, 2], 2.5))
        self.assertGreaterEqual(len(preview.actors), 5)
        face_actor = preview.actors[0]
        np.testing.assert_allclose(np.asarray(face_actor.GetBounds())[4:], (2.5, 2.5))
        self.assertFalse(face_actor.GetPickable())
        dialog.use_face.setChecked(False)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertFalse(preview.actors)
        dialog.reject()
        app.processEvents()
        self.assertFalse(preview.actors)

    def test_real_browser_route_commits_support_and_sketch_together_then_undoes_both(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, sketch, _, _ = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(560, 420))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        manager.timeline_callback = lambda: browser.refresh(manager)
        messages = []
        owner.report_status = messages.append
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(graph)
        before = manager.parametric_graph.to_data()
        menu = browser._object_menu(browser.object_rows[('sketch', sketch.id)])
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Redefine Sketch Plane…')
        observations = []

        def run(dialog, apply):
            def choose():
                dialog.use_face.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(
                    f'face:{stock.id}:{planar_face(graph, stock, (0., 0., 1.))}'))
                observations.append((dialog.confirm.isEnabled(), manager.parametric_graph.to_data()))
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                button = buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel)
                QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        action.trigger()
        self.assertEqual(observations[-1], (True, before))
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.graph_undo)
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        action.trigger()
        self.assertEqual(observations[-1], (True, before))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(len(manager.parametric_graph.features), len(graph.features) + 1)
        self.assertAlmostEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 2.5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 2.5)
