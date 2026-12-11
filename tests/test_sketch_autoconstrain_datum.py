"""True, reviewable datum dimensions on only the selected sketch points."""
import os
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_autoconstrain_datum import datum_dimensions, solve_datum_dimensions
from UI.model.sketch_dimensions import update_sketch_dimension


class AutoConstrainFromDatumTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [1, 2], 'b': [6, 4], 'c': [-2, 5], 'unselected': [-5, -1]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['a', 'c']}],
            'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [1, 2]},
                            {'kind': 'horizontal_distance', 'entities': ['b', 'a'], 'value': -5.}],
        }, plane.id)
        return FeatureGraph([plane, sketch]), sketch.id

    def viewport(self, graph, sketch):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.report_status = manager.status_callback
        owner.update_tool_state = lambda: None
        self.panels = []

        def show(panel):
            self.panels.append(panel)
            panel.session = manager.sketch_modifier
            panel.show()
            self.addCleanup(panel.close)

        owner.show_sketch_modifier_panel = show
        return owner, manager

    def test_ranked_measured_x_y_previews_preserve_pose_and_are_truly_driving(self):
        graph, sketch = self.fixture()
        state = graph.results[sketch].constraint_status
        proposals = datum_dimensions(state, 'a', ['a', 'b', 'b', 'c'])
        self.assertEqual(len(proposals), 4)
        solved, accepted = solve_datum_dimensions(graph, sketch, proposals)
        self.assertEqual([(item.kind, item.target, item.value) for item in accepted],
                         [('horizontal_distance', 'c', -3.), ('vertical_distance', 'c', 3.),
                          ('vertical_distance', 'b', 2.)])
        result = solved.results[sketch].constraint_status
        self.assertEqual(result.degrees_of_freedom, state.degrees_of_freedom - 3)
        for point, position in state.points.items():
            np.testing.assert_allclose(result.points[point], position)
        entry = solved.features[-1].parameters['constraints'][-1]
        next_graph = update_sketch_dimension(solved, sketch, entry, '3', 4)
        changed = next_graph.results[sketch].constraint_status
        np.testing.assert_allclose(changed.points['a'], [1, 2])
        np.testing.assert_allclose(changed.points['b'], [6, 5])
        np.testing.assert_allclose(changed.points['unselected'], [-5, -1])

    def test_explicit_datum_and_checkbox_subset_commit_one_undo_step(self):
        graph, sketch = self.fixture()
        owner, manager = self.viewport(graph, sketch)
        manager.set_history_selection([('point', name) for name in ('a', 'b', 'c')])
        self.assertTrue(owner.start_sketch_autoconstrain_from_datum())
        panel = self.panels[-1]
        session = manager.sketch_modifier
        self.assertIsNone(session.datum)
        self.assertEqual(session.preview, [])
        self.assertFalse(panel.apply_button.isEnabled())
        datum = panel.findChild(QtWidgets.QComboBox)
        datum.setCurrentIndex(datum.findData('b'))
        self.assertTrue(all(item.datum == 'b' for item in session.accepted))
        datum.setCurrentIndex(datum.findData('a'))
        self.app.processEvents()
        self.assertEqual(len(session.accepted), 3)
        self.assertEqual(len(session.preview), 7)  # datum point plus three dimensions
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertFalse(session.apply())
        for toggle in panel.findChildren(QtWidgets.QCheckBox):
            if not toggle.isHidden():
                toggle.setChecked(toggle.text() == 'Vertical · a → b')
        self.assertEqual([item.target for item in session.accepted], ['b'])
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        applied = manager.history_edit_graph.features[-1].parameters['constraints']
        self.assertEqual(len(applied), 3)
        self.assertEqual(applied[-1]['entities'], ['a', 'b'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

    def test_one_point_or_cancellation_never_constrains_other_geometry(self):
        graph, sketch = self.fixture()
        owner, manager = self.viewport(graph, sketch)
        manager.set_history_selection([('point', 'a')])
        self.assertFalse(owner.start_sketch_autoconstrain_from_datum())
        manager.set_history_selection([('point', 'a'), ('point', 'c')])
        self.assertTrue(owner.start_sketch_autoconstrain_from_datum())
        panel = self.panels[-1]
        datum = panel.findChild(QtWidgets.QComboBox)
        datum.setCurrentIndex(datum.findData('a'))
        self.assertEqual({item.target for item in manager.sketch_modifier.accepted}, {'c'})
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertEqual(manager._constraint_changes, [])


if __name__ == '__main__':
    unittest.main()
