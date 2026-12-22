"""Pointer-selected sketch projections are model constraints, not annotations."""
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimension_session import SketchDimensionSession
from UI.model.sketch_dimensions import (dimension_annotation, dimension_from_selection,
                                        measure_dimension, point_pair_dimension_for_placement,
                                        update_sketch_dimension)


class SketchPointPairDimensionTest(TestCase):
    def setUp(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [12, 14], 'b': [4, 8], 'c': [12, 8], 'd': [4, 14]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd']}],
        }, plane.id)
        self.graph = FeatureGraph([plane, sketch])
        self.feature_id = sketch.id
        self.state = self.graph.results[sketch.id].constraint_status
        self.selected = [('point', ('a',)), ('point', ('b',))]
        self.draft = dimension_from_selection('auto', self.selected, self.state)

    def test_strips_and_corners_select_the_projected_axis_in_sketch_coordinates(self):
        for pointer, kind, value in (
            ((8, 20), 'horizontal_distance', 8),
            ((8, 0), 'horizontal_distance', 8),
            ((0, 11), 'vertical_distance', 6),
            ((20, 11), 'vertical_distance', 6),
            ((0, 28), 'horizontal_distance', 8),
            ((-9, 17), 'vertical_distance', 6),
            ((0, 18), 'distance', 10),
            ((8, 11), 'distance', 10),
        ):
            with self.subTest(pointer=pointer):
                placed = point_pair_dimension_for_placement(self.draft, self.state, pointer)
                self.assertEqual(placed['kind'], kind)
                self.assertAlmostEqual(placed['value'], value)
                self.assertAlmostEqual(measure_dimension(placed, self.state), value)
                self.assertEqual(placed['entities'], ['a', 'b'] if kind == 'distance' else ['b', 'a'])
        self.assertEqual(self.draft, {'kind': 'distance', 'entities': ['a', 'b'], 'value': 10.})

    def test_zero_projection_and_explicit_axis_do_not_switch_kind(self):
        same_x = dimension_from_selection('auto', [('point', ('a',)), ('point', ('c',))], self.state)
        self.assertIs(point_pair_dimension_for_placement(same_x, self.state, (12, 25)), same_x)
        explicit = dimension_from_selection('vertical_distance', self.selected, self.state)
        self.assertIs(point_pair_dimension_for_placement(explicit, self.state, (8, 25)), explicit)
        for pointer in ((np.nan, 0), (1,), (1, 2, 3)):
            with self.subTest(pointer=pointer), self.assertRaisesRegex(ValueError, 'finite coordinates'):
                point_pair_dimension_for_placement(self.draft, self.state, pointer)

    def test_projected_bar_and_solver_use_the_same_axis(self):
        for pointer, kind, axis in (((8, 20), 'horizontal_distance', 0), ((22, 11), 'vertical_distance', 1)):
            with self.subTest(axis=axis):
                projected = point_pair_dimension_for_placement(self.draft, self.state, pointer)
                projected['placement'] = list(pointer)
                _, paths, _ = dimension_annotation(projected, self.state, {})
                bar = paths[1][2] - paths[1][1]
                self.assertEqual(bar[1 - axis], 0.)
                self.assertGreater(bar[axis], 0.)
                updated = update_sketch_dimension(self.graph, self.feature_id, projected, '12')
                resulting = updated.results[self.feature_id].constraint_status
                authored = updated.features[1].parameters['constraints'][0]
                self.assertEqual(authored['kind'], kind)
                self.assertAlmostEqual(measure_dimension(authored, resulting), 12.)
                self.assertEqual(authored['placement'], list(pointer))
        self.assertNotIn('constraints', self.graph.features[1].parameters)

    def test_preselection_reuses_actors_and_commits_the_same_mode_as_hover(self):
        manager = Mock(history_edit_graph=self.graph, history_edit_id=self.feature_id, document_units='mm')
        session = SketchDimensionSession(manager, 'auto')
        with patch('UI.model.sketch_dimension_session.DimensionActors') as actors:
            actors.return_value.actors = [object(), object()]
            session.preselect(['a', 'b'], [])
            self.assertTrue(session.auto_point_pair)
            stable_preview = tuple(session.preview)
            with patch.object(session, '_placement', return_value=(8, 20)):
                session.hover()
            self.assertEqual(actors.return_value.update.call_args.kwargs['kind'], 'horizontal_distance')
            with patch.object(session, '_placement', return_value=(22, 11)):
                session.hover()
                session.hover()
                self.assertEqual(actors.return_value.update.call_count, 2)
                self.assertEqual(actors.return_value.update.call_args.kwargs['kind'], 'vertical_distance')
                self.assertEqual(tuple(session.preview), stable_preview)
                with patch.object(session, '_edit', return_value=True) as edit:
                    self.assertTrue(session.apply())
                committed, = edit.call_args.args
                self.assertEqual(committed['kind'], 'vertical_distance')
                self.assertEqual(committed['placement'], [22., 11.])
                self.assertAlmostEqual(committed['value'], 6.)
            actors.assert_called_once()

    def test_clicking_two_points_activates_projection_but_line_selection_does_not(self):
        manager = Mock(history_edit_graph=self.graph, history_edit_id=self.feature_id, document_units='mm')
        session = SketchDimensionSession(manager, 'auto')
        with patch.object(session, '_selection', side_effect=[(ref, None) for ref in self.selected]), \
                patch.object(session, 'label_at_cursor', return_value=None), patch.object(session, 'hover'):
            self.assertFalse(session.apply())
            self.assertFalse(session.apply())
        self.assertTrue(session.auto_point_pair)
        self.assertEqual(session._placed_pending(self.state, (8, 20))['kind'], 'horizontal_distance')
        line = SketchDimensionSession(manager, 'auto')
        line.pending = dimension_from_selection('auto', [('line', ('a', 'b'))], self.state)
        self.assertEqual(line._placed_pending(self.state, (8, 20))['kind'], 'distance')
