"""Exact planar Offset Surface, its Browser/timeline lifecycle and v5 archives."""
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
import zipfile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.offset_surface_dialog import OffsetSurfaceDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.timeline_preview import TimelinePreview
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.direct_model_cut import analyze_direct_model_cut
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody, planar_face_reference, planar_offset


def _box():
    return Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})


def _top(graph):
    return next(i for i, face in enumerate(graph.latest_solid.faces()) if face.normal_at().Z > .9)


def _surface(graph, delta):
    source_id, reference = planar_face_reference(graph, _top(graph))
    return Feature.create('Skin', 'offset_surface', {'face': reference, 'distance': delta}, source_id)


class OffsetSurfaceModelTest(unittest.TestCase):
    def test_exact_signed_planar_offset_retains_trimmed_hole_and_rejects_curved_face(self):
        face = cad.Face(cad.Wire.make_circle(5), [cad.Wire.make_circle(1)])
        self.assertAlmostEqual(face.area, 24. * math.pi)
        for distance in (-4.5, 0., 9.25):
            with self.subTest(distance=distance):
                skin = planar_offset(face, distance).face
                self.assertIsNot(skin, face)
                self.assertEqual(len(skin.wires()), 2)
                self.assertEqual(skin.solids(), [])
                self.assertAlmostEqual(skin.area, face.area)
                self.assertAlmostEqual(skin.center().Z, distance)
                self.assertAlmostEqual(skin.distance_to(cad.Vertex(0, 0, distance)), 1.)
        self.assertEqual(face.center().Z, 0.)
        cylindrical = next(item for item in cad.Cylinder(5, 6).faces() if item.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar'):
            planar_offset(cylindrical, 1.)

    def test_associativity_parameters_suppression_and_source_identity(self):
        box = _box()
        graph = FeatureGraph([box], {'d': '4'})
        first = _surface(graph, 'd')
        second = Feature.create('Next skin', 'offset_surface', {'distance': -2}, first.id)
        derived = graph.inserting(1, [first, second])
        self.assertIs(derived.latest_solid, graph.latest_solid)
        self.assertEqual(derived.latest_solid_id, box.id)
        self.assertAlmostEqual(derived.results[second.id].face.center().Z, 5.)
        derived.set_parameters({'d': '8'})
        self.assertAlmostEqual(derived.results[second.id].face.center().Z, 9.)

        suppressed = derived.with_suppression([first.id], True)
        self.assertIn(first.id, suppressed.blocked)
        self.assertIn(second.id, suppressed.blocked)
        self.assertEqual(suppressed.surface_body_steps(), ())
        self.assertEqual(suppressed.latest_solid_id, box.id)
        with self.assertRaisesRegex(ValueError, 'surface bodies'):
            analyze_direct_model_cut(derived, box.id)
        bad = replace(first, parameters={**first.parameters, 'face': {**first.parameters['face'], 'body_id': 'wrong'}})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            derived.replacing(bad)
        self.assertAlmostEqual(derived.results[second.id].face.center().Z, 9.)

    def test_version_five_roundtrip_with_components_mesh_and_surface_only_in_redo(self):
        box = _box()
        part = Feature.create('Case', 'component_create', new_component_parameters('Case'))
        original = FeatureGraph([box, part])
        skin = _surface(original, -2.)
        derived = original.inserting(2, [skin])
        mesh = MeshBody(uuid4().hex, 'Sample', TriangleGeometry(
            np.asarray([(0, 1, 2), (3, 1, 2), (0, 4, 2)], dtype='<f8').tobytes(),
            np.asarray([(0, 1, 2)], dtype='<u4').tobytes()))
        with tempfile.TemporaryDirectory() as temporary:
            filename = Path(temporary) / 'mesh-and-skin.fcad'
            save_snapshot(filename, derived.latest_solid, [], [], feature_graph=derived, meshes=(mesh,),
                          view={'hidden_surface_bodies': [skin.id]})
            with zipfile.ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 5)
            solid, _, _, rebuilt, view, meshes = load_snapshot(filename, include_feature_graph=True,
                                                               include_view=True, include_meshes=True)
            self.assertAlmostEqual(solid.volume, 480.)
            self.assertEqual(meshes, (mesh,))
            self.assertEqual(view['hidden_surface_bodies'], [skin.id])
            self.assertIsInstance(rebuilt.results[skin.id], SurfaceBody)
            self.assertAlmostEqual(rebuilt.results[skin.id].face.center().Z, 1.)
            self.assertIn(part.id, component_projection(rebuilt)[0])

            save_snapshot(filename, original.latest_solid, [], [], feature_graph=original,
                          graph_history={'undo': [], 'redo': [derived.to_data()]})
            with zipfile.ZipFile(filename) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 5)
            _, _, _, reopened, history = load_snapshot(filename, include_feature_graph=True,
                                                        include_graph_history=True)
            self.assertNotIn(skin.id, reopened.results)
            self.assertEqual(history['redo'][0], derived.to_data())

    def test_snapshot_with_exact_surface_but_no_current_solid(self):
        box = _box()
        original = FeatureGraph([box])
        skin = _surface(original, 0.)
        name, = original.body_names[box.id]
        deleted = Feature.create('Remove stock', 'delete_body', {'body_id': name}, box.id)
        graph = original.inserting(1, [skin, deleted])
        self.assertIsNone(graph.latest_solid)
        self.assertIsInstance(graph.results[skin.id], SurfaceBody)
        with tempfile.TemporaryDirectory() as temporary:
            filename = Path(temporary) / 'surface-only.fcad'
            save_snapshot(filename, None, [], [], feature_graph=graph)
            current, _, _, reopened = load_snapshot(filename, include_feature_graph=True)
        self.assertIsNone(current)
        self.assertIsNone(reopened.latest_solid)
        self.assertAlmostEqual(reopened.results[skin.id].face.area, 80.)


class OffsetSurfaceRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_solid_pick_browser_surface_offset_marker_and_undo_redo(self):
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        owner.surface_body_scene = scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)
        browser.surface_body_visibility_requested.connect(owner.set_surface_body_visibility)
        box = _box()
        graph = FeatureGraph([box])
        manager.install_parametric_graph(graph)
        manager.document_units = 'cm'
        browser.refresh(manager)
        manager.timeline_callback = owner.sync_surface_bodies
        source_actor = plotter.actors['main_part']
        source = manager.current_part
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 0.)
        plotter.camera.SetPosition(0., 0., 15.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(8.)
        plotter.reset_camera_clipping_range()
        plotter.render()
        renderer = plotter.renderer
        renderer.SetWorldPoint(0., 0., 3., 1.)
        renderer.WorldToDisplay()
        xy = tuple(map(round, renderer.GetDisplayPoint()[:2]))
        plotter.iren.interactor.SetEventPosition(*xy)
        manager._on_click()
        self.assertEqual(manager.selected_face_id, _top(graph))

        def distance(value):
            def set_distance(dialog):
                before = manager.parametric_graph
                dialog.distance.setText(value)
                dialog.preview_button.click()
                name, = (name for name in plotter.actors if name.startswith('signed-surface-preview-'))
                actor = plotter.actors[name]
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
                self.assertIs(manager.parametric_graph, before)
                self.assertIs(plotter.actors['main_part'], source_actor)
                reviewed = actor.GetBounds()
                dialog.distance.setText('bad +')
                self.assertNotIn(name, plotter.actors)
                self.assertFalse(dialog.preview_button.isChecked())
                dialog.preview_button.click()
                self.assertFalse(dialog.preview_button.isChecked())
                self.assertNotIn(name, plotter.actors)
                dialog.distance.setText(value)
                dialog.preview_button.click()
                np.testing.assert_allclose(plotter.actors[name].GetBounds(), reviewed)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                self.assertNotIn(name, plotter.actors)
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return set_distance

        menu = QtWidgets.QMenu(owner.window)
        owner.command_actions, owner.global_actions = {}, []
        owner.add_menu_commands(menu, [('offset_surface', 'Offset Surface', owner.open_offset_surface)])
        with patch.object(OffsetSurfaceDialog, 'exec', distance('0.4')):
            owner.command_actions['offset_surface'].trigger()
        skin, = scene.rows
        identity = skin[0]
        actor = scene.actors[identity]
        self.assertFalse(actor.GetPickable())
        np.testing.assert_allclose(actor.GetBounds(), (-5., 5., -4., 4., 7., 7.))
        self.assertIs(plotter.actors['main_part'], source_actor)
        self.assertIs(manager.current_part, source)
        self.assertEqual(len(manager.graph_undo), 1)

        row = browser.groups['Surface Bodies'].child(0)
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(actor.GetVisibility())
        self.assertIn(identity, scene.hidden)
        contextual = browser._object_menu(row)
        try:
            with patch.object(OffsetSurfaceDialog, 'exec', distance('-0.2')):
                next(action for action in contextual.actions() if action.text() == 'Offset Surface…').trigger()
        finally:
            contextual.deleteLater()
        second, = (key for key in scene.actors if key != identity)
        np.testing.assert_allclose(scene.actors[second].GetBounds(), (-5., 5., -4., 4., 5., 5.))
        original_surface = scene.actors[second]
        preview = TimelinePreview(manager, surfaces=scene)
        preview.show(1)
        self.assertFalse(original_surface.GetVisibility())
        preview.show(3)
        self.assertTrue(original_surface.GetVisibility())
        self.assertIs(scene.actors[second], original_surface)
        preview.close()
        self.assertFalse(scene.actors[identity].GetVisibility())

        self.assertTrue(manager.undo_solid())
        self.assertNotIn(second, scene.actors)
        self.assertIs(plotter.actors['main_part'], source_actor)
        self.assertTrue(manager.redo_solid())
        self.assertIn(second, scene.actors)
        self.assertIs(manager.current_part, source)

        row = browser.groups['Surface Bodies'].child(0)
        with patch.object(OffsetSurfaceDialog, 'exec', distance('0.6')):
            browser.itemDoubleClicked.emit(row, 0)
        self.assertAlmostEqual(manager.parametric_graph.results[identity].face.center().Z, 9.)
        self.assertAlmostEqual(manager.parametric_graph.results[second].face.center().Z, 7.)
        self.assertIs(source_actor, plotter.actors['main_part'])


if __name__ == '__main__':
    unittest.main()
