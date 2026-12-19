"""A circular component pattern follows a translated native construction axis."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_linked_component_occurrence import linked_stock
from test_sheet_base_flange import archive_version
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_pattern import component_axis_group, edit_axis_component_pattern, prepare_circular_component_pattern
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.linked_occurrence import edit_linked_offset
from UI.model.snapshot import load_snapshot, save_snapshot


def patterned_stock():
    stock, _, owner, _, occurrence, _ = linked_stock()
    axis = Feature.create('Offset Z', 'datum_axis', {'method': 'two_points', 'references': [
        {'kind': 'coordinates', 'point': [8., 0., 0.]},
        {'kind': 'coordinates', 'point': [8., 0., 1.]},
    ]})
    graph = stock.inserting(len(stock.features), [axis])
    patterned, positions = prepare_circular_component_pattern(graph, occurrence, {'datum': axis.id}, 4, 90., 'full')
    return patterned, owner, axis.id, positions


class CircularComponentDatumAxisTest(unittest.TestCase):
    def test_native_partners_update_when_axis_changes_and_reopen(self):
        graph, owner, axis, positions = patterned_stock()
        records = component_occurrence_projection(graph)[0]
        half = positions[1]
        original = records[half].occurrence
        self.assertAlmostEqual(original.pose[3], 16.)
        self.assertAlmostEqual(original.pose[0], -1.)
        self.assertEqual(records[half].definition, records[owner].definition)
        self.assertIn(axis, feature_dependencies(graph.feature_step(half)))
        self.assertTrue(graph.latest_solid.solids()[-1].wrapped.IsPartner(graph.latest_solid.solids()[0].wrapped))
        graph.edit(axis, parameters={'method': 'two_points', 'references': [
            {'kind': 'coordinates', 'point': [12., 0., 0.]},
            {'kind': 'coordinates', 'point': [12., 0., 1.]},
        ]})
        revised = component_occurrence_projection(graph)[0][half].occurrence
        self.assertEqual(original.identity, revised.identity)
        self.assertAlmostEqual(revised.pose[3], 24.)
        with self.assertRaisesRegex(ValueError, 'construction axis'):
            edit_linked_offset(graph, half, (1., 2., 3.))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'axis-pattern.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 215)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(component_occurrence_projection(reopened)[0][half].occurrence, revised)

    def test_lost_axis_blocks_group_but_suppressing_single_copy_keeps_other_positions(self):
        graph, _, axis, positions = patterned_stock()
        suppressed_axis = graph.with_suppression([axis], True)
        self.assertTrue(set(positions) <= suppressed_axis.blocked.keys())
        original = component_occurrence_projection(graph)[0]
        without_one = graph.with_suppression([positions[0]], True)
        current = component_occurrence_projection(without_one)[0]
        self.assertNotIn(positions[0], current)
        for step in positions[1:]:
            self.assertEqual(current[step].occurrence, original[step].occurrence)

    def test_editing_any_member_preserves_the_group_and_suppressed_slot(self):
        graph, _, axis, positions = patterned_stock()
        original = component_occurrence_projection(graph)[0]
        partial = graph.with_suppression([positions[1]], True)
        steps, spec = component_axis_group(partial, positions[-1])
        self.assertEqual([step.id for step in steps], list(positions))
        self.assertIs(edit_axis_component_pattern(partial, positions[-1], spec), partial)
        amended = edit_axis_component_pattern(partial, positions[-1],
                                              {**spec, 'mode': 'partial', 'angle': 180.})
        revised = component_occurrence_projection(amended)[0]
        self.assertNotIn(positions[1], revised)
        self.assertAlmostEqual(revised[positions[-1]].occurrence.pose[3], 16.)
        self.assertNotAlmostEqual(revised[positions[-1]].occurrence.pose[3], original[positions[-1]].occurrence.pose[3])
        for step in (positions[0], positions[-1]):
            self.assertEqual(original[step].occurrence.identity, revised[step].occurrence.identity)
        restored = amended.with_suppression([positions[1]], False)
        midpoint = component_occurrence_projection(restored)[0][positions[1]].occurrence
        self.assertEqual(original[positions[1]].occurrence.identity, midpoint.identity)
        self.assertAlmostEqual(midpoint.pose[3], 12.)
        with self.assertRaisesRegex(ValueError, 'original number'):
            edit_axis_component_pattern(amended, positions[-1], {**spec, 'count': 5})
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            edit_axis_component_pattern(amended, positions[-1], {**spec, 'axis': axis + '-missing'})
