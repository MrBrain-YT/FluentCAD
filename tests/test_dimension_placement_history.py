"""Placement history changes a single live annotation without solving the sketch."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtWidgets

from UI.model.feature_graph import FeatureGraph
from UI.model.radial_dimension_history import PlacementHistoryChange, dimension_history_change
from UI.model.snapshot import load_snapshot, save_snapshot
import test_named_radial_reference_display as named_fixture
import test_sketch_dimension_drag as drag_fixture
import test_sketch_scene_constraints as viewport_fixture


class DimensionPlacementProofTest(unittest.TestCase):
    def setUp(self):
        self.sketch, graph = named_fixture._model()
        self.graph = graph.with_radial_reference_display(self.sketch.id, 0)
        self.moved = self.graph.with_dimension_placement(self.sketch.id, 0, (25., 19.))
        self.earlier = self.graph.to_data()
        self.later = self.moved.to_data()

    def test_only_exact_candidate_shares_solved_state_and_named_value(self):
        proof = dimension_history_change(self.later, self.earlier, self.sketch.id)
        self.assertIsInstance(proof, PlacementHistoryChange)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('presentation cannot solve')):
            self.assertIsNone(proof.reuse_solved_graph(self.graph, self.sketch.id, self.later))
            graph = proof.reuse_solved_graph(self.moved, self.sketch.id, self.earlier)
        self.assertEqual(graph.to_data(), self.earlier)
        self.assertTrue(proof.preserves_scene(self.moved, graph, self.sketch.id))
        self.assertIs(self.graph.latest_solid, graph.latest_solid)
        self.assertEqual(graph.measurements[self.sketch.id], {'publishedRadius': 3.})

    def test_either_end_with_invalid_placement_fails_the_fast_path(self):
        for value in (None, '', [1.], [1., 2., 3.], ['2', 4.], [True, 4.],
                      {'x': 2., 'y': 3.}, [float('nan'), 4.], [5., float('inf')], [10**400, 1.]):
            with self.subTest(value=value):
                forged = deepcopy(self.later)
                forged['features'][1]['parameters']['constraints'][0]['placement'] = value
                self.assertIsNone(dimension_history_change(self.earlier, forged, self.sketch.id))
                self.assertIsNone(dimension_history_change(forged, self.earlier, self.sketch.id))

    def test_refuses_changes_to_role_expression_other_annotation_or_feature(self):
        def changed(role, entry, sketch, snapshot):
            if role == 'value':
                entry['value'] = 'stock * 2'
            elif role == 'driven':
                entry['driven'] = False
            elif role == 'authoring':
                sketch['points']['c'][0] += 3.
            elif role == 'second':
                sketch['constraints'].append(deepcopy(entry))
            elif role == 'orientation':
                snapshot['features'][0]['parameters']['origin'] = [0., 0., 5.]
            else:
                entry['radial_reference_display'] = 'radius'

        for role in ('value', 'driven', 'authoring', 'second', 'orientation', 'presentation'):
            with self.subTest(role=role):
                target = deepcopy(self.later)
                parameters = target['features'][1]['parameters']
                changed(role, parameters['constraints'][0], parameters, target)
                self.assertIsNone(dimension_history_change(self.earlier, target, self.sketch.id))

    def test_length_of_two_distinct_constraint_moves_is_not_coalesced(self):
        start, end = deepcopy(self.earlier), deepcopy(self.later)
        for snapshot, x in ((start, 3.), (end, 9.)):
            snapshot['features'][1]['parameters']['constraints'].append({
                'kind': 'radius', 'entities': [['c', '@circle:0']], 'value': 3., 'placement': [x, 6.],
            })
        self.assertIsNone(dimension_history_change(start, end, self.sketch.id))


class DimensionPlacementViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def verify_single_annotation_history(self, manager, before, identity, *, index=0, repetitions=2):
        after = manager.history_edit_graph
        self.assertNotEqual(before.to_data(), after.to_data())
        projection = manager.history_dimension_projection
        props = tuple(manager.history_edit_actors)
        selected, moved_annotation = projection.dimensions[index]
        moved_points = selected.mesh.points.copy()
        remaining = {i: (dimension, data, dimension.mesh.points.copy())
                     for i, (dimension, data) in projection.dimensions.items() if i != index}
        camera = manager.plotter.camera
        pose = (camera.GetPosition(), camera.GetViewUp(), camera.GetFocalPoint(), camera.GetParallelScale())
        with (patch.object(FeatureGraph, '_build', side_effect=AssertionError('placement must not solve geometry')),
              patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame')),
              patch.object(manager.plotter, 'render', wraps=manager.plotter.render) as render,
              patch.object(projection, 'update_annotation', wraps=projection.update_annotation) as update):
            for _ in range(repetitions):
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), before.to_data())
                self.assertIs(manager.history_edit_graph.results[identity], before.results[identity])
                self.assertIs(manager.history_edit_graph.latest_solid, before.latest_solid)
                self.assertIs(projection.dimensions[index][0], selected)
                self.assertNotEqual(projection.dimensions[index][1][2], '')  # The label stays visible.
                self.assertTrue(manager.redo_solid())
                self.assertEqual(manager.history_edit_graph.to_data(), after.to_data())
                self.assertIs(manager.history_edit_graph.latest_solid, after.latest_solid)
                np.testing.assert_array_equal(selected.mesh.points, moved_points)
                np.testing.assert_allclose(projection.dimensions[index][1][0], moved_annotation[0], atol=1e-10)
            self.assertEqual(render.call_count, 2 * repetitions)
            self.assertEqual([call.args[0] for call in update.call_args_list], [index] * (2 * repetitions))
        self.assertIs(manager.history_dimension_projection, projection)
        self.assertEqual(tuple(manager.history_edit_actors), props)
        self.assertEqual((camera.GetPosition(), camera.GetViewUp(), camera.GetFocalPoint(),
                          camera.GetParallelScale()), pose)
        for sibling, (dimension, data, points) in remaining.items():
            current, annotation = projection.dimensions[sibling]
            self.assertIs(current, dimension)
            self.assertIs(annotation, data)
            np.testing.assert_array_equal(current.mesh.points, points)

    def test_named_opposite_presentation_keeps_measured_parameter_and_automatic_anchor(self):
        sketch, original = named_fixture._model()
        graph = original.with_radial_reference_display(sketch.id, 0)
        feature = graph.feature_step(sketch.id)
        feature.parameters['constraints'][0].pop('placement')
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph.replacing(feature))
        initial = manager.history_edit_graph
        projection = manager.history_dimension_projection
        first = projection.dimensions[0][0]
        anchor, text = first.label
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*anchor, 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        drag = manager.begin_placed_dimension_drag((x, y))
        self.assertIsNotNone(drag)
        self.assertTrue(drag.commit((x + 42., y - 26.)))
        self.verify_single_annotation_history(manager, initial, sketch.id)
        self.assertEqual(first.label[1], text)
        self.assertIn('publishedRadius = R3', text)
        self.assertTrue(manager.undo_solid())
        np.testing.assert_array_equal(first.label[0], anchor)
        self.assertNotIn('placement', manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0])
        self.assertEqual(manager.history_edit_graph.measurements[sketch.id], {'publishedRadius': 3.})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'automatic.fcad'
            save_snapshot(path, initial.latest_solid, [], [], feature_graph=manager.history_edit_graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), initial.to_data())
            self.assertEqual(reopened.measurements[sketch.id], {'publishedRadius': 3.})

    def test_linear_and_ellipse_drags_touch_only_the_selected_annotation(self):
        fixtures = (
            ({'kind': 'horizontal_distance', 'entities': ['a', 'b'], 'value': 'r + 2'},
             {'a': [-3., -2.], 'b': [2., -2.]}, {'type': 'line', 'points': ['a', 'b']}),
            ({'kind': 'ellipse_axis_radius', 'entities': [['a', '@ellipse:x:0']], 'value': 'r + 1',
              'axis_side': -1},
             {'a': [0., 0.]}, {'type': 'ellipse', 'center': 'a', 'radius_x': 4., 'radius_y': 2.,
                               'rotation': 30.}),
        )
        for first, points, entity in fixtures:
            with self.subTest(kind=first['kind']):
                neighbor = {'kind': 'diameter', 'entities': [['s', '@circle:1']], 'value': '2*r',
                            'placement': [10., -4.]}
                manager, sketch, _, _ = drag_fixture.PlacedDimensionDragTest.viewport(
                    self, [first, neighbor], {**points, 's': [8., 2.]},
                    [entity, {'type': 'circle', 'center': 's', 'radius': 3.}])
                before = manager.history_edit_graph
                start = manager.history_dimension_labels[0][0]
                renderer = manager.plotter.renderer
                renderer.SetWorldPoint(*start, 1.)
                renderer.WorldToDisplay()
                x, y, _ = renderer.GetDisplayPoint()
                drag = manager.begin_placed_dimension_drag((x, y))
                self.assertIsNotNone(drag)
                self.assertTrue(drag.commit((x + 34., y + 22.)))
                self.verify_single_annotation_history(manager, before, sketch.id)
                self.assertTrue(manager.undo_solid())
                np.testing.assert_array_equal(manager.history_dimension_labels[0][0], start)
                self.assertNotIn('placement',
                                 manager.history_edit_graph.feature_step(sketch.id).parameters['constraints'][0])


    def test_multiple_moves_undo_in_order_and_a_cancel_preserves_redo(self):
        manager, sketch, _, _ = drag_fixture.PlacedDimensionDragTest.viewport(
            self, [
                {'kind': 'radius', 'entities': [['c', '@circle:0']], 'value': 'r + 1'},
                {'kind': 'diameter', 'entities': [['s', '@circle:1']], 'value': '2*r'},
            ], {'c': [-5., -4.], 's': [4., 3.]},
            [{'type': 'circle', 'center': 'c', 'radius': 4.}, {'type': 'circle', 'center': 's', 'radius': 3.}])
        projection = manager.history_dimension_projection
        renderer = manager.plotter.renderer
        baseline = manager.history_edit_graph.to_data()

        def move(index, offset, *, cancel=False):
            anchor = projection.dimensions[index][0].label[0]
            renderer.SetWorldPoint(*anchor, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            drag = manager.begin_placed_dimension_drag((x, y))
            self.assertIsNotNone(drag)
            self.assertEqual(drag.index, index)
            target = x + offset[0], y + offset[1]
            if cancel:
                self.assertTrue(drag.update(target))
                self.assertFalse(manager.redo_solid())
                drag.cancel()
                np.testing.assert_array_equal(projection.dimensions[index][0].label[0], anchor)
            else:
                self.assertTrue(drag.commit(target))
            return manager.history_edit_graph.to_data()

        with (patch.object(FeatureGraph, '_build', side_effect=AssertionError('placement must not solve geometry')),
              patch.object(manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame'))):
            first = move(0, (-22., 30.))
            second = move(1, (20., -26.))
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), first)
            self.assertEqual(move(0, (25., 35.), cancel=True), first)
            self.assertTrue(manager.redo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), second)
            self.assertTrue(manager.undo_solid())
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), baseline)
            branch = move(1, (-20., 24.))
            self.assertNotEqual(branch, second)
            self.assertFalse(manager.redo_solid())
            self.assertTrue(manager.undo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), baseline)
            self.assertTrue(manager.redo_solid())
            self.assertEqual(manager.history_edit_graph.to_data(), branch)
        constraints = manager.history_edit_graph.feature_step(sketch.id).parameters['constraints']
        self.assertNotIn('placement', constraints[0])
        self.assertEqual(constraints[1]['value'], '2*r')
        self.assertIs(manager.history_dimension_projection, projection)


if __name__ == '__main__':
    unittest.main()
