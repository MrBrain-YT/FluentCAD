"""Bound the deviation of a real lower-degree spline before allowing the edit."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.interpolate import BSpline

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import nurbs_data
from UI.model.sketch_control_reduce import reduce_control_degree, reduce_control_graph
from UI.model.sketch_control_refine import elevate_control_degree
from UI.model.snapshot import load_snapshot, save_snapshot


def source():
    return nurbs_data([(0., 0.), (2., .4), (3., 1.), (5., 1.1), (7., .2), (8., -.2), (10., 0.)],
                      5, [3.] * 6 + [5.4] + [7.] * 6, [1., .81, 1.3, .97, .87, 1.1, 1.])


def position_and_derivative(data, station):
    points, degree, knots, weights = data
    curve = BSpline(knots, np.column_stack((points * weights[:, None], weights)), degree)
    h, dh = curve(station), curve(station, 1)
    point = h[..., :-1] / h[..., -1:]
    return point, (dh[..., :-1] - point * dh[..., -1:]) / h[..., -1:]


def scene(data):
    points, degree, knots, weights = data
    names = [f'p{i}' for i in range(len(points))]
    plane = Feature.create('Plane', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]})
    entity = {'type': 'nurbs', 'points': names, 'degree': degree, 'knots': knots.tolist(), 'weights': weights.tolist()}
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'points': {name: point.tolist() for name, point in zip(names, points)}, 'entities': [entity]
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


class ControlReduceTest(unittest.TestCase):
    def test_rational_nonuniform_fit_bounds_deviation_and_keeps_end_derivatives(self):
        old = source()
        result, bound = reduce_control_degree(*old, 1.)
        self.assertEqual(result[1], 3)
        self.assertLess(len(result[0]), len(old[0]))
        self.assertEqual(tuple(np.unique(result[2])), tuple(np.unique(old[2])))
        self.assertTrue(np.all(result[3] == 1.))
        ends = old[2][[0, -1]]
        np.testing.assert_allclose(position_and_derivative(old, ends), position_and_derivative(result, ends),
                                   atol=1e-10)
        stations = np.linspace(*ends, 2049)
        actual = np.linalg.norm(position_and_derivative(old, stations)[0] -
                                position_and_derivative(result, stations)[0], axis=1)
        self.assertGreater(float(actual.max()), .001)
        self.assertLessEqual(float(actual.max()), bound + 1e-12)
        self.assertLessEqual(bound, 1.)
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            reduce_control_degree(*old, float(actual.max()) / 2)

    def test_cubic_elevated_to_five_can_be_reduced_at_tight_tolerance(self):
        old = nurbs_data([(0., 0.), (2., 4.), (5., -2.), (6., 0.), (9., 7.)],
                         3, [0.] * 4 + [.42] + [1.] * 4)
        quintic = elevate_control_degree(*old, 5)
        result, bound = reduce_control_degree(*quintic, 1e-7)
        self.assertLess(bound, 1e-9)
        np.testing.assert_allclose(result[0], old[0], atol=1e-10)
        np.testing.assert_allclose(result[2], old[2], atol=1e-12)
        with self.assertRaises(ValueError):
            reduce_control_degree(*old, 1.)

    def test_repeated_knot_nonxy_native_graph_and_snapshot(self):
        points, degree, knots, weights = source()
        multi = BSpline(knots, np.column_stack((points * weights[:, None], weights)), degree).insert_knot(5.4, 3)
        original = nurbs_data(multi.c[:, :-1] / multi.c[:, -1:], degree, multi.t, multi.c[:, -1])
        sketch, graph = scene(original)
        before = graph.to_data()
        reduced, bound = reduce_control_graph(graph, sketch.id, 0, 1.)
        state = reduced.results[sketch.id]
        self.assertEqual(graph.to_data(), before)
        self.assertTrue(all(abs(p[1] - state.plane.origin.Y) < 1e-8 for p in state.tools[0].points))
        original_entry, entry = graph.results[sketch.id].entities[0], state.entities[0]
        self.assertEqual((entry['points'][0], entry['points'][-1]),
                         (original_entry['points'][0], original_entry['points'][-1]))
        self.assertEqual(entry['knots'].count(5.4), 2)
        self.assertLessEqual(bound, 1.)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'reduced.fcad'
            save_snapshot(path, None, [], [], feature_graph=reduced)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.to_data(), reduced.to_data())

    def test_context_limit_preview_cancel_confirm_undo_and_tight_rejection(self):
        from unittest.mock import Mock, patch
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.document_units = 'cm'
        manager.status_callback = Mock()
        sketch, graph = scene(source())
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.start_sketch_move_command = lambda: None
        owner.panel_inputs = Mock()

        def run():
            manager.set_history_selection([('entity', 0)])
            menu = QtWidgets.QMenu(owner.window)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == 'Reduce Spline Degree…').trigger()

        before = graph.to_data()
        owner.panel_inputs.getText.return_value = ('0.00001', True)
        with patch.object(QtWidgets.QMessageBox, 'question') as preview:
            run()
            preview.assert_not_called()
        self.assertIn('exceeds', manager.status_callback.call_args.args[0])
        self.assertFalse(manager._constraint_changes)

        owner.panel_inputs.getText.return_value = ('0,1', True)
        for response in (QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes):
            def ask(*args):
                self.assertIn(' cm', args[2])
                self.assertEqual(manager.history_edit_graph.to_data(), before)
                self.assertFalse(manager._constraint_changes)
                return response
            with patch.object(QtWidgets.QMessageBox, 'question', side_effect=ask) as preview:
                run()
                preview.assert_called_once()
            if response == QtWidgets.QMessageBox.No:
                self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertEqual(manager.history_edit_graph.results[sketch.id].entities[0]['degree'], 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
