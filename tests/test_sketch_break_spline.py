"""Finite Bézier and rational NURBS Break keep the exact CAD curve and editable join."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from scipy.interpolate import BSpline

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_break import break_intersections, break_sketch_segment
from UI.model.sketch_break_spline import split_control_spline
from UI.model.sketch_drag import move_sketch_point
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind, *, with_profile=False, with_snap=False, nonxy=False):
    plane = Feature.create('Plane', 'datum_plane',
                           {'origin': [7., 8., 9.], 'normal': [0., 1., 0.]} if nonxy else {})
    points = {'A': [-5., 0.], 'B': [-2., 4.], 'C': [2., 4.], 'D': [6., 0.]}
    curve = {'type': kind, 'points': list(points)}
    if kind == 'nurbs':
        points.update({'E': [7., 3.], 'F': [8., 0.]})
        curve.update(points=list(points), degree=3, weights=[1., .54, 1.8, .83, 1.4, 1.2],
                     knots=[2.] * 4 + [3., 5.] + [7.] * 4)
    entities = [curve]
    if with_profile:
        entities.append({'type': 'line', 'points': [curve['points'][-1], curve['points'][0]]})
    if with_snap:
        points.update({'P': [1., -2.], 'Q': [1., 10.]})
        entities.append({'type': 'line', 'points': ['P', 'Q'], 'construction': True})
    sketch = Feature.create('Spline', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    graph = FeatureGraph([plane, sketch])
    if with_profile:
        key, = graph.results[sketch.id].profile_keys
        extrude = Feature.create('Existing extrusion', 'extrude', {'distance': 2., 'profile_key': key}, sketch.id)
        graph = FeatureGraph([*graph.features, extrude], previous=graph)
    return sketch, graph


def edge(sketch, index):
    return indexed_sketch_edges(sketch.tools[index], tuple(sketch.plane.z_dir))[0][1]


def local_point(sketch, world):
    point = sketch.plane.to_local_coords(world)
    return [point.X, point.Y]


def authored(source, s):
    adaptor = source.geom_adaptor()
    begin, end = adaptor.FirstParameter(), adaptor.LastParameter()
    return adaptor.Value(begin + s * (end - begin)).Coord()


def evaluate(data, fractions):
    points, degree, knots, weights = data
    values = BSpline(knots, np.column_stack((points * weights[:, None], weights)), degree)(fractions)
    return values[..., :-1] / values[..., -1:]


class ExactSplineBreakTest(unittest.TestCase):
    def test_exact_split_including_existing_repeated_knots_with_nonunit_weights(self):
        points = np.array([[0., 0.], [1., 3.], [3., 2.], [4., 4.], [8., -3.], [11., 0.], [15., 4.]])
        knots = np.array([4.]*4 + [5., 5., 8.] + [9.]*4)
        weights = np.array([.7, 1., 2.3, .64, .82, 1.4, 2.])
        data = points, 3, knots, weights
        samples = np.linspace(0., 1., 121)
        for t in (.05, .2, .37, .8, .95):
            with self.subTest(t=t):
                left, right = split_control_spline(data, t)
                for section, (a, b) in ((left, (0., t)), (right, (t, 1.))):
                    np.testing.assert_allclose(evaluate(section, samples), evaluate(data, 4. + 5. * (a + (b-a)*samples)),
                                               atol=1e-8)
                    self.assertTrue(np.all(section[-1] > 0.))
                np.testing.assert_allclose(left[0][-1], right[0][0], atol=1e-10)

    def test_native_curve_and_profile_remain_exact_and_join_is_editable(self):
        for kind in ('spline', 'nurbs'):
            with self.subTest(kind=kind):
                sketch, original = design(kind, with_profile=True, nonxy=True)
                source = original.results[sketch.id]
                original_edge = edge(source, 0)
                picked = authored(original_edge, .34)
                candidate, name = break_sketch_segment(original, sketch.id, 0, 0, local_point(source, picked))
                state = candidate.results[sketch.id]
                self.assertEqual(len(state.profiles), 1)
                from UI.model.sketch_break import _verified_area
                from OCP.BRepGProp import BRepGProp
                from OCP.GProp import GProp_GProps

                def volume(shape):
                    props = GProp_GProps()
                    BRepGProp.VolumePropertiesGK_s(shape.wrapped, props, 1e-9, True, True, False, False, False)
                    return props.Mass()

                self.assertAlmostEqual(_verified_area(source.profiles[0]), _verified_area(state.profiles[0]), places=7)
                self.assertAlmostEqual(volume(original.latest_solid), volume(candidate.latest_solid), delta=1e-5)
                self.assertEqual(candidate.features[-1].parameters['profile_key'], state.profile_keys[0])
                left, right = state.entities[0], state.entities[-1]
                self.assertEqual(left['type'], kind)
                self.assertEqual(right['type'], kind)
                self.assertEqual(left['points'][0], source.entities[0]['points'][0])
                self.assertEqual(right['points'][-1], source.entities[0]['points'][-1])
                self.assertEqual(left['points'][-1], name)
                self.assertEqual(right['points'][0], name)
                for idx, (a, b) in ((0, (0., .34)), (len(state.entities) - 1, (.34, 1.))):
                    part = edge(state, idx)
                    for t in np.linspace(0., 1., 25):
                        np.testing.assert_allclose(authored(part, t), authored(original_edge, a + (b-a)*t), atol=1e-7)
                move = state.constraint_status.points[name] + [.05, .2]
                moved = move_sketch_point(candidate, sketch.id, name, move)
                result = moved.results[sketch.id]
                np.testing.assert_allclose(local_point(result, authored(edge(result, 0), 1.)), move, atol=1e-8)
                np.testing.assert_allclose(local_point(result, authored(edge(result, len(result.entities)-1), 0.)),
                                           move, atol=1e-8)

    def test_fit_with_edited_derivatives_splits_exactly_across_authored_spans(self):
        from UI.model.sketch_break_spline import break_spline_at_points
        from UI.model.sketch_fit_geometry import local_fit_curve

        sketch, original = design('fit_spline', nonxy=True)
        params = original.features[-1].parameters
        definition = params['entities'][0]
        definition.update(fit_parameters=[0., .83, 2.2, 4.1], fit_curvatures=[.11, None],
                          fit_interior_tangents=[None, [3.7, -.35]])
        original.edit(sketch.id, parameters=params)
        source = original.results[sketch.id]
        local = local_fit_curve([source.constraint_status.points[name] for name in definition['points']], definition)
        cuts = [(0, local(.55)), (2, local(3.2))]
        candidate, joints = break_spline_at_points(original, sketch.id, 0, cuts)
        result = candidate.results[sketch.id]
        self.assertEqual(len(joints), 2)
        self.assertEqual([entity['type'] for entity in result.entities], ['nurbs'] * 3)
        self.assertEqual(result.entities[0]['points'][0], 'A')
        self.assertEqual(result.entities[-1]['points'][-1], 'D')
        for idx, (a, b) in enumerate(((0., .55), (.55, 3.2), (3.2, 4.1))):
            native = edge(result, idx)
            for u in np.linspace(0., 1., 31):
                actual = local_point(result, authored(native, u))
                np.testing.assert_allclose(actual, local(a + (b-a)*u), atol=1e-8)
            if idx < len(joints):
                self.assertEqual(result.entities[idx]['points'][-1], joints[idx])
                self.assertEqual(result.entities[idx+1]['points'][0], joints[idx])
        self.assertTrue(all(name not in result.constraint_status.points for name in ('B', 'C')))
        with self.assertRaisesRegex(ValueError, 'distinct'):
            break_spline_at_points(original, sketch.id, 0, [cuts[0], cuts[0]])

    def test_two_exact_intersections_bound_middle_segment_in_one_click_and_undo(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original = design('spline')
        params = original.features[-1].parameters
        for label, x in (('L', -2.), ('R', 3.)):
            params['points'][label+'0'] = [x, -2.]
            params['points'][label+'1'] = [x, 7.]
            params['entities'].append({'type': 'line', 'points': [label+'0', label+'1'], 'construction': True})
        original.edit(sketch.id, parameters=params)
        state = original.results[sketch.id]
        source = edge(state, 0)
        exact = sorted(break_intersections(state, 0, 0, source, [edge(state, 1), edge(state, 2)]),
                       key=lambda point: point[0])
        self.assertEqual(len(exact), 2)
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, original)
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        hover(*local_point(state, authored(source, .48)))
        self.assertIsNotNone(session.cuts)
        self.assertTrue(session.preview is not None and session.preview_second is not None)
        for (_, picked), expected in zip(session.cuts, exact):
            np.testing.assert_allclose(picked, expected, atol=1e-8)
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        manager._on_click()
        result = manager.history_edit_graph.results[sketch.id]
        self.assertEqual(len(result.entities), 5)
        joints = [ref for kind, ref in manager.history_selection_items if kind == 'point']
        self.assertEqual(len(joints), 2)
        for point, expected in zip(joints, exact):
            np.testing.assert_allclose(result.constraint_status.points[point], expected, atol=1e-8)
        self.assertIsNone(session.preview_second)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        app.processEvents()

    def test_refuses_control_constraints_expressions_or_projected_source_dependencies(self):
        sketch, original = design('nurbs')
        source = original.results[sketch.id]
        point = local_point(source, authored(edge(source, 0), .46))
        params = original.features[-1].parameters
        params['constraints'] = [{'kind': 'fixed', 'entities': ['B'], 'value': params['points']['B']}]
        original.edit(sketch.id, parameters=params)
        before = original.to_data()
        with self.assertRaisesRegex(ValueError, 'control points used'):
            break_sketch_segment(original, sketch.id, 0, 0, point)
        self.assertEqual(original.to_data(), before)

        params['constraints'] = []
        params['entities'][0]['weights'][1] = '0.54 * 1.0'
        original.edit(sketch.id, parameters=params)
        with self.assertRaisesRegex(ValueError, 'expression-driven'):
            break_sketch_segment(original, sketch.id, 0, 0, point)
        params['entities'][0]['weights'][1] = .54
        original.edit(sketch.id, parameters=params)
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, source, 0, None, source.plane)
        linked = Feature.create('Projection', 'planar_sketch', {'entities': [], 'points': {}, 'links': [link]},
                                original.features[0].id)
        case = FeatureGraph([*original.features, linked])
        before = case.to_data()
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            break_sketch_segment(case, sketch.id, 0, 0, point)
        self.assertEqual(case.to_data(), before)

    def test_real_preselected_session_snaps_to_exact_crossing_and_roundtrips(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original = design('spline', with_profile=True, with_snap=True)
        state = original.results[sketch.id]
        exact, = break_intersections(state, 0, 0, edge(state, 0), [edge(state, 2)])
        self.assertAlmostEqual(exact[0], 1., places=9)
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, original)
        manager.set_history_selection([('entity', 0)], segments=[(0, 0)])
        manager.start_sketch_break()
        session = manager.sketch_modifier
        self.assertIsNotNone(session.locked_source)
        hover(exact[0] + .1, exact[1])
        np.testing.assert_allclose(session.target[2], exact, atol=1e-8)
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        manager._on_click()
        changed = manager.history_edit_graph
        name = manager.history_selection[1]
        np.testing.assert_allclose(changed.results[sketch.id].constraint_status.points[name], exact, atol=1e-8)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'split.fcad'
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), changed.to_data())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
