"""Reviewed literal world-vector input in the actual native projection panel."""
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_planar_point_projection import design
from test_sketch_planar_vertex_projection import vertex_design
from UI.main.shell_language import ShellLanguage
from UI.model.sketch_planar_point_projection import PLANAR_POINT_VECTOR


class DirectedPointPanelTest(TestCase):
    def open(self, graph, receiver, vertex=False):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        self.addCleanup(manager.stop_sketch_modifier)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = self.fail
        owner.panel_inputs = SimpleNamespace(getItem=lambda _parent, _title, _label, entries, *_: (entries[1], True))
        self.assertTrue(owner.start_sketch_vertex_projection() if vertex else owner.start_sketch_surface_projection())
        return owner.sketch_modifier_panel, manager

    def choose(self, panel, source, item, target, face):
        for combo, value in ((panel.source, source.id), (panel.point, item), (panel.target, target.id), (panel.face, face)):
            index = combo.findData(value)
            self.assertGreater(index, 0)
            combo.setCurrentIndex(index)
        self.app.processEvents()

    def set_vector(self, direction, xyz):
        for field, component in zip(direction.components.values(), xyz, strict=True):
            field.setText(str(component))
        self.app.processEvents()

    def test_explicit_world_vector_preview_refuses_hole_reverse_and_stale_text_then_applies_one_point(self):
        graph, surface, source, receiver = design()
        baseline = graph.to_data()
        panel, manager = self.open(graph, receiver)
        session = manager.sketch_modifier
        self.choose(panel, source, 'mark', surface, 0)
        camera = manager.plotter.camera_position
        self.assertEqual(panel.direction.mode.currentData(), 'closest')
        self.assertTrue(panel.direction.world.isHidden())
        self.assertEqual(session.review[3], (4., 5., 0.))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertTrue(panel.direction.world.isVisible())
        self.assertFalse(panel.apply_button.isEnabled())  # default straight-down ray enters the hole
        self.assertIn('мимо материала', panel.message.text())
        self.assertFalse(session.markers)
        self.set_vector(panel.direction, ('-0,5', 0, -1))
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1]['direction_mode'], PLANAR_POINT_VECTOR)
        self.assertLess((cad.Vector(session.review[3])-cad.Vector(2.4, 5., 0.)).length, 2.e-8)
        self.assertIn('Точка вдоль вектора', panel.message.text())
        QtTest.QTest.mouseClick(panel.direction.flip, QtCore.Qt.LeftButton)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('не достигает', panel.message.text())
        QtTest.QTest.mouseClick(panel.direction.flip, QtCore.Qt.LeftButton)
        self.assertTrue(panel.apply_button.isEnabled())
        field = panel.direction.components['Z']
        field.setText('bad')
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('три конечных числа', panel.message.text())
        field.setText('-1')
        self.assertTrue(panel.apply_button.isEnabled())
        with QtCore.QSignalBlocker(field):
            field.setText('-2')
        self.assertFalse(panel.confirm())
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        field.setText('-1')
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(manager.plotter.camera_position, camera)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        self.assertEqual(applied.feature_step(receiver.id).parameters['links'][0]['direction_mode'], PLANAR_POINT_VECTOR)
        self.assertLess((applied.results[receiver.id].linked_points[0]-cad.Vector(2.4, 5., 0.)).length, 2.e-8)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())

    def test_vertex_panel_direction_can_keep_an_exact_point_without_a_link(self):
        graph, _, receiver, _, _, source = vertex_design()
        baseline = graph.to_data()
        panel, manager = self.open(graph, receiver, vertex=True)
        shape = graph.results[source.id]
        idx, = [i for i, v in enumerate(shape.vertices()) if (v.center()-cad.Vector(4.3, 5., 6.)).length < 1.e-7]
        bottom, = [i for i, face in enumerate(shape.faces()) if face.normal_at().Z < -.99]
        self.choose(panel, source, idx, source, bottom)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.set_vector(panel.direction, ('-0.5', '-0.5', -1))
        panel.keep_link.setChecked(False)
        self.assertTrue(panel.confirm())
        result = manager.history_edit_graph.results[receiver.id]
        self.assertFalse(result.linked_points)
        self.assertFalse(result.linked_edges)
        self.assertFalse(result.detached_edges)
        self.assertLess((result.detached_points[0]-cad.Vector(3.3, 4., 4.)).length, 2.e-8)
        self.assertEqual(len(result.detached_points), 1)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

    def test_native_construction_selector_disallows_future_axis_and_tracks_chosen_reference(self):
        from test_sketch_planar_point_axis_direction import design as axis_design
        from UI.model.sketch_planar_point_projection import PLANAR_POINT_AXIS_VECTOR

        graph, surface, source, receiver, datum, axis, _, later = axis_design()
        before = graph.to_data()
        panel, manager = self.open(graph, receiver)
        self.choose(panel, datum, '@construction-point', surface, 0)
        direction = panel.direction
        self.assertEqual(direction.mode.currentData(), 'closest')
        direction.mode.setCurrentIndex(direction.mode.findData('axis'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Выберите ранее созданное', panel.message.text())
        ids = [direction.axis_choice.itemData(index) for index in range(1, direction.axis_choice.count())]
        self.assertFalse(any(item['feature_id'] == later.id for item in ids))
        self.assertTrue(any(item['feature_id'] == source.input_id and item['axis'] == 'z' for item in ids))
        chosen, = [index for index, item in enumerate(ids, 1) if item['feature_id'] == axis.id]
        direction.axis_choice.setCurrentIndex(chosen)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertIn('X 2.400, Y 5.000, Z 0.000', panel.message.text())
        self.assertTrue(direction.world.isHidden())
        direction.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('не достигает', panel.message.text())
        direction.axis_reverse.setChecked(False)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        applied = manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], PLANAR_POINT_AXIS_VECTOR)
        self.assertEqual(link['direction_reference'], {'feature_id': axis.id, 'axis': 'axis', 'sense': 1})
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
