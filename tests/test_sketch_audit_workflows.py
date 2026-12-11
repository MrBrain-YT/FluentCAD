"""Public sketch parity workflows: circle dimension format and solver status in Browser."""

import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import convert_radial_dimension


class SketchAuditWorkflowsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def manager(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        return manager

    @staticmethod
    def circle_graph(*, named=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        dimension = {'kind': 'radius', 'entities': [['c', '@circle:0']], 'value': 'r + 1'}
        if named:
            dimension.update(driven=True, parameter_name='publishedRadius')
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'c': [1, 2]},
            'entities': [{'type': 'circle', 'center': 'c', 'radius': 3}],
            'constraints': [{'kind': 'fixed', 'entities': ['c'], 'value': [1, 2]}, dimension],
        }, plane.id)
        return sketch, FeatureGraph([plane, sketch], {'r': 2})

    def test_radius_to_diameter_in_actual_context_menu_preserves_formula_and_geometry(self):
        sketch, graph = self.circle_graph()
        manager = self.manager(graph)
        manager.start_history_sketch(sketch.id)
        manager.set_history_selection([('constraint', 1)])
        menu = QtWidgets.QMenu()
        layout = SimpleNamespace(action_manager=manager)
        LayoutManager.add_sketch_context_items(layout, menu)
        next(action for action in menu.actions() if action.text() == 'Show as Diameter').trigger()
        candidate = manager.history_edit_graph
        definition = candidate.features[-1].parameters['constraints'][1]
        self.assertEqual(definition['kind'], 'diameter')
        self.assertEqual(definition['value'], '(r + 1) * 2')
        state = candidate.results[sketch.id].constraint_status
        self.assertAlmostEqual(state.radii['@circle:0'], 3.)
        np.testing.assert_allclose(state.points['c'], [1., 2.])
        self.assertIn('⌀', manager.history_dimension_labels[1][1])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.features[-1].parameters['constraints'][1]['kind'], 'radius')
        self.assertTrue(manager.redo_solid())
        self.assertIn('⌀', manager.history_dimension_labels[1][1])
        candidate.set_parameters({'r': 4.})
        self.assertAlmostEqual(candidate.results[sketch.id].constraint_status.radii['@circle:0'], 5.)

    def test_diameter_of_arc_and_protected_reference_parameter(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [-2, 0], 'b': [2, 0], 'm': [0, 2]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
            'constraints': [{'kind': 'arc_radius', 'entities': [['a', 'b', 'm']], 'value': 2., 'driven': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        changed = convert_radial_dimension(graph, sketch.id, 0)
        definition, = changed.features[-1].parameters['constraints']
        self.assertEqual(definition['kind'], 'arc_diameter')
        self.assertTrue(definition['driven'])
        self.assertAlmostEqual(definition['value'], 4.)
        named, named_graph = self.circle_graph(named=True)
        with self.assertRaisesRegex(ValueError, 'reference parameter'):
            convert_radial_dimension(named_graph, named.id, 1)
        self.assertEqual(named_graph.measurements[named.id]['publishedRadius'], 3.)

    def test_browser_reports_solved_state_and_draft_tracks_transition(self):
        sketch, graph = self.circle_graph()
        manager = self.manager(graph)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        browser.refresh(manager)
        manager.sketch_annotations_callback = browser.set_sketch_annotations
        row = browser.object_rows[('sketch', sketch.id)]
        self.assertEqual(row.data(0, QtCore.Qt.AccessibleDescriptionRole), 'Fully constrained')
        constrained = row.icon(0).pixmap(32).toImage()

        manager.start_history_sketch(sketch.id)
        self.assertTrue(manager.delete_history_constraints([1]))
        self.assertEqual(row.data(0, QtCore.Qt.AccessibleDescriptionRole), '')
        self.assertNotEqual(row.icon(0).pixmap(32).toImage(), constrained)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(row.data(0, QtCore.Qt.AccessibleDescriptionRole), 'Fully constrained')
        manager.cancel_history_sketch()
        self.assertEqual(row.data(0, QtCore.Qt.AccessibleDescriptionRole), 'Fully constrained')


if __name__ == '__main__':
    unittest.main()
