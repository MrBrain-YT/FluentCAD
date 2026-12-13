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
        dialogs = []

        def configure():
            dialog = self.app.activeModalWidget()
            dialogs.append(dialog)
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
            for dialog in dialogs:
                QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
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

    def test_selected_planar_face_attachment_follows_body_and_requires_v42(self):
        from UI.model.canvas_image import canvas_on_face

        body = Feature.create('Bracket', 'primitive', {
            'type': 'box', 'dimensions': [8., 6., 4.], 'position': ['shift', 0., 0.],
        })
        graph = FeatureGraph([body], {'shift': 2.})
        shape = graph.results[body.id]
        top = max(range(len(shape.faces())), key=lambda index: shape.faces()[index].center().Z)
        image = CanvasImage.from_path(self.source)
        placed = canvas_on_face(image, graph, body.id, top)
        self.assertEqual(placed.anchor, ('face', body.id))
        self.assertAlmostEqual(placed.x_mm, -placed.width_mm / 2.)
        plane = placed.plane(graph)
        self.assertIsNotNone(plane)
        np.testing.assert_allclose(plane.normal, (0., 0., 1.))
        with tempfile.TemporaryDirectory() as folder:
            filename = Path(folder) / 'face-canvas.fcad'
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph, canvas_image=placed)
            result = load_snapshot(filename, include_feature_graph=True, include_canvas_image=True)
            reopened, canvas = result[-2:]
            self.assertEqual(canvas, placed)
            reread = canvas.plane(reopened)
            self.assertEqual(reread, plane)
            reopened.set_parameters({'shift': 7.})
            moved = canvas.plane(reopened)
            self.assertIsNotNone(moved)
            np.testing.assert_allclose(np.asarray(moved.origin) - plane.origin, (5., 0., 0.))
            self.assertIsNone(canvas.plane(reopened.with_suppression([body.id], True)))
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 42)
            manifest['version'] = 41
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'canvas face data version'):
                load_snapshot(filename, include_feature_graph=True, include_canvas_image=True)

        def reassign(dialog, anchor):
            dialog.anchor.setCurrentIndex(dialog.anchor.findData(anchor))
            return dialog.result_image()
        dialog = CanvasDialog(placed, [('XY', ('origin', 'XY')), ('Face', placed.anchor)], editing=True)
        def close_dialog():
            dialog.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        self.addCleanup(close_dialog)
        self.assertIsNotNone(reassign(dialog, placed.anchor).face_reference)
        self.assertIsNone(reassign(dialog, ('origin', 'XY')).face_reference)
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3., 6.]})
        curved = FeatureGraph([cylinder])
        side = next(i for i, face in enumerate(curved.latest_solid.faces())
                    if face.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar face'):
            canvas_on_face(image, curved, cylinder.id, side)

    def test_face_underlay_is_visible_above_opaque_solid_without_becoming_pickable(self):
        plotter = pv.Plotter(off_screen=True, window_size=(400, 360))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        solid = Feature.create('Opaque surface', 'primitive', {'type': 'box', 'dimensions': [10., 8., 4.]})
        graph = FeatureGraph([solid])
        manager.install_parametric_graph(graph)
        plotter.camera.position = (0., 0., 14.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 6.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        before = plotter.screenshot()
        top = max(range(len(graph.latest_solid.faces())), key=lambda index: graph.latest_solid.faces()[index].center().Z)
        from UI.model.canvas_image import canvas_on_face
        image = replace(CanvasImage.from_path(self.source), width_mm=5., opacity=1.)
        image = canvas_on_face(image, graph, solid.id, top)
        controller = CanvasController(SimpleNamespace(plotter=plotter, action_manager=manager))
        controller.restore(image)
        plotted = plotter.screenshot()
        self.assertGreater(np.count_nonzero(np.any(np.abs(plotted.astype(int) - before.astype(int)) > 40, axis=2)), 100)
        self.assertFalse(plotter.actors[ACTOR_NAME].GetPickable())
        self.assertGreater(controller._mesh.bounds.z_min, image.plane(graph).origin[2])
        self.assertFalse(controller.refresh())

    def test_viewport_calibration_cancels_or_rescales_anchored_image_without_touching_model(self):
        from UI.model.canvas_image import canvas_pixel_at, canvas_world_position

        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 500))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        datum = Feature.create('Tilted source', 'datum_plane', {'origin': [40, 50, 60],
                                                                'normal': [1, 0, 0], 'x_dir': [0, 1, 0]})
        graph = FeatureGraph([datum])
        manager.install_parametric_graph(graph, allow_empty=True)
        owner = SimpleNamespace(plotter=plotter, window=window, action_manager=manager, documents=Mock(),
                                report_status=Mock())
        canvas = CanvasController(owner)
        image = replace(CanvasImage.from_path(self.source), anchor=('feature', datum.id), width_mm=32.,
                        x_mm=4., y_mm=5.)
        canvas.restore(image, render=False)
        canvas.fit()
        plotter.enable_parallel_projection()
        plotter.show(auto_close=False)
        plane = image.plane(graph)
        camera = plotter.camera_position
        original_actors = tuple(plotter.actors)
        self.assertEqual(canvas_pixel_at(image, plane, canvas_world_position(image, plane, (0., 0.))), (0., 0.))

        def click(point):
            world = canvas_world_position(image, plane, point)
            plotter.renderer.SetWorldPoint(*world, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_click()

        def calibrate():
            self.assertTrue(canvas.calibrate_in_viewport())
            dialog = canvas.calibration
            self.assertTrue(manager.interaction_locked)
            click((200., 20.))
            self.assertFalse(dialog.points)
            click((27., 15.))
            self.assertEqual(len(dialog.points), 1)
            click((27., 15.))
            self.assertEqual(len(dialog.points), 1)
            click((91., 55.))
            self.assertEqual(len(dialog.points), 2)
            dialog.distance.setValue(50.)
            self.assertTrue(dialog.apply_button.isEnabled())
            self.assertIsNotNone(dialog.candidate)
            self.assertTrue(all(not actor.GetPickable() for actor in dialog.actors))
            self.assertIs(canvas.image, image)
            self.assertEqual(plotter.camera_position, camera)
            return dialog

        dialog = calibrate()
        dialog.reject()
        QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(canvas.image, image)
        self.assertEqual(tuple(plotter.actors), original_actors)
        dialog = calibrate()
        first, second = dialog.points.copy()
        expected = canvas_world_position(image, plane, first)
        dialog.apply_button.click()
        QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(canvas.calibration)
        self.assertEqual(manager.graph_undo, [])
        self.assertIs(manager.parametric_graph, graph)
        np.testing.assert_allclose(canvas_world_position(canvas.image, plane, first), expected)
        self.assertAlmostEqual(np.linalg.norm(canvas_world_position(canvas.image, plane, second) - expected), 50.)
        self.assertEqual(tuple(plotter.actors), original_actors)
        self.assertEqual(plotter.camera_position, camera)
        self.app.processEvents()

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

        controller.restore(replace(item, flip_vertical=True))
        self.assertIs(plotter.actors[ACTOR_NAME], actor)
        mirrored = plotter.screenshot(return_img=True)
        self.assertGreater(mirrored[80, 160, 2], 150)
        self.assertLess(mirrored[80, 160, 0], 90)
        self.assertGreater(mirrored[180, 160, 0], 150)
        self.assertLess(mirrored[180, 160, 2], 90)

    def test_exact_transformed_calibration_and_v42_roundtrip_keep_first_source_pixel_fixed(self):
        from UI.model.canvas_image import calibrated_canvas, canvas_pixel_at, canvas_world_position

        baseline = CanvasImage.from_path(self.source)
        image = replace(baseline, anchor=('origin', 'YZ'), width_mm=96., height_override_mm=21.,
                        rotation_deg=32.4, flip_horizontal=True, flip_vertical=True, x_mm=7., y_mm=-5.)
        plane = image.plane(None)
        first, second = (11.4, 13.8), (92.2, 44.6)
        center = canvas_world_position(image, plane, first)
        other = canvas_world_position(image, plane, second)
        np.testing.assert_allclose(canvas_pixel_at(image, plane, center), first, atol=1e-10)
        np.testing.assert_allclose(canvas_pixel_at(image, plane, other), second, atol=1e-10)
        changed = calibrated_canvas(image, first, second, 42.)
        self.assertAlmostEqual(changed.height_mm / changed.width_mm, image.height_mm / image.width_mm)
        np.testing.assert_allclose(canvas_world_position(changed, plane, first), center, atol=1e-10)
        self.assertAlmostEqual(np.linalg.norm(canvas_world_position(changed, plane, second) - center), 42.)
        self.assertEqual(canvas_world_position(image, plane, (128., 0.)).tolist(), [0., 7., -5.])
        for record in (baseline, changed):
            path = self.directory / 'Placed.fcad'
            save_snapshot(path, None, [], [], canvas_image=record)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 42 if record is changed else 3)
                self.assertEqual('image_transform' in manifest['canvas_image'], record is changed)
            self.assertEqual(load_snapshot(path, include_canvas_image=True)[-1], record)
        invalid = changed.serialize()
        for value in (None, {}, {'rotation_deg': 421.}, {'flip_horizontal': 0}, {'unknown': 1}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                CanvasImage.load(dict(invalid, image_transform=value))

    def test_canvas_panel_previews_new_face_and_rotation_without_mutating_current_image(self):
        from UI.main.panel_inputs import PanelInputs
        from UI.model.canvas_image import canvas_corners, canvas_world_position

        plotter = pv.Plotter(off_screen=True, window_size=(400, 360))
        self.addCleanup(plotter.close)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        panel = QtWidgets.QFrame(window)
        content = QtWidgets.QWidget(panel)
        QtWidgets.QVBoxLayout(content)
        title = QtWidgets.QToolButton(panel)
        title.setCheckable(True)
        owner = SimpleNamespace(plotter=plotter, window=window, action_manager=ActionManager(plotter),
                                operation_content=content, operation_panel=panel, operation_title=title,
                                documents=Mock(), report_status=Mock())
        owner.show_operation_panel = lambda dialog: (content.layout().addWidget(dialog), panel.show())
        owner.panel_inputs = PanelInputs(owner)
        manager = owner.action_manager
        feature = Feature.create('Attach to me', 'primitive', {'type': 'box', 'dimensions': [16., 12., 5.]})
        graph = FeatureGraph([feature])
        manager.install_parametric_graph(graph)
        manager.selected_face_ids.add(next(i for i, face in enumerate(graph.latest_solid.faces())
                                           if face.normal_at().Z > .9))
        canvas = CanvasController(owner)
        image = replace(CanvasImage.from_path(self.source), width_mm=5.)
        canvas.restore(image)
        plotter.show(auto_close=False)
        old_mesh = canvas._mesh.points.copy()
        camera = plotter.camera_position

        def edit(*, commit):
            errors = []
            dialogs = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                dialogs.append(dialog)
                try:
                    self.assertTrue(manager.interaction_locked)
                    key, = (i for i in range(dialog.anchor.count()) if
                            dialog.anchor.itemData(i) == ('selected_face', feature.id))
                    self.assertEqual(dialog.anchor.count(), 4)
                    dialog.aspect.setChecked(False)
                    dialog.height.setValue(7.)
                    dialog.rotation.setValue(30.)
                    dialog.mirror_x.setChecked(True)
                    dialog.anchor.setCurrentIndex(key)
                    self.assertIs(canvas.image, image)
                    draft = dialog.result_image()
                    self.assertEqual(draft.anchor, ('face', feature.id))
                    self.assertEqual(draft.height_mm, 7.)
                    self.assertEqual(draft.rotation_deg, 30.)
                    self.assertTrue(draft.flip_horizontal)
                    plane = draft.plane(graph)
                    np.testing.assert_allclose(canvas._mesh.points, np.asarray(canvas_corners(draft, plane))
                                               + np.asarray(plane.normal) * .00015, atol=1e-7)
                    center = canvas_world_position(draft, plane, (64, 40))
                    np.testing.assert_allclose(center, plane.origin, atol=1e-6)
                    self.assertEqual(plotter.camera_position, camera)
                    grips = manager.operation_scene_click.__self__
                    self.assertEqual(set(grips.badges.labels), {'move', 'width', 'height', 'size', 'rotate'})
                    cursor = grips.badges.bounds('move').center()
                    initial = np.asarray((cursor.x(), cursor.y()))

                    def send(position, *, click=False, release=False):
                        plotter.iren.interactor.SetEventPosition(*map(round, position))
                        if click:
                            manager._on_click()
                        if release:
                            manager._finish_history_drag()
                        else:
                            manager._on_hover()

                    def project(world):
                        plotter.renderer.SetWorldPoint(*world, 1.)
                        plotter.renderer.WorldToDisplay()
                        return np.asarray(plotter.renderer.GetDisplayPoint()[:2])

                    send(initial, click=True)
                    self.assertEqual(grips.drag[0], 'move')
                    displacement = project(center + .8 * np.asarray(plane.x_axis)) - project(center)
                    send(initial + displacement, release=True)
                    self.assertIsNone(grips.drag)
                    self.assertAlmostEqual(dialog.x.value(), draft.x_mm + .8, delta=.15)
                    self.assertAlmostEqual(dialog.y.value(), draft.y_mm, delta=.15)
                    self.assertIs(canvas.image, image)
                    if commit:
                        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    else:
                        dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(drive)
            timer.start(0)
            canvas.settings()
            timer.stop()
            for dialog in dialogs:
                QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
            if errors:
                raise errors[0]
            self.assertFalse(manager.interaction_locked)
            self.assertIsNone(manager.operation_scene_click)
            self.assertIsNone(manager.operation_scene_hover)
            self.assertIsNone(manager.operation_scene_release)
            self.assertIs(manager.parametric_graph, graph)
            self.assertEqual(manager.graph_undo, [])
            self.assertEqual(plotter.camera_position, camera)

        edit(commit=False)
        self.assertIs(canvas.image, image)
        np.testing.assert_allclose(canvas._mesh.points, old_mesh)
        owner.documents.refresh.assert_not_called()
        edit(commit=True)
        self.assertEqual(canvas.image.anchor, ('face', feature.id))
        self.assertEqual(canvas.image.rotation_deg, 30.)
        self.assertEqual(canvas.image.height_mm, 7.)
        self.assertTrue(canvas.image.flip_horizontal)
        owner.documents.refresh.assert_called_once()
