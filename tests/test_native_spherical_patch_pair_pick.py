"""Native X11 mouse selection of trimmed spherical pairs and a false cap."""
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_spherical_patch_pair_section import SPHERICAL_PATCH_PAIR_SECTION
from UI.model.sketch_projection_support import projection_support_faces
from test_exact_sphere_pair_links import selection
from test_exact_spherical_patch_pair_links import design, major_design, polar_design
from test_native_appearance_drag import LocalPointer
import test_planar_elliptic_point_viewport as viewport
import test_zz_sketch_intersection_groups as controls


class NativeSphericalPatchPairPickTest(TestCase):
    click_world = viewport.NativeEllipticPointViewportTest.click_world

    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated X11 desktop with a native pointer.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs native X11 Qt and VTK.')
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        settings = QtCore.QSettings(str(self.directory/'settings.ini'), QtCore.QSettings.IniFormat)
        settings.setValue('recovery_on_start', False)
        self.window, host = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch.object(QtCore, 'QSettings', return_value=settings):
            self.owner = LayoutManager(self.window, host)
        self.window.setCentralWidget(host)
        self.window.resize(1150, 750)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.owner.shell_language.configure('Russian', True)
        self.owner.set_theme('dark')
        self.owner.recovery.timer.stop()
        self.owner.recovery.directory = self.directory/'recovery'
        self.plotter = self.owner.plotter
        self.manager = self.owner.action_manager
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.cleanup_sketch)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        self.window.show()
        self.window.activateWindow()
        QtTest.QTest.qWait(160)
        self.assertAlmostEqual(self.window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))

    def cleanup_sketch(self):
        if self.manager.sketch_editing:
            self.owner.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

    def open_command(self, first, target):
        controls.SectionReviewControlsTest.choose(self, self.owner, first, target,
                                                 second_title='Выберите второе тело')
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        panel = self.owner.sketch_modifier_panel
        choice = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactSphericalPatchPair')
        self.assertIsNotNone(choice)
        self.assertFalse(choice.isChecked())
        QtTest.QTest.mouseClick(choice, QtCore.Qt.LeftButton)
        self.assertTrue(choice.isChecked())
        self.assertFalse(panel.apply_button.isEnabled())
        return panel, self.manager.sketch_modifier

    def demonstrate_live_preview(self, panel, session):
        path = os.getenv('FLUENTCAD_PATCH_PAIR_DEMO')
        if not path:
            return
        review = panel.findChild(SketchIntersectionReview)
        review.rows.setCurrentItem(review.rows.topLevelItem(0))
        self.assertEqual(session.highlighted_section, session.review_rows[0].key)
        self.window.statusBar().showMessage('Предпросмотр пространственного пересечения')
        QtGui.QCursor.setPos(self.window.mapToGlobal(QtCore.QPoint(30, self.window.height()-12)))
        self.plotter.render()
        QtTest.QTest.qWait(200)
        destination = Path(path).resolve()
        subprocess.run(['import', '-window', hex(int(self.window.winId())), str(destination)], check=True)
        self.assertGreater(destination.stat().st_size, 40000)

    def test_real_mouse_selects_both_spheres_and_invalid_cap_cannot_keep_old_preview(self):
        graph, first, moving, _, _, _, receiver = design()
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(1., -23., 29.), (.5, 1.7, 4.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 12.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        panel, session = self.open_command(first, moving)
        expected_first = selection(graph, first)[3]
        expected_target = selection(graph, moving)[3]
        self.assertIsNone(session.source)
        self.assertIsNone(session.face)

        x, y = 1.5, 2.5
        self.click_world((x, y, math.sqrt(25.-x*x-y*y)))
        self.assertEqual(session.source, expected_first, self.window.statusBar().currentMessage())
        x, y = -.8, 2.
        valid_point = (x, y, 6.+math.sqrt(25.-x*x-y*y))
        self.click_world(valid_point)
        self.assertEqual(session.face, expected_target, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(len(session.review_rows), 2)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.demonstrate_live_preview(panel, session)

        caps = projection_support_faces(graph.results[moving.id])
        wrong, cap = min(((index, face) for index, face in enumerate(caps)
                          if face.geom_type == cad.GeomType.PLANE), key=lambda row: row[1].center().Y)
        self.click_world(tuple(cap.center()))
        self.assertEqual(session.face, wrong, self.window.statusBar().currentMessage())
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.preview_links)
        self.assertFalse(session.section_actors)
        self.assertIsNone(session.highlighted_section)
        self.assertFalse(session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        self.click_world(valid_point)
        self.assertEqual(session.face, expected_target, self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (saved,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(len(self.manager.history_edit_graph.results[receiver.id].linked_edges), 2)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())


    def verify_face_pair_by_pointer(self, fixture, first_world, second_world, view, expected):
        graph, first, moving, receiver = fixture()
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [view, (.5, 1.7, 4.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 12.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        panel, session = self.open_command(first, moving)
        self.click_world(first_world)
        self.assertEqual(session.source, selection(graph, first)[3], self.window.statusBar().currentMessage())
        self.click_world(second_world)
        self.assertEqual(session.face, selection(graph, moving)[3], self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        self.assertEqual(session.preview_link['direction_mode'], SPHERICAL_PATCH_PAIR_SECTION)
        self.assertEqual(set(session.preview_link['section_roles']), expected)
        self.assertEqual(len(session.review_rows), len(expected))
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        (saved,) = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(set(saved['section_roles']), expected)
        result = self.manager.history_edit_graph.results[receiver.id]
        self.assertEqual(len(result.linked_edges), len(expected))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(self.manager.undo_solid())

    def test_mouse_picks_both_wide_trimmed_faces_and_keeps_two_reviewed_arc_roles(self):
        first = (1.5, 2.5, math.sqrt(25.-1.5**2-2.5**2))
        second = (-1.2, -2.2, 6.+math.sqrt(25.-1.2**2-2.2**2))
        self.verify_face_pair_by_pointer(major_design, first, second, (2., -12., 32.), {
            'first-meridian-start-rising>second-meridian-end-rising',
            'second-meridian-start-rising>first-meridian-end-rising',
        })

    def test_mouse_picks_a_polar_face_and_keeps_its_meridian_to_latitude_arc(self):
        first = (2.7, 3.4, math.sqrt(25.-2.7**2-3.4**2))
        second = (-.8, 2., 6.+math.sqrt(25.-.8**2-2.**2))
        self.verify_face_pair_by_pointer(polar_design, first, second, (12., 20., 25.), {
            'first-meridian-end-falling>first-lower-falling',
        })
