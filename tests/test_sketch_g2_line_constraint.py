"""Existing sketch shapes can share a finite endpoint with matched curvature."""
import unittest

import numpy as np

from test_sketch_curve_blend import derivative
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_drag import add_sketch_constraint
from UI.model.sketch_point_curve import has_v39_sketch_constraint


def scene(second='spline'):
    points = {'left': [-5., 0.], 'end': [0., 0.],
              'a': [.2, .15], 'b': [2., .1], 'c': [4., 1.4], 'd': [7., 4.]}
    curve = {'type': second, 'points': ['a', 'b', 'c', 'd']}
    if second == 'nurbs':
        curve.update(degree=3, knots=[2.] * 4 + [6.] * 4, weights=[1., .8, 1.25, 1.])
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Sketch', 'planar_sketch', {
        'entities': [{'type': 'line', 'points': ['left', 'end']}, curve],
        'points': points, 'constraints': [
            {'kind': 'fixed', 'entities': [name], 'value': points[name]} for name in ('left', 'end', 'd')],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch])


def entry(kind, *, curvature=True):
    ref = {'spline': ['a', 'b', 'c', 'd'], 'fit_spline': ['@fit', 'a', 'b', 'c', 'd'],
           'nurbs': ['@nurbs', 1]}[kind]
    return {'kind': 'curvature_spline_line' if curvature else 'tangent_spline_line',
            'entities': [ref, 'a', ['left', 'end'], 'end']}


class SketchG2LineTest(unittest.TestCase):
    def assertExactJoin(self, state, *, curvature=True):
        tangent = indexed_sketch_edges(state.tools[1], tuple(state.plane.z_dir))[0][1]
        point, direction, vector = derivative(tangent, 0)
        np.testing.assert_allclose(point, [0., 0., 0.], atol=1e-7)
        np.testing.assert_allclose(direction, [1., 0., 0.], atol=1e-7)
        if curvature:
            np.testing.assert_allclose(vector, [0., 0., 0.], atol=1e-7)
        return vector

    def test_exact_native_contacts_for_cubic_fit_and_weighted_nurbs(self):
        for kind in ('spline', 'fit_spline', 'nurbs'):
            with self.subTest(kind=kind):
                sketch, original = scene(kind)
                before = original.to_data()
                g1 = add_sketch_constraint(original, sketch.id, entry(kind, curvature=False))
                self.assertGreater(np.linalg.norm(self.assertExactJoin(g1.results[sketch.id], curvature=False)), .0001)
                g2 = add_sketch_constraint(original, sketch.id, entry(kind))
                self.assertExactJoin(g2.results[sketch.id])
                self.assertEqual(original.to_data(), before)
                self.assertTrue(has_v39_sketch_constraint({'feature_graph': g2.to_data()}))
                self.assertGreater(g2.results[sketch.id].constraint_status.degrees_of_freedom, 0)

    def test_curvature_uses_existing_endpoint_handle_on_fit_spline(self):
        sketch, original = scene('fit_spline')
        params = original.features[-1].parameters
        params['entities'][1]['fit_end_tangents'] = [[2.3, 0.], None]
        params['entities'][1]['fit_parameters'] = [0., .9, 2., 3.2]
        original.edit(sketch.id, parameters=params)
        joined = add_sketch_constraint(original, sketch.id, entry('fit_spline'))
        result = joined.results[sketch.id]
        self.assertExactJoin(result)
        self.assertEqual(result.entities[1]['fit_end_tangents'][0], [2.3, 0.])
        self.assertEqual(result.entities[1]['fit_parameters'], [0., .9, 2., 3.2])

    def test_invalid_finite_line_index_endpoint_are_not_accepted(self):
        sketch, original = scene()
        before = original.to_data()
        for relation in ({'kind': 'curvature_spline_line', 'entities': [['a', 'b', 'c', 'd'], 'a', ['left', 'c'], 'left']},
                         {'kind': 'curvature_spline_line', 'entities': [['a', 'b', 'c', 'd'], 'b', ['left', 'end'], 'end']}):
            with self.assertRaises(ValueError):
                add_sketch_constraint(original, sketch.id, relation)
        self.assertEqual(original.to_data(), before)

    def test_actual_curvature_tool_selects_line_end_and_shows_named_badge(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original = scene()
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, original)
        manager.start_sketch_constraint('curvature')
        session = manager.sketch_modifier
        hover(-.8, 0.)
        manager._on_click()
        self.assertEqual(session.selected[0][0].endpoint, 'end')
        state = original.results[sketch.id]
        point = indexed_sketch_edges(state.tools[1], tuple(state.plane.z_dir))[0][1].position_at(.22)
        hover(point.X, point.Y)
        self.assertIsNotNone(session.candidate)
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        manager._on_click()
        changed = manager.history_edit_graph
        self.assertExactJoin(changed.results[sketch.id])
        index = len(changed.features[-1].parameters['constraints']) - 1
        self.assertEqual(changed.features[-1].parameters['constraints'][-1], entry('spline'))
        self.assertIn(index, manager.history_constraint_labels)
        self.assertGreaterEqual(len(manager.history_constraint_sources[index]), 2)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
