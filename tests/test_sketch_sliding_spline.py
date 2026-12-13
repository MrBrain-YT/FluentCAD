"""Coincident point-to-spline is a bounded sliding relation, not a fixed station."""
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from zipfile import ZipFile
import json

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_drag import add_sketch_constraint, move_sketch_point
from UI.model.sketch_point_curve import curve_drag_projector, spline_position_function
from UI.model.snapshot import load_snapshot, save_snapshot


def scene(kind='spline', *, target=None, frozen=True):
    points = {'a': [-6., 0.], 'b': [-3., 4.], 'c': [2., 4.], 'd': [7., 0.]}
    curve = {'type': kind, 'points': list(points)}
    if kind == 'nurbs':
        curve.update(degree=3, knots=[2.] * 4 + [6.] * 4, weights=[1., .8, 1.4, 1.])
    descriptor = [kind, list(points), curve.get('degree', 0), curve.get('knots', []),
                  curve.get('weights', []), []]
    evaluate, _ = spline_position_function(descriptor, points.__getitem__)
    fixed = [{'kind': 'fixed', 'entities': [name], 'value': point} for name, point in points.items()] if frozen else []
    points['probe'] = (evaluate(.28) + [.2, -.4]).tolist() if target is None else list(target)
    plane = Feature.create('Plane', 'datum_plane', {})
    sketch = Feature.create('Spline with point', 'planar_sketch', {
        'entities': [curve], 'points': points, 'constraints': fixed,
    }, plane.id)
    return sketch, FeatureGraph([plane, sketch]), evaluate


def relation():
    return {'kind': 'point_sliding_spline', 'entities': ['probe', ['@curve', 0]]}


