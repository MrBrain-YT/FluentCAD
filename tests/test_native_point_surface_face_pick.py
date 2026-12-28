"""Real X11/Qt face picks for Point to Surface, without a mocked CAD hit."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from test_native_appearance_drag import LocalPointer
from test_sketch_planar_point_projection import design
from UI.main.content import LayoutManager
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature
from UI.model.surface_body import PATCH_KIND


def height_witness():
    graph, low, source, receiver = design()
    raised = Feature.create('Ближняя плоскость', 'datum_plane', {'origin': [0., 0., 4.]})
    outline = Feature.create('Контур ближней грани', 'planar_sketch', {
        'points': {'a': [.5, .5], 'b': [3.5, .5], 'c': [3.5, 3.5], 'd': [.5, 3.5]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, raised.id)
    graph = graph.inserting(3, [raised, outline])
    high = Feature.create('Ближняя грань', PATCH_KIND,
                          {'profile_key': graph.results[outline.id].profile_keys[0]}, outline.id)
    graph = graph.inserting(5, [high])
    graph.edit(source.input_id, parameters={'origin': [0., 0., 7.]})
    graph.edit(source.id, parameters={**source.parameters, 'points': {
        **source.parameters['points'], 'mark': [2., 2.], 'shared_a': [1., 5.], 'shared_b': [1., 5.],
    }})
    graph.edit(receiver.id, parameters={'points': {'keep': [1., 1.]}, 'entities': []})
    return graph, high, low, source, receiver


class NativePointSurfaceFacePickTest(TestCase):
    def setup_native_window(self):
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

    def setUp(self):
        self.setup_native_window()
        graph, self.high, self.low, self.source, self.receiver = height_witness()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.view.edit_project_sketch(self.receiver)
        self.plotter.camera_position = [(6., 5., 35.), (6., 5., 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        before = self.manager.history_edit_graph.to_data()
        self.baseline = before
        # The existing command offers curve/point; only choose the entry,
        # without touching the actual VTK face pick or panel widgets.
        with patch.object(self.view.panel_inputs, 'getItem',
                          side_effect=lambda _parent, _title, _label, entries, *_: (entries[1], True)):
            self.assertTrue(self.view.start_sketch_surface_projection())
        self.panel = self.view.sketch_modifier_panel
        self.session = self.manager.sketch_modifier
        self.panel.source.setCurrentIndex(self.panel.source.findData(self.source.id))
        self.panel.point.setCurrentIndex(self.panel.point.findData('mark'))
        QtTest.QTest.qWait(120)

    def cleanup_sketch(self):
        if self.manager.sketch_editing:
            self.view.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

    def arm(self, target):
        self.panel.target.setCurrentIndex(self.panel.target.findData(target.id))
        self.assertTrue(self.panel.pick_face.isEnabled())
        QtTest.QTest.mouseClick(self.panel.pick_face, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(40)
        self.assertIsNotNone(self.session.face_pick.actor)
        self.assertFalse(self.panel.apply_button.isEnabled())

    def click_world(self, world):
        local = QtCore.QPoint(*viewport_position(self.plotter, world))
        self.assertTrue(self.plotter.rect().contains(local))
        desktop = self.plotter.mapToGlobal(local)
        self.assertIs(self.app.widgetAt(desktop), self.plotter)
        QtGui.QCursor.setPos(desktop)
        QtTest.QTest.qWait(55)
        self.pointer.button(True)
        QtTest.QTest.qWait(35)
        self.pointer.button(False)
        QtTest.QTest.qWait(55)

    def test_selects_exposed_lower_face_instead_of_spatially_closer_upper_and_undoes(self):
        self.arm(self.high)
        self.click_world((2., 2., 4.))
        self.assertEqual(self.session.review[3], (2., 2., 4.))
        self.assertEqual(self.session.review[1]['target_face']['feature_id'], self.high.id)
        self.assertIsNone(self.session.face_pick.actor)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.arm(self.low)
        self.plotter.camera_position = [(10., 2., 35.), (6., 5., 0.), (0., 1., 0.)]
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(50)
        camera = self.plotter.camera_position
        self.click_world((9., 2., 0.))
        self.assertEqual(self.session.review[3], (2., 2., 0.))
        self.assertIn((self.low.id, 0), self.session.face_outline.outlines)
        self.assertEqual(self.session.review[1]['target_face']['feature_id'], self.low.id)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        QtTest.QTest.mouseClick(self.panel.apply_button, QtCore.Qt.LeftButton)
        result = self.manager.history_edit_graph.results[self.receiver.id]
        point, = result.linked_points
        self.assertEqual(tuple(point), (2., 2., 0.))
        self.assertEqual(self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links'][0]['target_face']['feature_id'],
                         self.low.id)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.assertIn('keep', self.manager.history_edit_graph.results[self.receiver.id].constraint_status.points)

    def test_click_through_hole_does_not_select_and_cancel_cleans_all_overlay_actors(self):
        self.arm(self.low)
        self.click_world((6., 5., 0.))
        self.assertIsNone(self.panel.face.currentData())
        self.assertIsNotNone(self.session.face_pick.actor)
        self.assertIsNone(self.session.review)
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.click_world((9., 2., 0.))
        self.assertIsNotNone(self.session.review)
        self.assertTrue(self.session.face_outline.outlines)
        self.arm(self.low)
        actor = self.session.face_pick.actor
        self.assertTrue(self.plotter.renderer.HasViewProp(actor))
        QtTest.QTest.mouseClick(self.panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(self.manager.sketch_modifier)
        self.assertFalse(self.plotter.renderer.HasViewProp(actor))
        self.assertFalse(self.session.face_outline.outlines)
        self.assertFalse(self.session.markers)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)

    def test_selects_unique_named_point_after_orbit_and_refuses_overlaps_and_controls(self):
        self.arm(self.low)
        self.click_world((9., 2., 0.))
        self.assertEqual(self.session.review[1]['point_name'], 'mark')
        self.panel.point.setCurrentIndex(0)
        QtTest.QTest.mouseClick(self.panel.pick_point, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(50)
        picking = self.session.point_pick
        self.assertEqual(set(picking.markers), {'mark', 'alternate', 'shared_a', 'shared_b'})
        self.assertTrue(all(not actor.GetPickable() for actor in picking.markers.values()))
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.click_world((1., 5., 7.))
        self.assertIsNone(self.panel.point.currentData())
        self.assertIn('несколько именованных точек', self.panel.message.text())
        self.assertGreater(self.panel.point.findData('shared_a'), 0)
        self.assertGreater(self.panel.point.findData('shared_b'), 0)
        self.click_world((9., 7., 7.))  # authored line endpoint, not a standalone point
        self.assertIsNone(self.panel.point.currentData())
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        self.plotter.camera_position = [(10., 2., 35.), (6., 5., 0.), (0., 1., 0.)]
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        before = self.plotter.camera_position
        overlay = picking.renderer
        markers = tuple(picking.markers.values())
        self.click_world((10., 3., 7.))
        self.assertEqual(self.panel.point.currentData(), 'alternate')
        self.assertEqual(self.session.review[3], (10., 3., 0.))
        self.assertEqual(self.panel.face.currentData(), 0)
        self.assertFalse(picking.markers)
        self.assertTrue(all(not overlay.HasViewProp(actor) for actor in markers))
        self.assertEqual(self.plotter.camera_position, before)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        QtTest.QTest.mouseClick(self.panel.apply_button, QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        self.assertEqual(applied.feature_step(self.receiver.id).parameters['links'][0]['point_name'], 'alternate')
        self.assertEqual(tuple(applied.results[self.receiver.id].linked_points[0]), (10., 3., 0.))
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)

    def test_switching_between_face_and_point_pickers_removes_previous_overlays(self):
        self.arm(self.low)
        face_actor = self.session.face_pick.actor
        QtTest.QTest.mouseClick(self.panel.pick_point, QtCore.Qt.LeftButton)
        self.assertIsNone(self.session.face_pick.actor)
        self.assertFalse(self.plotter.renderer.HasViewProp(face_actor))
        point_actors, layer = tuple(self.session.point_pick.markers.values()), self.session.point_pick.renderer
        self.assertTrue(point_actors)
        self.arm(self.low)
        self.assertFalse(self.session.point_pick.markers)
        self.assertTrue(all(not layer.HasViewProp(actor) for actor in point_actors))
        self.assertFalse(self.panel.apply_button.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
