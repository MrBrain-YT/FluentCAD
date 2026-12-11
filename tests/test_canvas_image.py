"""Embedded image underlays calibrate real geometry but never enter model history."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
import numpy as np
from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
from vtkmodules.vtkRenderingCore import vtkRenderer

from UI.main.canvas_image import ACTOR_NAME, CanvasController, CanvasDialog
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.canvas_image import CanvasImage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.snapshot import load_slicer_snapshot, load_snapshot, save_snapshot
from UI.model.viewport_actor_mirror import ViewportActorMirror


class CanvasImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / 'Drawing.png'
        pixels = Image.new('RGB', (128, 80), (230, 35, 20))
        pixels.paste((20, 45, 230), (0, 40, 128, 80))
        pixels.save(self.source)

    def test_source_is_embedded_and_preserves_visibility_without_solid_or_timeline(self):
        image = replace(CanvasImage.from_path(self.source), visible=False, opacity=.33, x_mm=8)
        self.assertEqual(image.calibrated_width((0, 0), (64, 0), 20), 40)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            image.calibrated_width((1, 2), (1, 2), 40)
        target = self.directory / 'Canvas-only.fcad'
        save_snapshot(target, None, [], [], canvas_image=image)
        self.source.unlink()
        solid, undo, redo, graph, loaded = load_snapshot(target, include_feature_graph=True,
                                                         include_canvas_image=True)
        self.assertEqual((solid, undo, redo, graph), (None, [], [], None))
        self.assertEqual(loaded, image)

    def test_snapshot_versions_and_mixed_solid_mesh_canvas_roundtrip(self):
        points = np.array([[20, 0, 0], [22, 0, 0], [20, 1, 0]], dtype='<f8')
        faces = np.array([[0, 1, 2]], dtype='<u4')
        mesh = MeshBody('a' * 32, 'Scan', TriangleGeometry(points.tobytes(), faces.tobytes()), False)
        image = replace(CanvasImage.from_path(self.source), opacity=.41)
        solid = cad.Box(2, 3, 4)
        path = self.directory / 'mixed.fcad'
        for version, values in (
            (1, {}),
            (2, {'meshes': (mesh,)}),
            (3, {'meshes': (mesh,), 'canvas_image': image}),
        ):
            with self.subTest(version=version):
                save_snapshot(path, solid, [], [], **values)
                with ZipFile(path) as source:
                    manifest = json.loads(source.read('manifest.json'))
                    self.assertEqual(manifest['version'], version)
                    mesh_entries = [name for name in source.namelist() if name.startswith('meshes/')]
                    self.assertEqual(len(mesh_entries), int('meshes' in values))
                unchanged_api = load_snapshot(path, include_meshes=True)
                self.assertEqual(len(unchanged_api), 4)
                self.assertEqual(unchanged_api[-1], values.get('meshes', ()))
                state = LayoutManager.document_state_from_snapshot(load_snapshot(
                    path, include_planes=True, include_timeline=True, include_feature_graph=True,
                    include_graph_history=True, include_visibility=True, include_units=True,
                    include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True))
                self.assertAlmostEqual(state['current'].volume, solid.volume)
                self.assertEqual(state['meshes'], values.get('meshes', ()))
                self.assertEqual(state['canvas_image'], values.get('canvas_image'))
                self.assertAlmostEqual(load_slicer_snapshot(path, include_appearance=False)[0].volume, solid.volume)

        # A version-2 reader must not accept a canvas revision as a mesh-only file.
        downgraded = self.directory / 'inconsistent-version.fcad'
        with ZipFile(path) as source, ZipFile(downgraded, 'w') as target:
            for entry in source.namelist():
                if entry == 'manifest.json':
                    target.writestr(entry, json.dumps({**manifest, 'version': 2}))
                else:
                    target.writestr(entry, source.read(entry))
        with self.assertRaisesRegex(ValueError, 'canvas data version'):
            load_snapshot(downgraded, include_meshes=True, include_canvas_image=True)

    def test_resource_limits_and_invalid_snapshot_image_are_rejected(self):
        bad = self.directory / 'bad.png'
        bad.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>')
        with self.assertRaises(ValueError):
            CanvasImage.from_path(bad)
        bad_data = CanvasImage.from_path(self.source).serialize()
        with self.assertRaises(ValueError):
            CanvasImage.load(dict(bad_data, pixel_size=[100, 80]))
        with self.assertRaises(ValueError):
            CanvasImage.load(dict(bad_data, png='not base64'))
        with self.assertRaises(ValueError):
            CanvasImage.load(dict(bad_data, anchor=['origin', 'custom']))

    def test_file_action_dialog_calibrates_and_keeps_scene_out_of_history(self):
        plotter = pv.Plotter(off_screen=True, window_size=(420, 360))
        self.addCleanup(plotter.close)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        manager = ActionManager(plotter)
        datum = Feature.create('Side image mount', 'datum_plane', {'origin': [40, 50, 60], 'normal': [1, 0, 0],
                                                                 'x_dir': [0, 1, 0]})
        rectangle = Feature.create('Old sketch', 'rectangle_sketch', {'width': 12, 'height': 7}, datum.id)
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [2, 1], 'radius': 5},
        ]}, datum.id)
        graph = FeatureGraph([datum, rectangle, sketch])
        image = CanvasImage.from_path(self.source)
        for planar in (rectangle, sketch):
            placed = replace(image, anchor=('feature', planar.id))
            self.assertEqual(placed.plane(graph).origin, (40, 50, 60))
        manager.install_parametric_graph(graph)
        owner = SimpleNamespace(plotter=plotter, window=window, action_manager=manager, documents=Mock(),
                                model_browser=Mock(selected_object_keys=lambda: [('datum', datum.id)]))
        canvas = CanvasController(owner)
        errors = []

        def configure():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, CanvasDialog)
                self.assertEqual(tuple(dialog.anchor.currentData()), ('feature', datum.id))
                rect = dialog.preview.image_rect()
                for fraction in (.25, .75):
                    hit = QtCore.QPoint(round(rect.x() + rect.width() * fraction), round(rect.center().y()))
                    QtTest.QTest.mouseClick(dialog.preview, QtCore.Qt.LeftButton, pos=hit)
                self.assertEqual(len(dialog.preview.points), 2)
                dialog.distance.setValue(30)
                dialog.calibrate.click()
                expected = dialog.image.calibrated_width(*dialog.preview.points, 30)
                self.assertAlmostEqual(dialog.width.value(), expected, places=5)
                self.assertAlmostEqual(dialog.width.value(), 60, delta=1)
                dialog.x.setValue(4)
                dialog.y.setValue(5)
                dialog.opacity.setValue(38)
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')), \
                patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtCore.QTimer.singleShot(0, configure)
            canvas.insert()
            if errors:
                raise errors[0]
            warning.assert_not_called()
        image = canvas.image
        actor = plotter.actors[ACTOR_NAME]
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), .38)
        self.assertAlmostEqual(canvas._mesh.bounds.x_min, 40, places=3)
        self.assertAlmostEqual(canvas._mesh.bounds.y_min, 54)
        self.assertAlmostEqual(canvas._mesh.bounds.z_min, 65)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(manager.graph_undo, [])
        self.assertIsNone(manager.current_part)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'restored.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph, canvas_image=image)
            data = load_snapshot(path, include_planes=True, include_timeline=True, include_feature_graph=True,
                                 include_graph_history=True, include_visibility=True, include_units=True,
                                 include_sketch_draft=True, include_view=True, include_meshes=True, include_canvas_image=True)
        state = LayoutManager.document_state_from_snapshot(data)
        self.assertEqual(state['canvas_image'], image)
        canvas.restore(None)
        self.assertNotIn(ACTOR_NAME, plotter.actors)
        canvas.restore(state['canvas_image'])
        self.assertIn(ACTOR_NAME, plotter.actors)
        canvas.restore(replace(image, visible=False))
        self.assertFalse(plotter.actors[ACTOR_NAME].GetVisibility())
        canvas.restore(image)
        manager.install_parametric_graph(graph.with_suppression([datum.id], True), allow_empty=True)
        canvas.refresh()
        self.assertFalse(plotter.actors[ACTOR_NAME].GetVisibility())
        manager.install_parametric_graph(graph, allow_empty=True)
        canvas.refresh()
        self.assertTrue(plotter.actors[ACTOR_NAME].GetVisibility())

    def test_rendering_mirroring_orientation_and_texture_reuse(self):
        plotter = pv.Plotter(off_screen=True, window_size=(320, 260))
        self.addCleanup(plotter.close)
        plotter.set_background('white')
        owner = SimpleNamespace(plotter=plotter, action_manager=SimpleNamespace(parametric_graph=None))
        controller = CanvasController(owner)
        item = replace(CanvasImage.from_path(self.source), width_mm=64, opacity=1)
        controller.restore(item, render=False)
        plotter.camera.position = (32, 20, 80)
        plotter.camera.focal_point = (32, 20, 0)
        plotter.camera.up = (0, 1, 0)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 28
        plotter.renderer.ResetCameraClippingRange(controller._mesh.bounds)
        plotter.show(auto_close=False)
        rgb = plotter.screenshot(return_img=True)
        self.assertGreater(rgb[80, 160, 0], 150)
        self.assertLess(rgb[80, 160, 2], 90)
        self.assertGreater(rgb[180, 160, 2], 150)
        self.assertLess(rgb[180, 160, 0], 90)
        actor = plotter.actors[ACTOR_NAME]
        texture = actor.GetTexture()
        secondary = ViewportActorMirror(vtkRenderer())
        secondary.sync(plotter.actors)
        self.assertEqual(secondary.actor(ACTOR_NAME).GetTexture(), texture)
        self.assertFalse(secondary.actor(ACTOR_NAME).GetPickable())
        controller.restore(replace(item, opacity=.2, x_mm=1), render=False)
        self.assertIs(plotter.actors[ACTOR_NAME], actor)
        self.assertEqual(actor.GetTexture(), texture)
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), .2)
