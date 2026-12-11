"""Elliptical semi-axis dimensions share exact geometry with the constraint solver."""
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.constraints import arc_center_radius, ellipse_contact, spline_endpoint
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parametric_sketch import ellipse_radius_name
from UI.model.sketch_clipboard import capture_sketch_selection
from UI.model.sketch_dimensions import dimension_annotation, dimension_from_selection, update_sketch_dimension
from UI.model.sketch_drag import remove_sketch_constraint
from UI.model.sketch_move import transform_sketch_selection
from UI.model.sketch_scale import scale_sketch_selection
from UI.model.snapshot import load_snapshot, save_snapshot


def axis(ref_index, axis_name, center='c', *, value=0, side=1):
    return {'kind': 'ellipse_axis_radius', 'entities': [[center, ellipse_radius_name(ref_index, axis_name)]],
            'value': value, 'axis_side': side}


class EllipseSemiAxisTest(unittest.TestCase):
    def make_graph(self, *, closed=True, fixed=True):
        plane = Feature.create('Plane', 'datum_plane', {})
        center = [0., 0.]
        constraints = [{'kind': 'fixed', 'entities': ['c'], 'value': center}] if fixed else []
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'c': center},
            'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 'width', 'radius_y': 2,
                          'rotation': 30, 'is_closed': closed, 'end_angle': 220}],
            'constraints': constraints,
        }, plane.id)
        extrude = [Feature.create('Extrude', 'extrude', {'distance': 2}, sketch.id)] if closed else []
        return FeatureGraph([plane, sketch, *extrude], {'width': 4, 'radius': 5}), sketch.id

    def test_independent_axes_extrude_reference_delete_and_reopen(self):
        graph, sketch = self.make_graph()
        major, minor = axis(0, 'x'), axis(0, 'y', side=-1)
        state = graph.results[sketch].constraint_status
        self.assertEqual(state.degrees_of_freedom, 0)
        self.assertEqual(state.radii, {'@ellipse:x:0': 4., '@ellipse:y:0': 2.})
        changed = update_sketch_dimension(graph, sketch, major, 'radius + 1')
        changed = update_sketch_dimension(changed, sketch, minor, '7')
        state = changed.results[sketch].constraint_status
        self.assertEqual(state.radii, {'@ellipse:x:0': 6., '@ellipse:y:0': 7.})
        self.assertEqual(state.degrees_of_freedom, 0)
        self.assertAlmostEqual(changed.latest_solid.volume, 84 * math.pi, places=5)
        anchor, paths, label = dimension_annotation({**minor, 'value': 7}, state, {})
        np.testing.assert_allclose(paths[0][1], [3.5, -7 * math.sqrt(3) / 2])
        self.assertEqual(label, 'R7')
        self.assertNotEqual(tuple(anchor), tuple(paths[0][1]))

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'axes.fcad'
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.to_data(), changed.to_data())
        restored.set_parameters({'radius': 8, 'width': 4})
        self.assertAlmostEqual(restored.latest_solid.volume, 126 * math.pi, places=5)
        captured = update_sketch_dimension(restored, sketch, major, '', 1, driven=True, parameter_name='measuredX')
        self.assertAlmostEqual(captured.measurements[sketch]['measuredX'], 9)
        captured.set_parameters({'radius': 5, 'width': 6})
        self.assertAlmostEqual(captured.measurements[sketch]['measuredX'], 9)
        removed = remove_sketch_constraint(captured, sketch, 2)
        self.assertAlmostEqual(removed.latest_solid.volume, 126 * math.pi, places=5)

    def test_arc_and_spline_curvature_follow_solved_axes_and_limited_ellipse_rejects(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        for mode in ('typed_arc', 'generic_arc', 'typed_spline'):
            with self.subTest(mode=mode):
                if 'arc' in mode:
                    points = {'a': [2, 0], 'b': [4, 0], 'm': [3, 1], 'c': [0, 0]}
                    curve = {'type': 'arc', 'points': ['a', 'b', 'm']}
                    relation = ({'kind': 'curvature_arc_ellipse', 'entities': [['a', 'b', 'm'], 'b', 1], 'value': 0}
                                if mode == 'typed_arc' else
                                {'kind': 'curvature_curves', 'entities': [['@curve', 0], ['@curve', 1]], 'value': [1, 0]})
                else:
                    points = {'p0': [4, 0], 'p1': [4, .5], 'p2': [3.75, 1], 'p3': [3, 1.5], 'c': [0, 0]}
                    curve = {'type': 'spline', 'points': ['p0', 'p1', 'p2', 'p3']}
                    relation = {'kind': 'curvature_spline_ellipse',
                                'entities': [['p0', 'p1', 'p2', 'p3'], 'p0', 1], 'value': 0}
                sketch = Feature.create('Sketch', 'planar_sketch', {
                    'points': points,
                    'entities': [{**curve, 'construction': True},
                                 {'type': 'ellipse', 'center': 'c', 'radius_x': 4, 'radius_y': 2}],
                    'constraints': [{'kind': 'fixed', 'entities': ['c'], 'value': [0, 0]}, relation],
                }, plane.id)
                graph = FeatureGraph([plane, sketch])
                changed = update_sketch_dimension(graph, sketch.id, axis(1, 'x'), '5')
                state = changed.results[sketch.id].constraint_status
                point, _, curvature = ellipse_contact([0, 0], 5, 2, 0, 0)
                if 'arc' in mode:
                    center, radius = arc_center_radius(*(state.points[name] for name in ('a', 'b', 'm')))
                    endpoint, actual = state.points['b'], (center - state.points['b']) / radius**2
                else:
                    endpoint, _, actual = spline_endpoint([state.points[name] for name in curve['points']], 0)
                np.testing.assert_allclose(endpoint, point, atol=2e-6)
                np.testing.assert_allclose(actual, curvature, atol=2e-6)

        graph, sketch = self.make_graph(closed=False)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'full ellipse'):
            update_sketch_dimension(graph, sketch, axis(0, 'x'), '5')
        self.assertEqual(graph.to_data(), before)

    def test_clipboard_move_copy_and_scale_remap_live_axes(self):
        graph, sketch = self.make_graph(fixed=False)
        graph = update_sketch_dimension(graph, sketch, axis(0, 'x'), 'radius + 1')
        payload = capture_sketch_selection(graph, sketch, [('entity', 0)])
        inserted, _ = payload.paste(graph, sketch, [30, 0])
        self.assertIn('@ellipse:x:1', inserted.results[sketch].constraint_status.radii)
        self.assertEqual(inserted.results[sketch].constraint_status.radii['@ellipse:x:1'], 6.)
        self.assertEqual(inserted.features[1].parameters['constraints'][-1]['value'], 6.)
        duplicate = transform_sketch_selection(graph, sketch, [('entity', 0)], [30, 0], 90, True)
        self.assertEqual(duplicate.results[sketch].constraint_status.radii['@ellipse:x:1'], 6.)
        self.assertEqual(duplicate.features[1].parameters['constraints'][-1]['value'], 'radius + 1')
        scaled = scale_sketch_selection(graph, sketch, [('entity', 0)], [0, 0], 2)
        self.assertEqual(scaled.results[sketch].constraint_status.radii, {'@ellipse:x:0': 12., '@ellipse:y:0': 4.})

    def test_viewport_d_uses_rotated_minor_axis_and_edit_without_duplicate(self):
        graph, sketch = self.make_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(sketch)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)
        calls = []

        def value_editor(dimension, preview):
            calls.append(dimension['entities'][0][1])
            return preview(str(2 + len(calls)))

        def move(point, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 0., 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            if click:
                manager._on_click()

        manager.start_sketch_dimension('auto', value_editor)
        session = manager.sketch_modifier
        move((1, -math.sqrt(3)), True)
        self.assertEqual(session.pending['axis_side'], -1)
        self.assertEqual(session.pending['kind'], 'ellipse_axis_radius')
        actors = session.dimension_actors.actors
        move((1, -5))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((1, -5), True)
        move((1.5, -1.5 * math.sqrt(3)), True)
        self.assertEqual(calls, ['@ellipse:y:0', '@ellipse:y:0'])
        definition = session._sketch()[1]['constraints']
        self.assertEqual(len(definition), 2)
        self.assertEqual(definition[-1]['value'], 4.)

        manager.stop_sketch_modifier()
        authored = []

        def accept_authored(dimension, preview):
            authored.append(dimension['value'])
            return preview(str(dimension['value']))

        manager.start_sketch_dimension('ellipse_axis_radius', accept_authored)
        move((2 * math.sqrt(3), 2), True)
        move((6, 3), True)
        self.assertEqual(authored, ['width'])
        manager.history_edit_graph.set_parameters({'width': 8, 'radius': 5})
        self.assertEqual(manager.history_edit_graph.results[sketch].constraint_status.radii['@ellipse:x:0'], 8.)


if __name__ == '__main__':
    unittest.main()
