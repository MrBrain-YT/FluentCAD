"""Finite ellipse/elliptical-arc Coincident supports true motion around the geometry."""
import unittest

import numpy as np

from UI.model.constraints import ellipse_contact
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_drag import add_sketch_constraint, move_sketch_point
from UI.model.sketch_point_curve import curve_drag_projector


def scene(closed=True, *, other_frame=False):
    plane = Feature.create('Plane', 'datum_plane',
                           {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]} if other_frame else {})
    begin, end = (0., 360.) if closed else (305., 414.)
    ellipse = {'type': 'ellipse', 'center': 'center', 'radius_x': 3., 'radius_y': 7., 'rotation': 21.}
    if not closed:
        ellipse.update(is_closed=False, start_angle=begin, end_angle=end)
    def position(t):
        return ellipse_contact([2., 1.], 3., 7., 21., begin + (end - begin) * t)[0]
    sketch = Feature.create('Elliptic curve', 'planar_sketch', {
        'entities': [ellipse], 'points': {'center': [2., 1.], 'probe': (position(.31) + [.3, .2]).tolist()},
        'constraints': [{'kind': 'fixed', 'entities': ['center'], 'value': [2., 1.]}],
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch]), position


def attach(graph, sketch):
    return add_sketch_constraint(graph, sketch.id,
                                 {'kind': 'point_sliding_ellipse', 'entities': ['probe', ['@curve', 0]]})


class SlidingEllipseTest(unittest.TestCase):
    def test_exact_tilted_ellipse_and_finite_arc_crossing_zero(self):
        for closed in (True, False):
            with self.subTest(closed=closed):
                sketch, original, position = scene(closed, other_frame=True)
                attached = attach(original, sketch)
                state = attached.results[sketch.id].constraint_status
                self.assertEqual(state.degrees_of_freedom, 1)
                self.assertEqual(state.movable_points, {'probe'})
                for station in (0., .18, .75, .99, 1.):
                    moved = move_sketch_point(attached, sketch.id, 'probe', position(station))
                    changed = moved.results[sketch.id].constraint_status
                    np.testing.assert_allclose(changed.points['probe'], position(station), atol=1e-8)
                    np.testing.assert_allclose(changed.points['center'], [2., 1.], atol=1e-8)
                if not closed:
                    outside = position(1.22)
                    with self.assertRaises(ValueError):
                        move_sketch_point(attached, sketch.id, 'probe', outside)
                    projected = curve_drag_projector(attached, sketch.id, 'probe')(outside)
                    np.testing.assert_allclose(projected, position(1.), atol=1e-8)

    def test_curve_and_sliding_constraint_are_rebound_when_pasted(self):
        sketch, original, position = scene(False)
        source = attach(original, sketch)
        payload = capture_sketch_selection(source, sketch.id, [('entity', 0), ('point', 'probe')])
        self.assertEqual(payload.omitted_constraints, 0)
        plane = Feature.create('Target plane', 'datum_plane', {'origin': [3., 7., 1.], 'normal': [1., 0., 0.]})
        target = Feature.create('Paste target', 'planar_sketch', {'points': {'o': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.}]}, plane.id)
        pasted, selected = payload.paste(FeatureGraph([plane, target]), target.id, [12., 10.])
        _, new_point = selected[-1]
        entry = pasted.features[-1].parameters['constraints'][-1]
        self.assertEqual(entry['entities'], [new_point, ['@curve', 1]])
        state = pasted.results[target.id]
        center = state.constraint_status.points[state.entities[1]['center']]
        expected = position(.85) + center - [2., 1.]
        moved = move_sketch_point(pasted, target.id, new_point, expected)
        np.testing.assert_allclose(moved.results[target.id].constraint_status.points[new_point], expected, atol=1e-8)

    def test_canvas_coincident_is_valid_for_visible_ellipse_and_undo(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest
        from UI.model.profiles import indexed_sketch_edges

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, source, _ = scene()
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, source)
        manager.start_sketch_constraint('coincident')
        modifier = manager.sketch_modifier
        state = manager.history_edit_graph.results[sketch.id]
        hover(*state.constraint_status.points['probe'])
        manager._on_click()
        curve = indexed_sketch_edges(state.tools[0], tuple(state.plane.z_dir))[0][1]
        point = curve.position_at(.6)
        hover(point.X, point.Y)
        self.assertIsNotNone(modifier.candidate)
        manager._on_click()
        index = len(manager.history_edit_graph.features[-1].parameters['constraints']) - 1
        self.assertEqual(manager.history_constraint_labels[index][1], 'Point on Ellipse')
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), source.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
