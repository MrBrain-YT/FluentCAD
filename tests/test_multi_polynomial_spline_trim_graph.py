"""Saved references for several spline cutouts survive transactional graph edits."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_polygon import MULTI_POLYGON_TRIM_ARCHIVE, polynomial_trim_profiles
from test_sheet_base_flange import archive_version
from test_trim_polynomial_spline_dialog import model, profile_reference, trim
from test_trim_polynomial_spline_polygon import integrated_area


def second_cutter(graph, plane):
    other = Feature.create('Smaller cutout', 'planar_sketch', {
        'points': {'a': [5.6, 3.3], 'b': [6.5, 3.3], 'c': [6.5, 4.6], 'd': [5.6, 4.6]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)
    return graph.inserting(len(graph.features), [other]), other


def multi_model():
    graph, surface, plane, first = model()
    graph, second = second_cutter(graph, plane)
    step = trim(graph, surface, first)
    step = replace(step, parameters={'operation': 'remove', 'profiles': [
        profile_reference(graph, first), profile_reference(graph, second),
    ]})
    return graph, surface, plane, first, second, step


class SplineTrimMultipleProfileGraphTest(unittest.TestCase):
    def test_both_named_regions_roundtrip_and_stay_independent(self):
        graph, source, _plane, first, second, step = multi_model()
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(feature_dependencies(step), {source.id, first.id, second.id})
        self.assertIs(built.results[source.id], graph.results[source.id])
        cut = built.results[step.id].face
        self.assertEqual(len(cut.inner_wires()), 2)
        self.assertEqual(len(built.results[source.id].face.inner_wires()), 0)
        area = integrated_area(cut)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'two-saved-cutouts.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), MULTI_POLYGON_TRIM_ARCHIVE)
            *_, loaded = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(loaded.to_data(), built.to_data())
        self.assertAlmostEqual(integrated_area(loaded.results[step.id].face), area, places=7)
        self.assertEqual(len(loaded.results[step.id].face.inner_wires()), 2)
        for ref in (first, second):
            with self.subTest(ref=ref.name):
                blocked = loaded.with_suppression([ref.id], True)
                self.assertNotIn(step.id, blocked.results)
                self.assertIn(step.id, blocked.blocked)
                restored = blocked.with_suppression([ref.id], False)
                self.assertAlmostEqual(integrated_area(restored.results[step.id].face), area, places=7)
        loaded.set_parameters({'edge': '5.3 mm', 'level': '10 mm'})
        self.assertLess(integrated_area(loaded.results[step.id].face), area)
        self.assertEqual(loaded.features[-1].parameters['profiles'], step.parameters['profiles'])

    def test_dimension_change_that_touches_second_loop_is_not_applied(self):
        graph, _source, _plane, _first, _second, step = multi_model()
        built = graph.inserting(len(graph.features), [step])
        prior = built.to_data()
        with self.assertRaisesRegex(ValueError, 'must not intersect'):
            built.set_parameters({'edge': '5.7 mm', 'level': '10 mm'})
        self.assertEqual(built.to_data(), prior)
        self.assertEqual(len(built.results[step.id].face.inner_wires()), 2)

    def test_duplicate_reference_keep_several_and_stale_second_key_rejected(self):
        graph, _source, _plane, _first, _second, step = multi_model()
        a, b = step.parameters['profiles']
        invalid = (
            ({'operation': 'keep', 'profiles': [a, b]}, 'one profile to keep'),
            ({'operation': 'remove', 'profiles': [a, a]}, 'distinct'),
            ({'operation': 'remove', 'profiles': [a, {'sketch_id': b['sketch_id'], 'profile_index': 0}]}, 'unambiguous'),
        )
        for args, error in invalid:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, error):
                polynomial_trim_profiles(args)
        bad = replace(step, parameters={'operation': 'remove', 'profiles': [a, {**b, 'profile_key': 'obsolete'}]})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            graph.inserting(len(graph.features), [bad])
