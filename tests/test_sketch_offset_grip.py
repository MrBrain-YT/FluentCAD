"""Direct Offset distance dragging previews the perpendicular motion before Apply."""
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_offset import change_sketch_offset_distance, offset_source_name

from test_sketch_offset_edit import host_offset_editor, scene
import test_sketch_scene_constraints as viewport_fixture


class OffsetDistanceGripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, graph, sketch, name):
        manager, hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.report_status = manager.status_callback
        self.addCleanup(owner.window.close)
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_offset_distance(name))
        return manager, hover, panels[-1]

    def test_dragging_keeps_original_and_only_rebuilds_dependents_on_release(self):
        graph, sketch = scene()
        manager, hover, panel = self.viewport(graph, sketch, 'first')
        grip = panel.session.grip
        self.assertIsNotNone(grip.actor)
        np.testing.assert_allclose(grip.actor.GetPosition(), [0., 1., 0.])
        self.assertFalse(grip.actor.GetPickable())
        with patch('UI.model.sketch_offset_edit_session.change_sketch_offset_distance',
                   wraps=change_sketch_offset_distance) as rebuild:
            hover(0., 1.)
            manager._on_click()
            self.assertTrue(panel.session.dragging)
            hover(.35, -1.45)
            hover(.2, -1.8)
            self.assertLess(grip.actor.GetPosition()[1], -1.7)
            rebuild.assert_not_called()
            self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
            manager._finish_history_drag()
            self.assertEqual(rebuild.call_count, 1)
        self.assertAlmostEqual(float(panel.distance.text()), -1.8, delta=.04)
        self.assertIs(manager.history_edit_graph, graph)
        self.assertTrue(panel.apply_button.isEnabled())
        panel.apply_button.click()
        changed = manager.history_edit_graph
        self.assertAlmostEqual(changed.results[sketch.id].offset_edges[0][1].position_at(.5).Y, -1.8, delta=.04)
        self.assertIsNone(manager.sketch_modifier)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.app.processEvents()

    def test_formula_removes_grip_and_legacy_numeric_inches_are_not_double_converted(self):
        graph, sketch = scene()
        params = sketch.parameters
        params['offsets'][0]['distance'] = '2.54'  # model units, as saved before the live editor
        graph.edit(sketch.id, parameters=params)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.document_units = 'in'
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        panels = host_offset_editor(self, owner, manager)
        self.assertTrue(owner.edit_sketch_offset_distance('first'))
        panel = panels[-1]
        self.assertAlmostEqual(float(panel.distance.text()), .1)
        self.assertAlmostEqual(panel.session.grip.actor.GetPosition()[1], 2.54)

        panel.distance.setText('gap + .25')
        panel.refresh()
        self.assertIsNone(panel.session.grip.actor)
        self.assertFalse(panel.session.apply())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        panel.apply_button.click()
        entry, = manager.history_edit_graph.features[-1].parameters['offsets']
        self.assertEqual(entry['distance'], 'gap + .25')
        self.assertAlmostEqual(manager.history_edit_graph.results[sketch.id].offset_edges[0][1].position_at(.5).Y, 1.25)
        self.app.processEvents()

    def test_circle_inward_collapse_does_not_replace_the_pending_distance(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        circle = {'type': 'circle', 'center': 'origin', 'radius': 2.}
        sketch = Feature.create('Circle', 'planar_sketch', {
            'entities': [circle], 'points': {'origin': [0., 0.]},
            'offsets': [{'id': 'ring', 'closed': True, 'sources': [[offset_source_name(circle, 0), False]],
                         'distance': .5}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        manager, hover, panel = self.viewport(graph, sketch, 'ring')
        grip = panel.session.grip
        hover(*grip.actor.GetPosition()[:2])
        manager._on_click()
        self.assertTrue(panel.session.dragging)
        hover(*(grip.base + grip.normal * .9)[:2])
        hover(*(grip.base - grip.normal * 2.6)[:2])
        manager._finish_history_drag()
        self.assertEqual(panel.distance.text(), '0.5')
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIs(manager.history_edit_graph, graph)
        panel.done_button.click()
        self.assertIsNone(manager.sketch_modifier)
        self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
