"""Native curve deletion previews only impossible rules and preserves other geometry."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_delete_curve import plan_curve_deletion
from UI.model.sketch_links import make_sketch_link


class DeleteNativeCurveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [7, 0], 'c': [0, 4], 'd': [7, 3], 'p': [12, 0]},
            'entities': [{'type': 'line', 'points': refs} for refs in (['a', 'b'], ['a', 'c'], ['b', 'd'])]
                        + [{'type': 'circle', 'center': 'p', 'radius': 2.}],
            'constraints': [
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
                {'kind': 'vertical', 'entities': [['a', 'c']]},
                {'kind': 'distance', 'entities': ['a', 'b'], 'value': 7.},
                {'kind': 'radius', 'entities': [['p', '@circle:3']], 'value': 2.},
            ],
        }, plane.id)
        return FeatureGraph([plane, sketch]), sketch.id

    def test_only_impossible_direct_curve_constraint_is_removed(self):
        graph, sketch = self.fixture()
        initial = graph.to_data()
        plan = plan_curve_deletion(graph, sketch, 0)
        self.assertEqual(graph.to_data(), initial)
        self.assertEqual([item['kind'] for item in plan.removed], ['horizontal'])
        params = plan.graph.features[-1].parameters
        self.assertEqual(len(params['entities']), 3)
        self.assertEqual([item['kind'] for item in params['constraints']], ['vertical', 'distance', 'radius'])
        self.assertEqual(params['constraints'][-1]['entities'], [['p', '@circle:2']])
        for name, point in graph.results[sketch].constraint_status.points.items():
            np.testing.assert_array_equal(plan.graph.results[sketch].constraint_status.points[name], point)

    def test_circle_and_arc_deletion_remove_only_their_named_rules(self):
        graph, sketch = self.fixture()
        plan = plan_curve_deletion(graph, sketch, 3)
        self.assertEqual([item['kind'] for item in plan.removed], ['radius'])
        self.assertNotIn('p', plan.graph.features[-1].parameters['points'])

        plane = Feature.create('Plane', 'datum_plane', {})
        arc = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [-2, 0], 'b': [2, 0], 'm': [0, 2]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
            'constraints': [{'kind': 'arc_radius', 'entities': [['a', 'b', 'm']], 'value': 2.}],
        }, plane.id)
        arc_graph = FeatureGraph([plane, arc])
        plan = plan_curve_deletion(arc_graph, arc.id, 0)
        self.assertEqual([item['kind'] for item in plan.removed], ['arc_radius'])
        self.assertFalse(plan.graph.features[-1].parameters['entities'])
        self.assertIsNone(plan.graph.results[arc.id].constraint_status)

    def test_extrusion_projection_and_published_expression_refuse_transactionally(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        rectangle = Feature.create('Rectangle', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0], 'c': [4, 2], 'd': [0, 2]},
            'entities': [{'type': 'line', 'points': pair} for pair in
                         (['a', 'b'], ['b', 'c'], ['c', 'd'], ['d', 'a'])],
        }, plane.id)
        source = FeatureGraph([plane, rectangle])
        key, = source.results[rectangle.id].profile_keys
        extrusion = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, rectangle.id)
        graph = FeatureGraph([plane, rectangle, extrusion])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'dependency|downstream'):
            plan_curve_deletion(graph, rectangle.id, 0)
        self.assertEqual(graph.to_data(), before)

        refs, _ = make_sketch_link('project', 'sketch_curve', rectangle.id, source.results[rectangle.id],
                                   0, None, cad.Plane.XY)
        projected = Feature.create('Projected', 'planar_sketch', {'entities': [], 'links': [refs]}, plane.id)
        graph = FeatureGraph([plane, rectangle, projected])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'projected link'):
            plan_curve_deletion(graph, rectangle.id, 0)
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(graph.link_issues)

        line = Feature.create('Length provider', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'distance', 'entities': ['a', 'b'], 'value': 4., 'driven': True,
                             'parameter_name': 'span'}],
        }, plane.id)
        uses_length = Feature.create('Parametric Extrude', 'extrude', {'distance': 'span'}, rectangle.id)
        graph = FeatureGraph([plane, line, rectangle, uses_length])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'dependency.*Parametric Extrude'):
            plan_curve_deletion(graph, line.id, 0)
        self.assertEqual(graph.to_data(), before)

    def test_native_delete_shortcut_shows_real_confirm_cancel_and_one_undo(self):
        graph, sketch = self.fixture()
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
        owner.window = owner.plotter = QtWidgets.QWidget()
        owner.window.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.window.show()
        owner.window.activateWindow()
        owner.window.setFocus()
        self.addCleanup(owner.window.close)
        owner.report_status = manager.status_callback
        owner.start_sketch_move_command = lambda: None
        owner.shortcuts, owner.shortcut_registry = [], {}
        settings = TemporaryDirectory()
        self.addCleanup(settings.cleanup)
        owner.settings = QtCore.QSettings(str(Path(settings.name) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        owner.register_constraint_delete_shortcut()
        self.app.processEvents()
        renderer = plotter.renderer
        renderer.SetWorldPoint(3.5, 0, 0, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        self.assertEqual(manager.history_selection, ('entity', 0))
        dialogs = []

        def answer(button):
            box = self.app.activeModalWidget()
            unchanged = manager.history_edit_graph.to_data() == graph.to_data()
            dialogs.append((box.text(), box.defaultButton().text(), unchanged))
            box.button(button).click()

        QtCore.QTimer.singleShot(10, lambda: answer(QtWidgets.QMessageBox.Cancel))
        QtTest.QTest.keyClick(owner.window, QtCore.Qt.Key_Delete)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertEqual(manager._constraint_changes, [])
        self.assertIn('Horizontal', dialogs[0][0])
        self.assertEqual(dialogs[0][1], 'Cancel')
        self.assertTrue(dialogs[0][2])

        menu = QtWidgets.QMenu()
        owner.add_sketch_context_items(menu)
        delete = next(action for action in menu.actions() if action.text() == 'Delete element')
        QtCore.QTimer.singleShot(10, lambda: answer(QtWidgets.QMessageBox.Yes))
        delete.trigger()
        self.assertTrue(dialogs[1][2])
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertEqual(len(manager.history_edit_graph.features[-1].parameters['entities']), 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
