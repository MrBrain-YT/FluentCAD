"""X11 proof that the vertex projection ribbon command picks an actual BREP vertex."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from test_native_appearance_drag import LocalPointer
import test_native_point_surface_face_pick as point_viewport
from test_sketch_planar_vertex_projection import vertex_design
from UI.main.content import LayoutManager
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST


class NativeVertexSurfaceProjectionTest(TestCase):
    click_world = point_viewport.NativePointSurfaceFacePickTest.click_world
    cleanup_sketch = point_viewport.NativePointSurfaceFacePickTest.cleanup_sketch

    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Requires a dedicated X11 pointer and native Qt.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(self.app.platformName(), 'xcb')
        folder = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(folder / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            self.view = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1000, 670)
        self.view.shell_language.configure('Russian', True)
        self.view.set_theme('dark')
        self.window.show()
        self.window.activateWindow()
        self.plotter, self.manager = self.view.plotter, self.view.action_manager
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.cleanup_sketch)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        self.assertAlmostEqual(self.window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))
        graph, self.surface, self.receiver, _, _, self.source = vertex_design()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.view.edit_project_sketch(self.receiver)
        self.plotter.camera_position = [(6., 5., 35.), (6., 5., 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        self.baseline = self.manager.history_edit_graph.to_data()

    def open(self):
        action = self.view.command_actions['project_vertex_surface']
        self.assertIn('вершину', action.text().lower())
        action.trigger()
        panel = self.view.sketch_modifier_panel
        session = self.manager.sketch_modifier
        panel.source.setCurrentIndex(panel.source.findData(self.source.id))
        self.assertEqual(panel.point.count(), 9)  # 8 native vertices and an empty choice
        self.app.processEvents()
        return panel, session

    def test_native_ambiguity_orbit_target_face_apply_and_undo(self):
        panel, session = self.open()
        QtTest.QTest.mouseClick(panel.pick_point, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(55)
        self.click_world((4.3, 5., 6.))
        self.assertIsNone(panel.point.currentData())
        self.assertIn('несколько вершин', panel.message.text())
        self.assertFalse(panel.apply_button.isEnabled())
        self.plotter.camera_position = [(15., -4., 25.), (6., 5., 0.), (0., 1., 0.)]
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(55)
        camera = self.plotter.camera_position
        self.click_world((4.3, 5., 6.))
        picked_index = panel.point.currentData()
        self.assertIsInstance(picked_index, int)
        self.assertIn('Z 6.000', panel.point.currentText())
        panel.target.setCurrentIndex(panel.target.findData(self.surface.id))
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.click_world((9., 2., 0.))
        self.assertEqual(session.review[3], (4., 5., 0.))
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.assertIn('X 4.000, Y 5.000, Z 0.000', panel.message.text())
        recipe = session.review[1]
        self.assertEqual(recipe['direction_mode'], PLANAR_VERTEX_CLOSEST)
        self.assertEqual(recipe['source_vertex']['feature_id'], self.source.id)
        self.assertNotIn('vertex_index', recipe)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = self.manager.history_edit_graph.results[self.receiver.id]
        point, = result.linked_points
        self.assertEqual(tuple(point), (4., 5., 0.))
        self.assertFalse(result.linked_edges)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.assertFalse(self.manager._restore_constraint_change())

    def test_same_solid_face_and_independent_copy_preview_cancel_does_not_change_graph(self):
        panel, session = self.open()
        shape = self.manager.history_edit_graph.results[self.source.id]
        top_index, = [i for i, vertex in enumerate(shape.vertices())
                      if all(abs(a - b) < 1.e-7 for a, b in zip(vertex.center(), (4.3, 5., 6.), strict=True))]
        bottom_index, = [i for i, face in enumerate(shape.faces()) if face.normal_at().Z < -.99]
        panel.point.setCurrentIndex(panel.point.findData(top_index))
        panel.target.setCurrentIndex(panel.target.findData(self.source.id))
        panel.face.setCurrentIndex(panel.face.findData(bottom_index))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[3], (4.3, 5., 4.))
        panel.keep_link.setChecked(False)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertFalse(session.markers)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