class SlidingSplineTest(unittest.TestCase):
    def test_slide_stays_on_exact_bezier_fit_and_nurbs_with_one_free_coordinate(self):
        for kind in ('spline', 'fit_spline', 'nurbs'):
            with self.subTest(kind=kind):
                sketch, original, evaluate = scene(kind)
                candidate = add_sketch_constraint(original, sketch.id, relation())
                initial = candidate.results[sketch.id].constraint_status
                self.assertEqual(initial.degrees_of_freedom, 1)
                self.assertEqual(initial.movable_points, {'probe'})
                for station in (.07, .33, .85, 1.):
                    point = evaluate(station)
                    moved = move_sketch_point(candidate, sketch.id, 'probe', point)
                    state = moved.results[sketch.id].constraint_status
                    np.testing.assert_allclose(state.points['probe'], point, atol=1e-7)
                    for name in ('a', 'b', 'c', 'd'):
                        np.testing.assert_allclose(state.points[name], initial.points[name], rtol=0., atol=1e-9)
                previous = candidate.to_data()
                with self.assertRaises(ValueError):
                    move_sketch_point(candidate, sketch.id, 'probe', evaluate(1.) + [8., 4.])
                self.assertEqual(candidate.to_data(), previous)

    def test_driving_horizontal_dimension_can_slide_point_along_curve(self):
        sketch, original, evaluate = scene(target=(0., 0.))
        attached = add_sketch_constraint(original, sketch.id, relation())
        expected = evaluate(.56)
        updated = add_sketch_constraint(attached, sketch.id,
            {'kind': 'horizontal_distance', 'entities': ['a', 'probe'], 'value': float(expected[0] + 6.)})
        actual = updated.results[sketch.id].constraint_status
        np.testing.assert_allclose(actual.points['probe'], expected, atol=1e-7)
        self.assertEqual(actual.degrees_of_freedom, 0)
        self.assertNotIn('probe', actual.movable_points)

    def test_refuses_binding_own_control_or_non_native_source_and_v39_gate(self):
        sketch, original, _ = scene()
        with self.assertRaisesRegex(ValueError, 'distinct point'):
            add_sketch_constraint(original, sketch.id,
                {'kind': 'point_sliding_spline', 'entities': ['b', ['@curve', 0]]})
        with self.assertRaisesRegex(ValueError, 'native open spline'):
            add_sketch_constraint(original, sketch.id,
                {'kind': 'point_sliding_spline', 'entities': ['probe', ['@nurbs', 0]]})
        attached = add_sketch_constraint(original, sketch.id, relation())
        with TemporaryDirectory() as folder:
            correct, wrong = (Path(folder) / name for name in ('old.fcad', 'too-old.fcad'))
            save_snapshot(correct, None, [], [], feature_graph=attached)
            self.assertEqual(load_snapshot(correct, include_feature_graph=True)[-1].to_data(), attached.to_data())
            with ZipFile(correct) as reader, ZipFile(wrong, 'w') as writer:
                for name in reader.namelist():
                    value = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], 39)
                        manifest['version'] = 38
                        value = json.dumps(manifest)
                    writer.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'sliding spline attachment'):
                load_snapshot(wrong)

    def test_attachment_uses_edited_fit_geometry_and_wraps_a_named_periodic_seam(self):
        from UI.model.sketch_fit_geometry import local_fit_curve

        for closed in (False, True):
            with self.subTest(closed=closed):
                sketch, original, _ = scene('fit_spline')
                params = original.features[-1].parameters
                fit = params['entities'][0]
                if closed:
                    fit.update(fit_closed=True, fit_period=5., fit_parameters=[0., .9, 2., 3.2])
                else:
                    fit.update(fit_curvatures=[.11, None], fit_interior_tangents=[None, [4.1, -.4]])
                local = local_fit_curve([params['points'][name] for name in fit['points']], fit)
                station = local.x[-1] * .4
                params['points']['probe'] = (local(station) + [.2, -.1]).tolist()
                original.edit(sketch.id, parameters=params)
                candidate = add_sketch_constraint(original, sketch.id, relation())
                self.assertEqual(candidate.results[sketch.id].constraint_status.degrees_of_freedom, 1)
                for t in (0., .26, .83, .997):
                    desired = local(t * local.x[-1])
                    moved = move_sketch_point(candidate, sketch.id, 'probe', desired)
                    actual = moved.results[sketch.id].constraint_status.points['probe']
                    np.testing.assert_allclose(actual, desired, atol=1e-8)
                projector = curve_drag_projector(candidate, sketch.id, 'probe')
                np.testing.assert_allclose(projector(local(station)), local(station), atol=1e-7)

    def test_copy_with_source_rebinds_point_to_nonzero_entity_index(self):
        from UI.model.sketch_clipboard import capture_sketch_selection

        sketch, original, evaluate = scene()
        attached = add_sketch_constraint(original, sketch.id, relation())
        curve_only = capture_sketch_selection(attached, sketch.id, [('entity', 0)])
        self.assertEqual(curve_only.omitted_constraints, 1)
        full = capture_sketch_selection(attached, sketch.id, [('entity', 0), ('point', 'probe')])
        self.assertEqual(full.omitted_constraints, 0)
        plane = Feature.create('Target plane', 'datum_plane', {})
        target = Feature.create('Target', 'planar_sketch', {'points': {'o': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 1.}]}, plane.id)
        pasted, selection = full.paste(FeatureGraph([plane, target]), target.id, [15., 12.])
        case = pasted.results[target.id]
        point = selection[-1][1]
        entry = pasted.features[-1].parameters['constraints'][-1]
        self.assertEqual(entry['entities'], [point, ['@curve', 1]])
        delta = case.constraint_status.points[case.entities[1]['points'][0]] - evaluate(0.)
        moved = move_sketch_point(pasted, target.id, point, evaluate(.7) + delta)
        np.testing.assert_allclose(moved.results[target.id].constraint_status.points[point], evaluate(.7) + delta, atol=1e-7)

    def test_mouse_drag_projects_live_to_curve_and_records_one_undo(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original, evaluate = scene()
        attached = add_sketch_constraint(original, sketch.id, relation())
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, attached)
        point = attached.results[sketch.id].constraint_status.points['probe']
        hover(*point)
        manager._on_click()
        self.assertEqual(manager.history_drag_name, 'probe')
        cursor = evaluate(.73) + [1.2, .8]
        hover(*cursor)
        app.processEvents()
        manager._preview_history_drag()
        actual_cursor = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
        expected = curve_drag_projector(attached, sketch.id, 'probe')(actual_cursor)
        actor = manager.history_point_actors['probe']
        np.testing.assert_allclose(actor.GetPosition(), np.r_[expected - point, 0.], atol=1e-7)
        self.assertEqual(manager.history_edit_graph.to_data(), attached.to_data())
        manager._finish_history_drag()
        result = manager.history_edit_graph.results[sketch.id].constraint_status
        np.testing.assert_allclose(result.points['probe'], expected, atol=1e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), attached.to_data())
        self.assertTrue(manager.redo_solid())

    def test_native_coincident_command_picks_point_and_spline_adds_badge_and_undo(self):
        from PySide6 import QtWidgets
        from test_sketch_scene_constraints import SketchSceneConstraintsTest
        from UI.model.profiles import indexed_sketch_edges

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        sketch, original, _ = scene(target=(-4., -1.))
        manager, hover = SketchSceneConstraintsTest.viewport(self, sketch, original)
        manager.start_sketch_constraint('coincident')
        modifier = manager.sketch_modifier
        hover(-4., -1.)
        manager._on_click()
        self.assertEqual(modifier.selected[0][0].refs, ('probe',))
        state = original.results[sketch.id]
        _, edge = indexed_sketch_edges(state.tools[0], tuple(state.plane.z_dir))[0]
        cursor = edge.position_at(.44)
        hover(cursor.X, cursor.Y)
        self.assertIsNotNone(modifier.candidate)
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        manager._on_click()
        changed = manager.history_edit_graph
        params = changed.features[-1].parameters
        self.assertEqual(params['constraints'][-1], relation())
        index = len(params['constraints']) - 1
        self.assertEqual(manager.history_constraint_labels[index][1], 'Point on Spline')
        self.assertEqual(len(manager.history_constraint_sources[index]), 2)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
