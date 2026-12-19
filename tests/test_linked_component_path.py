"""A path pattern stays linked to both the CAD component and the route."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_linked_component_occurrence import linked_stock
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_path_pattern import COMPONENT_PATH
from UI.model.component_pattern import edit_path_component_pattern, prepare_path_component_pattern
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.linked_occurrence import edit_linked_offset
from UI.model.path_pattern import eligible_sketch_paths
from UI.model.snapshot import load_snapshot, save_snapshot


def with_path(arc=False):
    base, _, owner, _, occurrence, _ = linked_stock()
    plane = Feature.create('Root XY guide', 'datum_plane', {})
    if arc:
        points = {'a': [12., 0.], 'b': [0., 12.], 'm': [8.48528137423857, 8.48528137423857]}
        entities = [{'type': 'arc', 'points': ['a', 'b', 'm']}]
    else:
        points = {'a': [0., 0.], 'b': [0., 'span']}
        entities = [{'type': 'line', 'points': ['a', 'b']}]
        base.set_parameters({'span': '20'})
    sketch = Feature.create('Original route', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
    graph = base.inserting(len(base.features), [plane, sketch])
    _, path, _ = next(eligible_sketch_paths(graph.features, graph.results))
    args = {'path': path, 'count': 3, 'distribution': 'full_path', 'distance': 0.,
            'follow': arc, 'reverse': False, 'start': 0.}
    return graph, owner, occurrence, sketch, args


class ComponentPathPatternTest(unittest.TestCase):
    def test_exact_partner_instances_and_stable_occurrence_ids_follow_sketch_edit(self):
        graph, owner, occurrence, sketch, args = with_path()
        patterned, steps = prepare_path_component_pattern(graph, occurrence, args)
        self.assertEqual(len(steps), 2)
        records, _, _ = component_occurrence_projection(patterned)
        identities = {key: records[key].occurrence.identity for key in steps}
        for key, delta in zip(steps, (10., 20.), strict=True):
            self.assertEqual(records[key].definition, records[owner].definition)
            self.assertAlmostEqual(records[key].occurrence.pose[7], delta)
            self.assertIn(sketch.id, feature_dependencies(patterned.feature_step(key)))
        solids = patterned.latest_solid.solids()
        self.assertTrue(solids[-1].wrapped.IsPartner(solids[0].wrapped))
        self.assertTrue(solids[-2].wrapped.IsPartner(solids[0].wrapped))
        with self.assertRaisesRegex(ValueError, 'source sketch'):
            edit_linked_offset(patterned, steps[-1], (7., 6., 5.))
        patterned.set_parameters({'span': '30'})
        changed, _, _ = component_occurrence_projection(patterned)
        self.assertEqual({key: changed[key].occurrence.identity for key in steps}, identities)
        self.assertAlmostEqual(changed[steps[-1]].occurrence.pose[7], 30.)
        suppressed = patterned.with_suppression([sketch.id], True)
        self.assertIn(steps[0], suppressed.blocked)
        self.assertIn(steps[-1], suppressed.blocked)

    def test_editing_any_member_updates_all_positions_in_one_candidate(self):
        graph, _, occurrence, _, args = with_path()
        patterned, steps = prepare_path_component_pattern(graph, occurrence, args)
        old = component_occurrence_projection(patterned)[0]
        amended = edit_path_component_pattern(patterned, steps[-1], args | {'distribution': 'spacing', 'distance': 5.})
        records = component_occurrence_projection(amended)[0]
        self.assertEqual([records[key].occurrence.identity for key in steps],
                         [old[key].occurrence.identity for key in steps])
        self.assertEqual([records[key].occurrence.pose[7] for key in steps], [5., 10.])
        self.assertEqual([old[key].occurrence.pose[7] for key in steps], [10., 20.])
        with self.assertRaisesRegex(ValueError, 'original number'):
            edit_path_component_pattern(patterned, steps[0], args | {'count': 4})

    def test_suppressing_a_path_member_does_not_shift_or_block_later_stations(self):
        graph, _, occurrence, _, args = with_path()
        patterned, steps = prepare_path_component_pattern(graph, occurrence, args)
        before = component_occurrence_projection(patterned)[0]
        suppressed = patterned.with_suppression([steps[0]], True)
        after = component_occurrence_projection(suppressed)[0]
        self.assertNotIn(steps[0], after)
        self.assertIn(steps[-1], after)
        self.assertEqual(after[steps[-1]].occurrence, before[steps[-1]].occurrence)
        self.assertEqual(len(suppressed.latest_solid.solids()), len(patterned.latest_solid.solids()) - 1)
        adjusted = edit_path_component_pattern(suppressed, steps[-1], args | {'distribution': 'spacing', 'distance': 5.})
        revised = component_occurrence_projection(adjusted)[0]
        self.assertNotIn(steps[0], revised)
        self.assertAlmostEqual(revised[steps[-1]].occurrence.pose[7], 10.)
        restored = adjusted.with_suppression([steps[0]], False)
        self.assertAlmostEqual(component_occurrence_projection(restored)[0][steps[0]].occurrence.pose[7], 5.)

    def test_arc_tangent_orientation_rotates_exact_body_and_reopens(self):
        graph, _, occurrence, _, args = with_path(arc=True)
        arranged, steps = prepare_path_component_pattern(graph, occurrence, args)
        records, _, _ = component_occurrence_projection(arranged)
        pose = records[steps[-1]].occurrence.pose
        self.assertAlmostEqual(abs(pose[1]), 1.)
        self.assertAlmostEqual(pose[0], 0.)
        self.assertTrue(arranged.latest_solid.solids()[-1].wrapped.IsPartner(arranged.latest_solid.solids()[0].wrapped))
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'linked-route.fcad'
            save_snapshot(path, arranged.latest_solid, [], [], feature_graph=arranged)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 215)
            rebuilt = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertTrue(rebuilt.feature_step(steps[-1]).parameters[COMPONENT_PATH]['follow'])
        self.assertEqual(component_occurrence_projection(rebuilt)[0][steps[-1]].occurrence.pose, pose)
