"""Desktop pointer selects finite round faces, rather than a nearby cap."""
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.model.sketch_conical_point_projection import CONICAL_DATUM_POINT_CLOSEST
from UI.model.sketch_cylindrical_point_projection import CYLINDRICAL_DATUM_POINT_CLOSEST
from test_conical_point_projection_links import design as conical_design
from UI.model.sketch_spherical_point_projection import SPHERICAL_DATUM_POINT_CLOSEST
from test_cylindrical_point_projection_links import design, face_index
from test_spherical_point_projection_links import design as spherical_design
from test_sketch_spherical_point_projection import geographic
from test_native_appearance_drag import LocalPointer
from UI.main.sketch_precision_editor import viewport_position


class _NativeRoundPointPickCase(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs isolated X11 native pointer and geometry viewport.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(self.app.platformName(), 'xcb')
        folder = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(folder / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch.object(QtCore, 'QSettings', return_value=prefs):
            self.owner = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1000, 670)
        self.owner.shell_language.configure('Russian', True)
        self.owner.set_theme('dark')
        self.window.show()
        self.window.activateWindow()
        self.plotter, self.manager = self.owner.plotter, self.owner.action_manager
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.owner.recovery.timer.stop)
        self.addCleanup(self.end_edit)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        self.assertAlmostEqual(self.window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))

        graph, self.stock, self.datum, self.receiver, self.side = self.fixture()
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(self.receiver)
        self.baseline = self.manager.history_edit_graph.to_data()
        self.plotter.camera_position = [(22., 20., 16.), (2., 2., 2.5), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 9.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()

    def end_edit(self):
        if self.manager.sketch_editing:
            self.owner.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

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

    def assert_side_not_cap_preview_then_one_undo(self):
        with patch.object(self.owner.panel_inputs, 'getItem',
                          side_effect=lambda _parent, _title, _label, entries, *_: (entries[1], True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel, session = self.owner.sketch_modifier_panel, self.manager.sketch_modifier
        panel.source.setCurrentIndex(panel.source.findData(self.datum.id))
        panel.target.setCurrentIndex(panel.target.findData(self.stock.id))
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(120)
        self.assertIsNotNone(session.face_pick.actor)
        target = self.manager.history_edit_graph.results[self.stock.id]
        z, radius = self.side_station
        cap_origin = (1.3, 1.3, self.cap_height)
        side_origin = (radius*math.cos(.7), radius*math.sin(.7), z)
        camera_before = self.plotter.camera_position

        self.click_world(cap_origin)
        cap = panel.face.currentData()
        self.assertIsNotNone(cap)
        self.assertNotEqual(cap, self.side)
        self.assertEqual(target.faces()[cap].geom_type.name, 'PLANE')
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)

        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.click_world(side_origin)
        self.assertEqual(panel.face.currentData(), self.side)
        self.assertIsNone(session.face_pick.actor)
        self.assertIn((self.stock.id, self.side), session.face_outline.outlines)
        self.assertEqual(session.review[1]['direction_mode'], self.mode)
        expected = session.review[3]
        for actual, want in zip(expected, self.expected, strict=True):
            self.assertAlmostEqual(actual, want, places=7)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        self.assertIn(self.review_prefix, panel.message.text())
        self.assertEqual(self.plotter.camera_position, camera_before)
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        installed = self.manager.history_edit_graph
        self.assertEqual(tuple(installed.results[self.receiver.id].linked_points[0]), expected)
        self.assertFalse(session.markers)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.baseline)


class NativeCylindricalPointPickTest(_NativeRoundPointPickCase):
    cap_height, side_station = 5., (2.5, 5.)
    mode = CYLINDRICAL_DATUM_POINT_CLOSEST
    expected = (5., 0., 0.)
    review_prefix = 'Ближайшая точка на цилиндре'

    def fixture(self):
        graph, stock, _, datum, receiver, side = design()
        return graph, stock, datum, receiver, side

    def test_native_side_not_cap_preview_then_one_undo(self):
        self.assert_side_not_cap_preview_then_one_undo()


class NativeConicalPointPickTest(_NativeRoundPointPickCase):
    cap_height, side_station = 6., (3., 4.7)
    mode = CONICAL_DATUM_POINT_CLOSEST
    expected = (4., 0., 0.)
    review_prefix = 'Ближайшая точка на конусе'

    def fixture(self):
        graph, stock, side, _, _, _, datum, _, receiver = conical_design()
        return graph, stock, datum, receiver, side

    def test_native_frustum_side_not_cap_then_review_and_undo(self):
        self.assert_side_not_cap_preview_then_one_undo()


class NativeSphericalPointPickTest(_NativeRoundPointPickCase):
    cap_height, side_station = 10.*math.sin(math.radians(25.)), (2., math.sqrt(96.))
    mode = SPHERICAL_DATUM_POINT_CLOSEST
    expected = geographic(cad.Plane.XY, 10., math.degrees(math.atan2(-3., 8.)), -10.)
    review_prefix = 'Ближайшая точка на сфере'

    def fixture(self):
        graph, _, band, _, _, _, _, datum, _, receiver = spherical_design()
        return graph, band, datum, receiver, face_index(graph, band, cad.GeomType.SPHERE)

    def test_native_spherical_skin_is_not_confused_with_planar_latitude_cap(self):
        self.assert_side_not_cap_preview_then_one_undo()
