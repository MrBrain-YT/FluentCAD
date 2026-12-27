"""Russian vertex-to-surface command and one-reference repair for curved targets."""
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_round_vertex_projection import ROUND_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION
import test_cylindrical_point_projection_panel as repair_fixture
from test_native_appearance_drag import LocalPointer
import test_planar_elliptic_point_viewport as pointer_fixture
import test_sketch_directed_point_panel as panel_fixture
from test_sketch_round_vertex_projection_links import design, project


def vertex_index(graph, solid, at=(8., 6., 6.)):
    index, = [i for i, vertex in enumerate(graph.results[solid.id].vertices())
              if (vertex.center() - cad.Vector(at)).length < 1.e-7]
    return index


def face_index(graph, solid, kind):
    index, = [i for i, face in enumerate(graph.results[solid.id].faces()) if face.geom_type == kind]
    return index


class RoundVertexProjectionPanelTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_round_and_planar_choices_preserve_real_point_roles_vector_guard_and_undo(self):
        graph, _, _, source, cylinder, _, _, _, _, torus, flat, receiver = design()
        baseline = graph.to_data()
        panel, manager = panel_fixture.DirectedPointPanelTest.open(self, graph, receiver, vertex=True)
        index = vertex_index(graph, source)
        panel_fixture.DirectedPointPanelTest.choose(self, panel, source, index, cylinder,
                                                   face_index(graph, cylinder, cad.GeomType.CYLINDER))
        self.assertIn('Боковая грань цилиндра', panel.face.currentText())
        self.assertIn('Ближайшая точка на цилиндре', panel.message.text())
        self.assertEqual(panel.session.review[1][ROUND_VERTEX_FAMILY], 'cylinder')
        self.assert_point(panel.session.review[3], (4., 3., 5.))
        self.assertTrue(all(not actor.GetPickable() for actor in panel.session.markers))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        self.assertIn('проекции вершины на криволинейную грань', panel.message.text())
        top, = [i for i, face in enumerate(graph.results[flat.id].faces())
                if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z) < 1.e-8]
        panel_fixture.DirectedPointPanelTest.choose(self, panel, source, index, flat, top)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assert_point(panel.session.review[3], (8., 6., 0.))
        self.assertNotIn(ROUND_VERTEX_FAMILY, panel.session.review[1])
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        panel_fixture.DirectedPointPanelTest.choose(self, panel, source, index, torus,
                                                   face_index(graph, torus, cad.GeomType.TORUS))
        expected_radius = 10.+3.*math.cos(math.radians(75.))
        expected = (.8*expected_radius, .6*expected_radius, 3.*math.sin(math.radians(75.)))
        self.assertEqual(panel.session.review[1][TOROIDAL_POINT_REGION], 'bounded-both')
        self.assert_point(panel.session.review[3], expected)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual((link['direction_mode'], link[ROUND_VERTEX_FAMILY]), (ROUND_VERTEX_CLOSEST, 'torus'))
        self.assert_point(applied.results[receiver.id].linked_points[0], expected)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())

    def test_missing_face_route_locks_original_vertex_and_only_offers_matching_round_family(self):
        graph, _, _, source, cylinder, replacement, sphere, _, torus, _, flat, receiver = design()
        original, _ = project(graph, source, cylinder, 'cylinder', cad.GeomType.CYLINDER)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        data = graph.to_data()
        data['features'] = [step for step in data['features'] if step['id'] != cylinder.id]
        absent = FeatureGraph.from_data(data)
        initial = absent.to_data()
        owner, manager = repair_fixture.CylindricalPointPanelTest.shell(self, absent, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertTrue(panel.target.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertIn('Сохранённая точка: X 4.000, Y 3.000', panel.saved.text())
        for incompatible in (sphere, torus):
            self.assertEqual(panel.target.findData(incompatible.id), -1)
        # Its cylindrical wall may repair the point; its planar caps must stay out.
        self.assertTrue(panel.session.targets[flat.id][1])
        for index in panel.session.targets[flat.id][1]:
            self.assertEqual(absent.results[flat.id].faces()[index].geom_type, cad.GeomType.CYLINDER)
        panel.target.setCurrentIndex(panel.target.findData(replacement.id))
        panel.face.setCurrentIndex(panel.face.findData(face_index(absent, replacement, cad.GeomType.CYLINDER)))
        self.assertEqual(panel.point.currentData(), vertex_index(absent, source))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Новая точка: X 4.000, Y 3.000', panel.message.text())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        panel.target.setCurrentIndex(panel.target.findData(replacement.id))
        panel.face.setCurrentIndex(panel.face.findData(face_index(absent, replacement, cad.GeomType.CYLINDER)))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        link, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['source_vertex'], original['source_vertex'])
        self.assertEqual(link['target_face']['feature_id'], replacement.id)
        self.assertEqual(link['id'], original['id'])
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)

    def test_missing_vertex_route_keeps_exact_toroidal_face_and_trim_when_choosing_replacement(self):
        graph, _, duplicate, source, _, _, _, _, _, torus, _, receiver = design()
        original, _ = project(graph, source, torus, 'torus', cad.GeomType.TORUS)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(source.id, input_id=duplicate.id)
        initial = graph.to_data()
        owner, manager = repair_fixture.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertTrue(panel.source.isEnabled())
        self.assertFalse(panel.target.isEnabled())
        self.assertFalse(panel.face.isEnabled())
        self.assertEqual(panel.target.currentData(), torus.id)
        self.assertIn('Тороидальная грань', panel.face.currentText())
        replacement = vertex_index(graph, duplicate)
        panel.source.setCurrentIndex(panel.source.findData(duplicate.id))
        panel.point.setCurrentIndex(panel.point.findData(replacement))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        link, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['id'], original['id'])
        self.assertEqual(link['target_face'], original['target_face'])
        self.assertEqual(link[TOROIDAL_POINT_REGION], original[TOROIDAL_POINT_REGION])
        self.assertEqual(link['source_vertex']['feature_id'], duplicate.id)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)


