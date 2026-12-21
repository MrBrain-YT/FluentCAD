"""Verify sketch status colors on the actual editing actors."""

import unittest

import pyvista as pv

from UI.model.ActionManager import ActionManager, SELECTION_COLOR
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.constraints import Constraint, solve_constraints
from UI.model.sketch_curve_status import SketchCurveStatus
from UI.model.sketch_links import make_sketch_link
from test_sketch_ellipse_dimensions import axis


class SketchCurveStatusTest(unittest.TestCase):
    def test_conflict_and_missing_solver_variables_never_look_constrained(self):
        points = {'a': (0., 0.), 'b': (1., 0.)}
        a = Constraint('fixed', ('a',), points['a'])
        inconsistent = Constraint('fixed', ('a',), (3., 0.))
        ref = ('line', ('a', 'b'))
        result = solve_constraints(points, {}, [a, inconsistent])
        self.assertEqual(result.status, 'conflict')
        self.assertEqual(SketchCurveStatus(result, []).classify({}, 0, ref), 'unknown')
        state = solve_constraints({'a': (0., 0.)}, {}, [a])
        self.assertEqual(SketchCurveStatus(state, []).classify({}, 0, ref), 'unknown')


class SketchCurveStatusViewportTest(unittest.TestCase):
    def make_viewport(self, graph, sketch_id):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True)
        plotter.set_background('#f3f5f7')
        manager.start_history_sketch(sketch_id)
        return manager

    def assert_actor_color(self, actor, code):
        actual = actor.GetProperty().GetColor()
        for channel, expected in zip(actual, pv.Color(code).float_rgb):
            self.assertAlmostEqual(channel, expected, places=5)

    def edges(self, manager):
        return {key[:2]: actor for actor, key in manager.history_segment_actors.items()
                if key[0] >= 0}

    def test_mobile_solved_fixed_and_linked_geometry_differ_on_same_canvas(self):
        cylinder = Feature.create('Cylinder', 'primitive', {
            'type': 'cylinder', 'dimensions': [2, 8],
        })
        plane = Feature.create('Plane', 'datum_plane', {})
        prefix = FeatureGraph([cylinder, plane])
        link, _ = make_sketch_link('intersect', 'body', cylinder.id, prefix.results[cylinder.id], 0,
                               prefix.body_names[cylinder.id], prefix.results[plane.id])
        points = {
            'a': [5, 0], 'b': [8, 0], 'c': [5, 2], 'd': [8, 2], 'e': [5, 4], 'f': [8, 4],
        }
        sketch = Feature.create('Color regression', 'planar_sketch', {
            'points': points,
            'entities': [{'type': 'line', 'points': list(pair)} for pair in ('ab', 'cd', 'ef')],
            'constraints': [
                {'kind': 'fixed', 'entities': ['c'], 'value': points['c']},
                {'kind': 'fixed', 'entities': ['d'], 'value': points['d']},
                {'kind': 'fixed_curve', 'entities': [['e', 'f']], 'value': [points['e'], points['f']]},
            ],
            'links': [link],
        }, plane.id)
        graph = FeatureGraph([cylinder, plane, sketch])
        m = self.make_viewport(graph, sketch.id)
        edges = self.edges(m)
        self.assertEqual(m.history_free_curves, {(0, 0)})
        self.assertEqual(m.history_solved_curves, {(1, 0), (2, 0)})
        self.assertEqual(m.history_fixed_curves, {(2, 0)})
        self.assert_actor_color(edges[0, 0], '#155291')
        self.assert_actor_color(edges[1, 0], '#242424')
        self.assert_actor_color(edges[2, 0], '#54bc79')
        linked_edges = [a for a, record in m.history_segment_actors.items()
                        if record[0] < 0 and a in m.history_link_actors]
        self.assertEqual(len(linked_edges), 1)
        self.assert_actor_color(linked_edges[0], '#8c4ac0')
        m.set_history_selection([('entity', 2), ('link', link['id'])], render=False)
        self.assert_actor_color(edges[2, 0], SELECTION_COLOR)
        self.assert_actor_color(linked_edges[0], SELECTION_COLOR)
        m.set_history_selection([], render=False)
        self.assert_actor_color(edges[2, 0], '#54bc79')
        self.assert_actor_color(linked_edges[0], '#8c4ac0')
        m.plotter.set_background('#18202d')
        m.render_history_sketch()
        # Solved geometry is light on a dark canvas, not illegibly black.
        self.assert_actor_color(self.edges(m)[1, 0], '#d0dbe7')
        m.set_sketch_display('projected', False)
        self.assertTrue(m.history_link_actors)
        self.assertTrue(all(not a.GetVisibility() for a in m.history_link_actors))
        self.assertEqual(m.history_edit_graph.to_data(), graph.to_data())

    def test_ellipse_needs_two_driving_axes_and_a_nonmoving_center(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [0, 0], 'b': [12, 0], 'c': [24, 0]}
        sketch = Feature.create('Ellipse statuses', 'planar_sketch', {
            'points': points,
            'entities': [{'type': 'ellipse', 'center': center, 'radius_x': 4,
                          'radius_y': 2, 'rotation': 30} for center in points],
            'constraints': [
                {'kind': 'fixed', 'entities': ['a'], 'value': points['a']},
                {'kind': 'fixed', 'entities': ['b'], 'value': points['b']},
                axis(0, 'x', 'a', value=4), axis(0, 'y', 'a', value=2),
                axis(1, 'x', 'b', value=4),
                {**axis(1, 'y', 'b', value=2), 'driven': True},
                axis(2, 'x', 'c', value=4), axis(2, 'y', 'c', value=2),
            ],
        }, plane.id)
        m = self.make_viewport(FeatureGraph([plane, sketch]), sketch.id)
        self.assertEqual(m.history_solved_curves, {(0, 0)})
        self.assertEqual(m.history_free_curves, {(2, 0)})
        self.assertEqual(m.history_fixed_curves, set())
        self.assert_actor_color(self.edges(m)[0, 0], '#242424')
        self.assert_actor_color(self.edges(m)[1, 0], '#155291')
        self.assert_actor_color(self.edges(m)[2, 0], '#155291')


if __name__ == '__main__':
    unittest.main()
