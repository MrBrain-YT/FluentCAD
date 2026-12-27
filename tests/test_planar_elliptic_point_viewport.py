"""Opt-in native pointer review of a perforated ellipse in the Russian shell."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_REGION
from UI.model.sketch_planar_point_projection import PLANAR_POINT_VECTOR
from test_native_appearance_drag import LocalPointer
from test_planar_elliptic_point_links import MIXED, datum_projection, design
from test_planar_round_point_links import support
from test_sketch_planar_datum_projection import point_params


class NativeEllipticPointViewportTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated X11 native pointer.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs X11 Qt and VTK.')
        work = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(work / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            self.view = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1120, 695)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.view.shell_language.configure('Russian', True)
        self.view.set_theme('dark')
        self.window.show()
        self.window.activateWindow()
        self.plotter, self.manager = self.view.plotter, self.view.action_manager
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.cleanup_sketch)
        graph, _, unrelated_sketch, self.datum, self.receiver, self.disk, self.target, self.wrong, _ = design()
        self.graph = FeatureGraph([step for step in graph.features if step.id != unrelated_sketch.id], graph.parameters)
        self.assertAlmostEqual(self.window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)

    def start_scene(self):
        self.manager.install_parametric_graph(self.graph, reset_history=True, allow_empty=True)
        self.view.edit_project_sketch(self.receiver)
        self.baseline = self.manager.history_edit_graph.to_data()
        self.plotter.camera_position = [(1., 0., 40.), (1., 0., 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 13.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def cleanup_sketch(self):
        if self.manager.sketch_editing:
            self.view.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

    def click_world(self, world):
        viewport = viewport_position(self.plotter, world)
        self.assertIsNotNone(viewport)
        local = QtCore.QPoint(*viewport)
        self.assertTrue(self.plotter.rect().contains(local))
        desktop = self.plotter.mapToGlobal(local)
        self.assertIs(self.app.widgetAt(desktop), self.plotter)
        # Keep each X11 pointer gesture separate from the preceding Qt buttons.
        QtTest.QTest.qWait(self.app.doubleClickInterval() + 40)
        QtGui.QCursor.setPos(desktop)
        QtTest.QTest.qWait(65)
        self.pointer.button(True)
        QtTest.QTest.qWait(50)
        self.pointer.button(False)
        # Native X11 release must reach Qt even when a preceding review
        # queues a VTK repaint. Wait for delivery, not a fixed frame time.
        released = QtCore.QDeadlineTimer(1800)
        while self.app.mouseButtons() != QtCore.Qt.NoButton and not released.hasExpired():
            QtTest.QTest.qWait(20)
        QtTest.QTest.qWait(40)
        self.assertEqual(self.app.mouseButtons(), QtCore.Qt.NoButton)

    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual) - cad.Vector(expect)).length, 2.e-8)

    def open_projection(self):
        self.assertTrue(self.view.start_sketch_surface_projection())
        panel = self.view.sketch_modifier_panel
        for combo, value in ((panel.source, self.datum.id), (panel.target, self.target.id)):
            index = combo.findData(value)
            self.assertGreater(index, 0)
            combo.setCurrentIndex(index)
        self.assertEqual(panel.point.currentData(), DATUM_PICK_ITEM)
        self.assertIsNone(panel.face.currentData())
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.assertIsNotNone(panel.session.face_pick.actor)
        return panel

    def test_native_cap_pick_rejects_empty_hole_and_reviews_vector_then_cancel_or_apply(self):
        self.start_scene()
        expected_index = support(self.graph, self.target)[2]
        camera = self.plotter.camera_position
        panel = self.open_projection()
        # A true ray through the hole must not pick the opposite planar face
        # of this plate, nor another body behind its pick-only overlay.
        self.click_world((4., 3., 0.))
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIsNotNone(panel.session.face_pick.actor)
        self.click_world((9., -2., 0.))
        self.assertEqual(panel.face.currentData(), expected_index)
        self.assertIn('Эллиптическая грань с отверстиями', panel.face.currentText())
        self.assertIn('Ближайшая точка на эллиптической грани', panel.message.text())
        self.assertIsNone(panel.session.face_pick.actor)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assert_point(panel.session.review[3], (5.2, 3., 0.))
        self.assertTrue(panel.session.markers)
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)

        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        self.assertIn('не попадает в материал', panel.message.text())
        panel.direction.components['X'].setText('0,25')
        self.assertTrue(panel.apply_button.isEnabled())
        self.assert_point(panel.session.review[3], (6.5, 3., 0.))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)

        panel = self.open_projection()
        self.click_world((9., -2., 0.))
        self.assertEqual(panel.face.currentData(), expected_index)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        panel.direction.components['X'].setText('0,25')
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        graph = self.manager.history_edit_graph
        link, = graph.feature_step(self.receiver.id).parameters['links']
        self.assertEqual(link[PLANAR_ELLIPTIC_POINT_REGION], MIXED)
        self.assertEqual(link['direction_mode'], PLANAR_POINT_VECTOR)
        self.assertEqual(link['target_face']['feature_id'], self.target.id)
        self.assert_point(graph.results[self.receiver.id].linked_points[0], (6.5, 3., 0.))
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.assertFalse(self.manager._restore_constraint_change())

    def test_native_relink_hides_wrong_apertures_and_preserves_original_id_after_review(self):
        spare = Feature.create('Проверочная точка для восстановления', 'datum_point', point_params(5., 3., 8.))
        self.graph = self.graph.inserting(len(self.graph.features) - 1, [spare])
        original, _ = datum_projection(self.graph, self.datum, self.target)
        self.graph.edit(self.receiver.id, parameters={'entities': [], 'links': [original]})
        self.graph.set_parameters({'shift': .5, 'offset': 4.})
        self.assertTrue(lost_projections(self.graph, self.receiver.id))
        self.start_scene()
        self.assertTrue(self.view.start_sketch_surface_projection(repair_id=original['id']))
        panel = self.view.sketch_modifier_panel
        self.assertIn('Сохранённая точка: X 5.200, Y 3.000', panel.saved.text())
        self.assertIsNone(panel.direction)
        self.assertFalse(panel.keep_link.isEnabled())
        self.assertEqual(panel.target.findData(self.wrong.id), -1)
        self.assertEqual(panel.target.findData(self.disk.id), -1)
        panel.source.setCurrentIndex(panel.source.findData(self.datum.id))
        panel.target.setCurrentIndex(panel.target.findData(self.target.id))
        self.assertEqual(panel.target.currentData(), self.target.id)
        index = support(self.graph, self.target)[2]
        panel.face.setCurrentIndex(panel.face.findData(index))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Из центра круглого отверстия', panel.message.text())
        panel.source.setCurrentIndex(panel.source.findData(spare.id))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('Новая точка: X 5.700, Y 3.000', panel.message.text())
        self.assertEqual(len(panel.session.markers), 4)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        updated = self.manager.history_edit_graph
        link, = updated.feature_step(self.receiver.id).parameters['links']
        self.assertEqual((link['id'], link['source_id'], link[PLANAR_ELLIPTIC_POINT_REGION]),
                         (original['id'], spare.id, MIXED))
        self.assertFalse(lost_projections(updated, self.receiver.id))
        self.assert_point(updated.results[self.receiver.id].linked_points[0], (5.7, 3., 0.))
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.assertFalse(self.manager._restore_constraint_change())