class NativeRoundVertexPointerTest(TestCase):
    click_world = pointer_fixture.NativeEllipticPointViewportTest.click_world

    def test_native_vertex_and_curved_face_are_picked_in_the_model_window(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated X11 native pointer.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs X11 Qt and VTK.')
        work = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(work / 'prefs.ini'), QtCore.QSettings.IniFormat)
        window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            view = LayoutManager(window, central)
        window.setCentralWidget(central)
        window.resize(1100, 695)
        window.setLocale(QtCore.QLocale('ru_RU'))
        view.shell_language.configure('Russian', True)
        view.set_theme('dark')
        window.show()
        window.activateWindow()
        self.assertAlmostEqual(window.devicePixelRatioF(), float(os.environ['QT_SCALE_FACTOR']))
        self.plotter, manager = view.plotter, view.action_manager
        self.addCleanup(self.plotter.close)
        self.addCleanup(window.close)
        self.addCleanup(view.recovery.timer.stop)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        full, seed, _, source, cylinder, _, _, _, _, _, _, receiver = design()
        ids = {seed.id, source.id, cylinder.id, receiver.input_id, receiver.id}
        graph = FeatureGraph([step for step in full.features if step.id in ids])
        manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        view.edit_project_sketch(receiver)
        baseline = manager.history_edit_graph.to_data()
        self.plotter.camera_position = [(34., 17., 26.), (4., 4., 3.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        camera = self.plotter.camera_position
        self.assertTrue(view.start_sketch_vertex_projection())
        panel = view.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        panel.target.setCurrentIndex(panel.target.findData(cylinder.id))
        self.assertIsNone(panel.point.currentData())
        QtTest.QTest.mouseClick(panel.pick_point, QtCore.Qt.LeftButton)
        self.assertEqual(panel.session.point_pick.source, source.id)
        self.click_world((8., 6., 6.))
        self.assertEqual(panel.point.currentData(), vertex_index(graph, source))
        self.assertIsNone(panel.session.point_pick.source)
        self.assertIsNone(panel.face.currentData())
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.assertIsNotNone(panel.session.face_pick.actor)
        angle = math.radians(38.)
        self.click_world((5.*math.cos(angle), 5.*math.sin(angle), 2.4))
        self.assertEqual(panel.face.currentData(), face_index(graph, cylinder, cad.GeomType.CYLINDER))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-cad.Vector(4., 3., 5.)).length, 2.e-8)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
