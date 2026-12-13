"""Control point refinement preserves the exact rational curve, not its pole count."""
import unittest

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import nurbs_contact, nurbs_data
from UI.model.sketch_control_refine import elevate_control_degree, insert_control_knot, refine_control_graph


class SketchControlRefineTest(unittest.TestCase):
    def setUp(self):
        points = [(0., 0.), (2., 4.), (3., -2.), (6., 4.), (9., 2.), (10., 0.)]
        self.data = nurbs_data(points, 3, [0., 0., 0., 0., .18, .67, 1., 1., 1., 1.],
                                [1., .8, 1.3, .7, 1.9, 1.])

    def assertSameCurve(self, candidate):
        for t in np.linspace(0., 1., 31):
            np.testing.assert_allclose(nurbs_contact(*self.data, float(t)),
                                       nurbs_contact(*candidate, float(t)), atol=1e-8)

    def test_insert_preserves_rational_points_tangents_and_curvature(self):
        refined = insert_control_knot(*self.data, .51)
        self.assertEqual(len(refined[0]), len(self.data[0]) + 1)
        self.assertEqual(refined[1], 3)
        self.assertSameCurve(refined)
        repeated = insert_control_knot(*refined, .51)
        repeated = insert_control_knot(*repeated, .51)
        self.assertSameCurve(repeated)
        with self.assertRaisesRegex(ValueError, 'repeated'):
            insert_control_knot(*repeated, .51)

    def test_elevation_preserves_weighted_nonuniform_curve_and_rejects_bad_requests(self):
        refined = elevate_control_degree(*self.data, 5)
        self.assertEqual(refined[1], 5)
        self.assertGreater(len(refined[0]), len(self.data[0]))
        self.assertSameCurve(refined)
        for t in (0., 1., -1., np.nan):
            with self.assertRaises(ValueError):
                insert_control_knot(*self.data, t)
        with self.assertRaises(ValueError):
            elevate_control_degree(*self.data, 2)


    def test_graph_refinement_retains_named_endpoints_and_refuses_referenced_controls(self):
        points, degree, knots, weights = self.data
        names = [f'p{i}' for i in range(len(points))]
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {name: point.tolist() for name, point in zip(names, points)},
            'entities': [{'type': 'nurbs', 'points': names, 'degree': degree,
                          'knots': knots.tolist(), 'weights': weights.tolist()}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        before = graph.to_data()
        for options in ({'parameter': .4}, {'degree': 5}):
            candidate = refine_control_graph(graph, sketch.id, 0, **options)
            state = candidate.results[sketch.id]
            entity = state.entities[0]
            self.assertEqual((entity['points'][0], entity['points'][-1]), (names[0], names[-1]))
            self.assertGreater(len(entity['points']), len(names))
            self.assertSameCurve(([state.constraint_status.points[name] for name in entity['points']],
                                  entity['degree'], entity['knots'], entity['weights']))
        self.assertEqual(graph.to_data(), before)
        params = graph.features[-1].parameters
        params['constraints'] = [{'kind': 'fixed', 'entities': [names[2]], 'value': points[2].tolist()}]
        graph.edit(sketch.id, parameters=params)
        protected = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'independent'):
            refine_control_graph(graph, sketch.id, 0, degree=5)
        self.assertEqual(graph.to_data(), protected)


    def test_native_insertion_preview_and_degree_command_preserve_curve(self):
        from unittest.mock import patch
        import pyvista as pv
        from PySide6 import QtCore, QtTest, QtWidgets
        from test_sketch_fit_insert import PointerWidget
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        points, degree, knots, weights = self.data
        names = [f'p{i}' for i in range(len(points))]
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {name: point.tolist() for name, point in zip(names, points)},
            'entities': [{'type': 'nurbs', 'points': names, 'degree': degree,
                          'knots': knots.tolist(), 'weights': weights.tolist()}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (5., 1., 0.)
        plotter.camera.parallel_scale = 8.
        plotter.show(auto_close=False)
        widget = PointerWidget(manager)
        widget.show()
        self.addCleanup(widget.close)
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.start_sketch_move_command = lambda: None

        def command(label):
            manager.set_history_selection([('entity', 0)])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        x, y = nurbs_contact(*self.data, .45)[0]
        plotter.renderer.SetWorldPoint(x, y, 0., 1.)
        plotter.renderer.WorldToDisplay()
        px, py, _ = plotter.renderer.GetDisplayPoint()
        pixel = QtCore.QPoint(round(px), round(widget.height() - 1 - py))
        before = graph.to_data()
        for accept in (False, True):
            command('Insert Spline Control Point')
            session = manager.sketch_modifier
            self.assertIsNotNone(session)
            QtTest.QTest.mouseMove(widget, pixel + QtCore.QPoint(0, 3), 10)
            QtTest.QTest.mouseMove(widget, pixel, 10)
            self.assertIsNotNone(session.target)
            self.assertIn('refined_control_frame', plotter.actors)
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            if accept:
                QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton, pos=pixel)
                self.assertEqual(len(manager._constraint_changes), 1)
            else:
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertFalse(manager._constraint_changes)
            self.assertNotIn('refined_control_frame', plotter.actors)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            command('Increase Spline Degree…')
        state = manager.history_edit_graph.results[sketch.id]
        entry = state.entities[0]
        self.assertEqual(entry['degree'], 5)
        self.assertSameCurve(([state.constraint_status.points[name] for name in entry['points']],
                              entry['degree'], entry['knots'], entry['weights']))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[sketch.id].entities[0]['degree'], 3)


if __name__ == '__main__':
    unittest.main()
