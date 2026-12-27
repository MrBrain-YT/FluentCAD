"""A lost vertex may be replaced without changing its weighted target face."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_round_vertex_projection import RATIONAL_BEZIER_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
import test_cylindrical_point_projection_panel as fixture
from test_rational_bezier_vertex_links import design, vertex_index, vertex_project


class RationalBezierVertexRepairPanelTest(TestCase):
    def test_russian_repair_locks_target_and_replaces_only_the_vertex(self):
        graph, _, source, duplicate, target, whole, _, receiver, position, expected = design()
        original, _ = vertex_project(graph, source, target, position, 'rational-bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(source.id, input_id=duplicate.id)
        baseline = graph.to_data()
        owner, manager = fixture.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.target.isEnabled())
        self.assertFalse(panel.face.isEnabled())
        self.assertIsNone(panel.direction)
        self.assertEqual(panel.target.currentData(), target.id)
        self.assertEqual(panel.target.findData(whole.id), -1)
        self.assertIn('Сохранённая точка:', panel.saved.text())
        self.assertIn('Обрезанная рациональная грань Безье', panel.face.currentText())
        panel.source.setCurrentIndex(panel.source.findData(duplicate.id))
        index = vertex_index(graph, duplicate, position)
        panel.point.setCurrentIndex(panel.point.findData(index))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Новая точка:', panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)

        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        repaired = manager.history_edit_graph
        (replacement,) = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(replacement['id'], original['id'])
        self.assertEqual(replacement['source_id'], duplicate.id)
        self.assertEqual(replacement['target_face'], original['target_face'])
        self.assertEqual(replacement['direction_mode'], RATIONAL_BEZIER_VERTEX_CLOSEST)
        self.assertEqual(replacement[ROUND_VERTEX_FAMILY], 'rational-bezier-subtrim')
        self.assertFalse(lost_projections(repaired, receiver.id))
        self.assertLess((cad.Vector(repaired.results[receiver.id].linked_points[0])-expected).length, 2.e-8)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        self.assertFalse(manager._restore_constraint_change())
