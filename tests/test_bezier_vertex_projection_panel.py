"""Russian v778 projection with a genuine viewport vertex and Bézier cap pick."""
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
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.sketch_round_vertex_projection import BEZIER_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
from test_bezier_point_projection_links import native_point
import test_cylindrical_point_projection_panel as repair_fixture
from test_native_appearance_drag import LocalPointer
import test_planar_elliptic_point_viewport as pointer_fixture
from test_rectangular_bezier_point_links import top_cap
from test_sketch_bezier_vertex_projection_links import design, project, vertex_index, vertex_source
from test_sketch_redefine_bezier_projection_points import design as redefine_design
from test_rectangular_bezier_point_links import edge_source


class BezierVertexProjectionPanelTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_russian_repair_locks_vertex_and_excludes_whole_bezier_face(self):
        graph, whole, _, alternate, _, _, source, target, target_copy, receiver, position = design()
        original, _ = project(graph, source, target_copy, position, 'bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(target_copy.id, input_id=alternate.id)
        baseline = graph.to_data()
        owner, manager = repair_fixture.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertTrue(panel.target.isEnabled())
        self.assertEqual(panel.target.findData(whole.id), -1)
        self.assertIn('Сохранённая точка:', panel.saved.text())
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        panel.face.setCurrentIndex(panel.face.findData(top_cap(graph, target)))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Обрезанная грань Безье', panel.face.currentText())
        self.assertIn('Новая точка:', panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        link, = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['source_vertex'], original['source_vertex'])
        self.assertEqual(link['id'], original['id'])
        self.assertEqual(link['target_face']['feature_id'], target.id)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.19, .53)[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_redefine_keeps_trim_vertex_and_plain_point_while_moving_sketch_extrusion(self):
        graph, receiver, _, _, tilted, pad, _, original_ids = redefine_design()
        links = graph.feature_step(receiver.id).parameters['links']
        trimmed = next(feature for feature in graph.features if feature.id == links[0]['target_face']['feature_id'])
        position = edge_source(.19, .64)
        source = vertex_source('Вершина у второй станции кромки', position)
        index = next(i for i, feature in enumerate(graph.features) if feature.id == receiver.id)
        graph = graph.inserting(index, [source])
        third, preview = project(graph, source, trimmed, position, 'bezier-subtrim')
        parameters = graph.feature_step(receiver.id).parameters
        graph.edit(receiver.id, parameters={**parameters, 'links': [*links, third]})
        plan = redefine_sketch_plane(graph, receiver.id, tilted.id, allow_reorient=True)
        self.assertEqual(plan.fixed_bezier_projection_points, (*original_ids, third['id']))
        self.assertEqual(plan.extrusions, (pad.name,))
        self.assertFalse(plan.reprojected_links)
        self.assertFalse(lost_projections(plan.graph, receiver.id))
        self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'][2]['source_vertex'],
                         third['source_vertex'])
        self.assert_point(preview.points[0], native_point(.19, .64)[0])
        self.assert_point(plan.graph.results[receiver.id].linked_points[2], native_point(.19, .64)[0])
        target = graph.results[tilted.id]
        self.assert_point(plan.graph.results[pad.id].center(),
                          target.from_local_coords((2., 2.))+target.z_dir*1.375)


class NativeBezierVertexPointerTest(TestCase):
    click_world = pointer_fixture.NativeEllipticPointViewportTest.click_world

    def test_pointer_selects_trimmed_bezier_cap_and_vertex_preview_cancel_and_one_undo(self):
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
        full, _, trim, _, seed, _, source, _, _, receiver, position = design()
        ids = {seed.id, source.id, trim.id, receiver.input_id, receiver.id}
        graph = FeatureGraph([step for step in full.features if step.id in ids])
        manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        view.edit_project_sketch(receiver)
        baseline = manager.history_edit_graph.to_data()
        self.plotter.camera_position = [(-22., -19., 27.), (5., 4., 0.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        camera = self.plotter.camera_position
        expected = native_point(.19, .53)[0]
        self.assertTrue(view.start_sketch_vertex_projection())
        panel = view.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        panel.target.setCurrentIndex(panel.target.findData(trim.id))
        QtTest.QTest.mouseClick(panel.pick_point, QtCore.Qt.LeftButton)
        self.assertEqual(panel.session.point_pick.source, source.id)
        self.click_world(position)
        self.assertEqual(panel.point.currentData(), vertex_index(graph, source, position), panel.message.text())
        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        self.assertIsNotNone(panel.session.face_pick.actor)
        self.click_world(native_point(.55, .46)[0])
        face = top_cap(graph, trim)
        self.assertEqual(panel.face.currentData(), face)
        self.assertIn('Обрезанная грань Безье', panel.face.currentText())
        self.assertIn('Ближайшая точка на обрезанной грани Безье', panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length, 2.e-8)
        self.assertEqual(self.plotter.camera_position, camera)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(panel.session.markers)
        self.assertIn('вдоль вектора нужна плоская грань', panel.message.text())
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('closest'))
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(view.start_sketch_vertex_projection())
        panel = view.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        panel.point.setCurrentIndex(panel.point.findData(vertex_index(graph, source, position)))
        panel.target.setCurrentIndex(panel.target.findData(trim.id))
        panel.face.setCurrentIndex(panel.face.findData(face))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        current, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual((current['direction_mode'], current[ROUND_VERTEX_FAMILY]),
                         (BEZIER_VERTEX_CLOSEST, 'bezier-subtrim'))
        self.assertLess((applied.results[receiver.id].linked_points[0]-expected).length, 2.e-8)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
