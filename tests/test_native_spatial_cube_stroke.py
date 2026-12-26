"""Opt-in native pointer contract for orbiting during a docked 3D sketch."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from test_native_appearance_drag import LocalPointer
from UI.main.content import LayoutManager
from UI.main.spatial_face_orientation import stock_before_sketch
from UI.model.feature_graph import Feature, FeatureGraph


class NativeSpatialCubeStrokeTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native pointer test requires an explicitly isolated display.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Requires native Qt and VTK on X11.')
        folder = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(folder / 'preferences.ini'), QtCore.QSettings.IniFormat)
        window = self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            self.view = LayoutManager(window, central)
        window.setCentralWidget(central)
        window.resize(1100, 690)
        window.show()
        window.activateWindow()
        self.manager = self.view.action_manager
        self.plotter = self.view.plotter
        self.palette = self.view.sketch_palette
        self.spatial = self.palette.spatial_editor
        self.cube = self.view.navigation_cube
        self.addCleanup(self.plotter.close)
        self.addCleanup(window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.cancel_sketch)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        self.assertAlmostEqual(window.devicePixelRatioF(), float(os.getenv('QT_SCALE_FACTOR', '1')))
        self.view.camera_transition.animations_enabled = False
        self.body = Feature.create('Stock for spatial sketch', 'primitive', {
            'type': 'box', 'dimensions': [16., 12., 6.], 'position': [5., 2., 4.],
        })
        datum = Feature.create('Inclined sketch datum', 'datum_plane', {
            'origin': [-8., -3., 1.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
        })
        self.sketch = Feature.create('Spatial trace', 'planar_sketch', {'entities': []}, datum.id)
        self.graph = FeatureGraph([self.body, datum, self.sketch], {'width': 6.})
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.view.edit_project_sketch(self.sketch)
        self.plotter.camera_position = [(5., 2., 38.), (5., 2., 5.), (0., 1., 0.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 16.
        self.plotter.reset_camera_clipping_range()
        self.manager.set_grid_step(2.3)
        self.manager.snap_to_grid = True
        self.manager.snap_to_points = False
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def cancel_sketch(self):
        self.spatial.stop()
        if self.manager.sketch_editing:
            self.manager.cancel_history_sketch()

    def move(self, widget, at):
        target = widget.mapToGlobal(at)
        hit = self.app.widgetAt(target)
        self.assertTrue(hit is widget or (hit is not None and widget.isAncestorOf(hit)),
                        (widget.objectName(), target, hit.objectName() if hit else None))
        QtGui.QCursor.setPos(target)
        QtTest.QTest.qWait(45)

    def move_world(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*tuple(point), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        w, h = self.plotter.ren_win.GetSize()
        self.move(self.plotter, QtCore.QPoint(round(x * self.plotter.width() / w),
                                            round((h - 1 - y) * self.plotter.height() / h)))

    def click_world(self, point):
        self.move_world(point)
        self.pointer.button(True)
        QtTest.QTest.qWait(25)
        self.pointer.button(False)
        QtTest.QTest.qWait(55)
        self.assertEqual(self.app.mouseButtons(), QtCore.Qt.NoButton)

    def test_drag_cube_during_spatial_stroke_keeps_frame_lock_and_accepts_next_snap(self):
        self.assertTrue(self.palette.isVisible())
        self.assertTrue(self.palette.title.isChecked())
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        self.assertIs(self.manager.inline_spatial_session, self.spatial)
        self.assertTrue(self.cube.rotatable)
        self.assertFalse(self.palette.geometry().intersects(self.cube.geometry()))
        _, body_id, shape = stock_before_sketch(self.manager)
        self.assertEqual(body_id, self.body.id)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        self.spatial.pick_face.click()
        self.assertTrue(self.spatial.reference_picker.active)
        self.click_world(face.center())
        self.assertFalse(self.spatial.reference_picker.active)
        self.assertEqual(self.spatial.points, [])
        origin, u, v = self.spatial.working_grid_frame()
        self.click_world(origin + (.96 * u + .08 * v) * self.manager.grid_step)
        self.assertEqual(len(self.spatial.points), 1)
        basis, axes = self.spatial.basis()
        first_world = basis + np.asarray(self.spatial.points[0]) @ axes
        np.testing.assert_allclose(first_world, origin + self.manager.grid_step * u, atol=1.e-8)
        self.spatial.axis_lock.setCurrentIndex(self.spatial.axis_lock.findData(0))
        field = self.spatial.coordinates[0]
        field.setText('width + 1 mm')
        typed = field.text()
        points = deepcopy(self.spatial.points)
        working = np.asarray(self.spatial.working_grid_frame()).copy()
        draft = self.manager.history_edit_graph.to_data()
        camera = self.view.camera_transition.snapshot()
        start = self.cube.canvas.center()
        self.assertIsNotNone(self.cube._target_at(QtCore.QPointF(start))[0])
        self.move(self.cube, start)
        self.pointer.button(True)
        QtTest.QTest.qWait(25)
        try:
            self.move(self.cube, start + QtCore.QPoint(25, -12))
        finally:
            self.pointer.button(False)
        QtTest.QTest.qWait(90)
        moved = self.view.camera_transition.snapshot()
        self.assertFalse(np.allclose(camera['position'], moved['position']))
        np.testing.assert_allclose(camera['focal'], moved['focal'])
        self.assertEqual(self.spatial.points, points)
        self.assertEqual(self.spatial.axis_lock.currentData(), 0)
        self.assertTrue(self.palette.title.isChecked())
        self.assertTrue(self.palette.isVisible())
        self.assertTrue(self.manager.snap_to_grid)
        self.assertEqual(field.text(), typed)
        np.testing.assert_allclose(self.spatial.working_grid_frame(), working, atol=1.e-9)
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
        origin, u, v = working
        self.click_world(origin + (2.92 * u + .30 * v) * self.manager.grid_step)
        self.assertEqual(len(self.spatial.points), 2)
        second_world = basis + np.asarray(self.spatial.points[-1]) @ axes
        np.testing.assert_allclose(second_world, origin + 3. * self.manager.grid_step * u, atol=1.e-8)
        recorded = deepcopy(self.spatial.points)
        self.assertTrue(self.spatial.finish())
        saved, = self.manager.history_edit_graph.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(saved['points'], recorded)
        self.view.finish_current_sketch()
        self.assertFalse(self.manager.sketch_editing)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_native_offset_field_translates_only_the_next_viewport_plane(self):
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        self.palette.scroll.ensureWidgetVisible(self.spatial.next_plane_offset)
        self.assertTrue(self.spatial.next_plane_offset.isVisible())
        _, _, shape = stock_before_sketch(self.manager)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        self.spatial.pick_face.click()
        self.click_world(face.center())
        self.assertFalse(self.spatial.reference_picker.active)
        origin, u, v = self.spatial.working_grid_frame()
        self.click_world(origin + (.97 * u + .08 * v) * self.manager.grid_step)
        self.assertEqual(len(self.spatial.points), 1)
        self.spatial.axis_lock.setCurrentIndex(self.spatial.axis_lock.findData(0))
        field = self.spatial.next_plane_offset
        field.setFocus()
        field.selectAll()
        QtTest.QTest.keyClicks(field, '4 mm')
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        self.assertEqual(self.spatial.work_plane_offset, 4.)
        self.assertTrue(self.plotter.hasFocus())
        self.assertEqual(len(self.spatial.points), 1)
        shifted, shifted_u, shifted_v = self.spatial.working_grid_frame()
        np.testing.assert_allclose(shifted, origin + 4. * np.cross(u, v), atol=1.e-9)
        np.testing.assert_allclose((shifted_u, shifted_v), (u, v))
        preview_target = shifted + (-2.98 * u + .2 * v) * self.manager.grid_step
        self.click_world(preview_target)
        self.assertEqual(len(self.spatial.points), 2)
        basis, axes = self.spatial.basis()
        world = basis + np.asarray(self.spatial.points[1]) @ axes
        np.testing.assert_allclose(world, shifted - 3. * self.manager.grid_step * u, atol=1.e-8)
        self.assertEqual(self.spatial.work_plane_offset, 0.)
        np.testing.assert_allclose(self.spatial.working_grid_frame()[0], shifted, atol=1.e-8)

    def test_native_vertex_picker_moves_the_plane_without_placing_a_point(self):
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        button = self.spatial.pick_offset_vertex
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isEnabled())
        _, _, shape = stock_before_sketch(self.manager)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        center = np.asarray(tuple(face.center()))
        vertex = np.array(min((tuple(v.center()) for v in face.vertices()),
                              key=lambda p: (p[0], -p[1])))
        draft = self.manager.history_edit_graph.to_data()
        camera = self.view.camera_transition.snapshot()
        origin, u, v = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertTrue(self.spatial.reference_picker.active)
        probe = .955 * vertex + .045 * center
        self.move_world(probe)
        picker = self.spatial.reference_picker
        marker = picker.highlight
        self.assertIsNotNone(marker)
        picked_index = picker._face_index()
        detail = (tuple(camera['position']), picked_index, self.manager.cell_picker.GetPickPosition())
        np.testing.assert_allclose(marker.mapper.dataset.points[0], vertex, atol=1.e-8, err_msg=str(detail))
        self.click_world(probe)
        self.assertFalse(self.spatial.reference_picker.active)
        self.assertFalse(button.isChecked())
        shifted, shifted_u, shifted_v = self.spatial.working_grid_frame()
        self.assertGreater(abs(np.dot(vertex - origin, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(vertex - shifted, normal)), 0., places=9)
        np.testing.assert_allclose((shifted_u, shifted_v), (u, v))
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        self.spatial.plane.setCurrentText('XZ')
        relocated, along, vertical = self.spatial.working_grid_frame()
        self.assertAlmostEqual(float(np.dot(vertex - relocated, np.cross(along, vertical))), 0., places=9)
        self.assertFalse(np.allclose(shifted, relocated))
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        self.assertEqual(self.spatial.points, [])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)

    def test_native_plane_angle_editor_keeps_camera_and_snaps_one_tilted_point(self):
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        self.spatial.pick_face.click()
        _, _, shape = stock_before_sketch(self.manager)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        self.click_world(face.center())
        self.assertFalse(self.spatial.reference_picker.active)
        self.assertEqual(self.spatial.points, [])
        origin, u, v = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        panel = self.spatial.work_plane_tilt
        self.assertFalse(panel.fields.isVisible())
        self.palette.scroll.ensureWidgetVisible(panel.toggle)
        QtTest.QTest.qWait(60)
        QtTest.QTest.mouseClick(panel.toggle, QtCore.Qt.LeftButton)
        self.assertTrue(panel.fields.isVisible())
        self.palette.scroll.ensureWidgetVisible(panel.angle)
        QtTest.QTest.qWait(60)
        self.assertTrue(panel.angle.isVisible())
        draft = self.manager.history_edit_graph.to_data()
        camera = self.view.camera_transition.snapshot()
        QtTest.QTest.mouseClick(panel.angle, QtCore.Qt.LeftButton)
        QtTest.QTest.keyClick(panel.angle, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(panel.angle, '30 deg')
        QtTest.QTest.keyClick(panel.angle, QtCore.Qt.Key_Return)
        QtTest.QTest.qWait(70)
        self.assertEqual(self.spatial.work_frame_rotation, (0, 30.))
        tilted, along, elevated = self.spatial.working_grid_frame()
        np.testing.assert_allclose((tilted, along), (origin, u), atol=1.e-9)
        np.testing.assert_allclose(elevated, np.sqrt(3.) / 2. * v + .5 * normal, atol=1.e-9)
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['focal'], camera['focal'])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
        self.click_world(tilted + self.manager.grid_step * (2.1 * along + 2.86 * elevated))
        self.assertEqual(len(self.spatial.points), 1)
        basis, axes = self.spatial.basis()
        world = basis + np.asarray(self.spatial.points[0]) @ axes
        np.testing.assert_allclose(world, tilted + self.manager.grid_step * (2. * along + 3. * elevated), atol=1.e-8)
        self.assertIsNone(self.spatial.work_frame_rotation)
        self.assertEqual(panel.angle.text(), '0')
        after, u2, v2 = self.spatial.working_grid_frame()
        np.testing.assert_allclose((u2, v2), (u, v))
        self.assertAlmostEqual(float(np.dot(world - after, normal)), 0.)
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)

    def test_native_edge_midpoint_keeps_sketch_orientation_and_places_next_snap(self):
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        button = self.spatial.pick_offset_midpoint
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isEnabled())
        _, _, shape = stock_before_sketch(self.manager)
        top = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        edge = max(top.edges(), key=lambda candidate: (candidate.length, candidate.center().Y))
        midpoint = np.asarray(tuple(edge.center()))
        inward = (top.center() - edge.center()).normalized()
        draft = self.manager.history_edit_graph.to_data()
        camera = self.view.camera_transition.snapshot()
        origin, u, v = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertTrue(self.spatial.reference_picker.active)
        self.move_world(midpoint + .12 * np.asarray(tuple(inward)))
        marker = self.spatial.reference_picker.highlight
        self.assertIsNotNone(marker)
        self.assertFalse(marker.GetPickable())
        np.testing.assert_allclose(marker.mapper.dataset.points[0], midpoint, atol=1.e-8)
        self.click_world(midpoint + .12 * np.asarray(tuple(inward)))
        self.assertFalse(self.spatial.reference_picker.active)
        self.assertFalse(button.isChecked())
        shifted, x, y = self.spatial.working_grid_frame()
        np.testing.assert_allclose((x, y), (u, v))
        self.assertGreater(abs(np.dot(midpoint - origin, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(midpoint - shifted, normal)), 0., places=9)
        self.assertEqual(self.spatial.points, [])
        self.assertIsNone(self.spatial.orientation.currentData())
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
        target = shifted + self.manager.grid_step * (3.1 * x + 1.07 * y)
        self.click_world(target)
        self.assertEqual(len(self.spatial.points), 1)
        origin, axes = self.spatial.basis()
        world = origin + np.asarray(self.spatial.points[0]) @ axes
        np.testing.assert_allclose(world, shifted + self.manager.grid_step * (3. * x + y), atol=1.e-8)
        self.assertIsNone(self.spatial.work_plane_witness)
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)

    def test_native_named_construction_point_repositions_plane_and_keeps_drawing(self):
        manager = self.manager
        graph = manager.history_edit_graph
        index = next(i for i, step in enumerate(graph.features) if step.id == self.sketch.id)
        point = Feature.create('Height reference', 'datum_point', {'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': [5., 4., 8.]},
        ]})
        manager.history_edit_graph = graph.inserting(index, [point])
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        picker = self.spatial.work_plane_point
        button = self.spatial.apply_work_plane_point
        self.assertGreaterEqual(picker.findData(point.id), 1)
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertTrue(picker.isVisible())
        self.assertTrue(button.isVisible())
        self.assertFalse(button.isEnabled())
        original, u, v = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        camera = self.view.camera_transition.snapshot()
        baseline = manager.history_edit_graph.to_data()
        picker.setFocus()
        QtTest.QTest.keyClick(picker, QtCore.Qt.Key_Down)
        self.assertEqual(picker.currentData(), point.id)
        self.assertTrue(button.isEnabled())
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(60)
        shifted, x, y = self.spatial.working_grid_frame()
        witness = np.array([5., 4., 8.])
        self.assertGreater(abs(np.dot(witness - original, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(witness - shifted, normal)), 0., places=9)
        np.testing.assert_allclose((x, y), (u, v))
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertEqual(self.spatial.points, [])
        self.click_world(shifted + manager.grid_step * (4.11 * x + 2.92 * y))
        self.assertEqual(len(self.spatial.points), 1)
        base, axes = self.spatial.basis()
        world = base + np.asarray(self.spatial.points[0]) @ axes
        np.testing.assert_allclose(world, shifted + manager.grid_step * (4. * x + 3. * y), atol=1.e-8)
        self.assertIsNone(self.spatial.work_plane_witness)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_native_axis_origin_pins_only_the_next_locked_point_mid_stroke(self):
        from test_inline_spatial_axis_orientation import axis_feature

        manager = self.manager
        graph = manager.history_edit_graph
        index = next(i for i, step in enumerate(graph.features) if step.id == self.sketch.id)
        point = np.array([5., 4., 8.])
        rail = axis_feature('Fixture axis', point, point + (1., 3., 2.))
        manager.history_edit_graph = graph.inserting(index, [rail])
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        original, u, v = self.spatial.working_grid_frame()
        self.click_world(original + manager.grid_step * (3.03 * u + 2.02 * v))
        self.assertEqual(len(self.spatial.points), 1)
        self.spatial.axis_lock.setCurrentIndex(self.spatial.axis_lock.findData(0))
        coord = self.spatial.coordinates[0]
        coord.setText('width + 1 mm')
        saved_input = coord.text()
        origin, u, v = self.spatial.working_grid_frame()
        camera = self.view.camera_transition.snapshot()
        draft = manager.history_edit_graph.to_data()
        points = deepcopy(self.spatial.points)
        picker, button = self.spatial.work_plane_point, self.spatial.apply_work_plane_point
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertGreaterEqual(picker.findData(rail.id), 1)
        self.assertTrue(picker.isVisible())
        self.assertTrue(button.isVisible())
        picker.setFocus()
        QtTest.QTest.keyClick(picker, QtCore.Qt.Key_Down)
        self.assertEqual(picker.currentData(), rail.id)
        self.assertTrue(button.isEnabled())
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(60)
        shifted, x, y = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        self.assertGreater(abs(np.dot(point - origin, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(point - shifted, normal)), 0., places=9)
        np.testing.assert_allclose((x, y), (u, v))
        for key in ('position', 'focal'):
            np.testing.assert_allclose(self.view.camera_transition.snapshot()[key], camera[key])
        self.assertEqual(self.spatial.points, points)
        self.assertEqual(self.spatial.axis_lock.currentData(), 0)
        self.assertEqual(coord.text(), saved_input)
        self.assertEqual(manager.history_edit_graph.to_data(), draft)
        basis, axes = self.spatial.basis()
        first_world = basis + np.asarray(points[0]) @ axes
        locked_line = shifted + np.dot(first_world - shifted, y) * y
        self.click_world(locked_line + manager.grid_step * (2.12 * x - .24 * y))
        self.assertEqual(len(self.spatial.points), 2)
        world = basis + np.asarray(self.spatial.points[-1]) @ axes
        np.testing.assert_allclose(world, locked_line + 2. * manager.grid_step * x, atol=1.e-8)
        self.assertIsNone(self.spatial.work_plane_witness)
        record, = manager.history_edit_graph.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(record['points'], self.spatial.points)
        self.assertEqual(set(record), {'id', 'kind', 'points'})
        self.view.finish_current_sketch()
        self.assertFalse(manager.sketch_editing)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_native_named_plane_sets_locked_second_station_without_changing_view(self):
        manager = self.manager
        graph = manager.history_edit_graph
        index = next(i for i, step in enumerate(graph.features) if step.id == self.sketch.id)
        datum = Feature.create('Inspection station', 'datum_plane', {
            'origin': [2., 4., 8.], 'normal': [.2, .3, 1.], 'x_dir': [5., 0., -1.],
        })
        manager.history_edit_graph = graph.inserting(index, [datum])
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        original, u, v = self.spatial.working_grid_frame()
        self.click_world(original + manager.grid_step * (3.03 * u + 2.02 * v))
        self.assertEqual(len(self.spatial.points), 1)
        self.spatial.axis_lock.setCurrentIndex(self.spatial.axis_lock.findData(0))
        coordinate = self.spatial.coordinates[0]
        coordinate.setText('width + 2 mm')
        points = deepcopy(self.spatial.points)
        basis, axes = self.spatial.basis()
        first_world = basis + np.asarray(points[0]) @ axes
        origin, u, v = self.spatial.working_grid_frame()
        normal = np.cross(u, v)
        camera = self.view.camera_transition.snapshot()
        draft = manager.history_edit_graph.to_data()
        plane = manager.history_edit_graph.results[datum.id]
        point, axis = np.asarray(tuple(plane.origin)), np.asarray(tuple(plane.z_dir))
        expected = float(np.dot(point - first_world, axis) / np.dot(normal, axis))
        self.assertGreater(abs(expected), 1.e-3)
        picker, button = self.spatial.work_plane_point, self.spatial.apply_work_plane_point
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertTrue(picker.isVisible())
        self.assertTrue(button.isVisible())
        self.assertGreaterEqual(picker.findData(datum.id), 1)
        picker.setFocus()
        QtTest.QTest.keyClick(picker, QtCore.Qt.Key_Down)
        self.assertEqual(picker.currentData(), datum.id)
        self.assertTrue(button.isEnabled())
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(60)
        shifted, x, y = self.spatial.working_grid_frame()
        np.testing.assert_allclose(shifted, origin + expected * normal, atol=1.e-8)
        np.testing.assert_allclose((x, y), (u, v))
        for key in ('position', 'focal'):
            np.testing.assert_allclose(self.view.camera_transition.snapshot()[key], camera[key])
        self.assertEqual(self.spatial.points, points)
        self.assertEqual(self.spatial.axis_lock.currentData(), 0)
        self.assertEqual(coordinate.text(), 'width + 2 mm')
        self.assertEqual(manager.history_edit_graph.to_data(), draft)
        locked_line = shifted + np.dot(first_world - shifted, y) * y
        self.click_world(locked_line + manager.grid_step * (2.12 * x - .24 * y))
        self.assertEqual(len(self.spatial.points), 2)
        world = basis + np.asarray(self.spatial.points[-1]) @ axes
        np.testing.assert_allclose(world, locked_line + 2. * manager.grid_step * x, atol=1.e-8)
        self.assertIsNone(self.spatial.work_plane_witness)
        record, = manager.history_edit_graph.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(record['points'], self.spatial.points)
        self.assertEqual(set(record), {'id', 'kind', 'points'})
        self.view.finish_current_sketch()
        self.assertFalse(manager.sketch_editing)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_native_vertex_pair_axis_snaps_on_diagonal_without_model_edit(self):
        self.spatial.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        button = self.spatial.pick_vertex_axis
        self.palette.scroll.ensureWidgetVisible(button)
        QtTest.QTest.qWait(70)
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isEnabled())
        _, _, stock = stock_before_sketch(self.manager)
        top = next(face for face in stock.faces() if face.normal_at().Z > .99999)
        corners = sorted(tuple(v.center()) for v in top.vertices())
        first, second = np.asarray([corners[0], corners[-1]])
        center = np.asarray(tuple(top.center()))
        draft = self.manager.history_edit_graph.to_data()
        camera = self.view.camera_transition.snapshot()
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
        self.assertTrue(self.spatial.reference_picker.active)
        self.click_world(.965*first+.035*center)
        picker = self.spatial.reference_picker
        np.testing.assert_allclose(picker.first_vertex.point, first)
        self.assertEqual(self.spatial.points, [])
        self.move_world(.965*second+.035*center)
        np.testing.assert_allclose(picker.highlight.mapper.dataset.points, (first, second))
        self.click_world(.965*second+.035*center)
        self.assertFalse(picker.active)
        self.assertFalse(button.isChecked())
        self.assertEqual(self.spatial.points, [])
        origin, u, v = self.spatial.working_grid_frame()
        expected = second-first
        expected /= np.linalg.norm(expected)
        np.testing.assert_allclose(u, expected, atol=1.e-9)
        np.testing.assert_allclose(origin, first, atol=1.e-9)
        self.click_world(origin + self.manager.grid_step*(2.08*u+2.10*v))
        self.assertEqual(len(self.spatial.points), 1)
        basis, axes = self.spatial.basis()
        world = basis + np.asarray(self.spatial.points[0]) @ axes
        np.testing.assert_allclose(world, origin + self.manager.grid_step*(2.*u+2.*v), atol=1.e-8)
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['position'], camera['position'])
        np.testing.assert_allclose(self.view.camera_transition.snapshot()['focal'], camera['focal'])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
