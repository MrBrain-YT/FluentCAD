"""Editable history markers, solid continuity and recovery of saved operations."""
from dataclasses import replace
import json
import math
import unittest

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.history_replay import editable_prefix, replay_after_edit
from UI.model.model_dimension_links import add_aliases, bind_edited_fields
from UI.model.parameter_annotations import ParameterExpressions


def box(key='stock', width=10, parent=None):
    return Feature(key, key, 'primitive', {'type': 'box', 'dimensions': [width, 10, 10]}, parent)


def move(key, parent, x):
    return Feature(key, key, 'move', {'translation': [x, 0, 0]}, parent)


def cut_graph(*extra):
    plane = Feature('plane', 'Fixed plane', 'datum_plane', {'origin': [0, 0, 6]})
    sketch = Feature('circle', 'Fixed circle', 'planar_sketch', {
        'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
    }, plane.id)
    cut = Feature('cut', 'Bore', 'extrude', {
        'operation': 'cut', 'distance': -12, 'base_id': 'stock',
    }, sketch.id)
    return FeatureGraph([box(), plane, sketch, cut, move('after', 'cut', 3), *extra])


def shift_stock(graph, x):
    prefix = editable_prefix(graph, 1)
    edited = prefix.inserting(1, [move('shift', 'stock', x)])
    return replay_after_edit(graph, 1, edited)


def reopen(graph, **kwargs):
    return FeatureGraph.from_data(json.loads(json.dumps(graph.to_data())), **kwargs)


class HistoryReplayTest(unittest.TestCase):
    def test_prefix_boundaries_and_document_state(self):
        parameters = ParameterExpressions({'width': 10}, {'width': {'favorite': True}})
        graph = FeatureGraph([box(width='width'), move('end', 'stock', 7)], parameters,
                             design_intent='part').edit_body_material([0], {'name': 'Steel', 'density_kg_m3': 7850})
        original = graph.to_data()
        empty = editable_prefix(graph, 0)
        self.assertEqual(empty.features, ())
        self.assertEqual(empty.results, {})
        self.assertIsNone(empty.latest_solid_id)
        start = empty.inserting(0, [Feature('xy', 'XY', 'datum_plane')])
        replayed = replay_after_edit(graph, 0, start)
        self.assertEqual(replayed.features[1:], graph.features)
        self.assertEqual(replayed.latest_solid_id, 'end')
        self.assertEqual(replayed.design_intent, 'part')
        self.assertEqual(replayed.parameters.annotations, parameters.annotations)
        self.assertEqual(replayed.body_material(0), graph.body_material(0))
        full = editable_prefix(graph, 2)
        full.set_parameters({'width': 14})
        self.assertAlmostEqual(replay_after_edit(graph, 2, full).latest_solid.volume, 1400)
        self.assertEqual(graph.to_data(), original)
        for invalid in (-1, 3, 0.5, True):
            with self.assertRaises(ValueError):
                editable_prefix(graph, invalid)
            with self.assertRaises(ValueError):
                replay_after_edit(graph, invalid, empty)
        with self.assertRaises(RebuildError):
            replay_after_edit(graph, 1, full)

    def test_edit_then_insert_two_modifications_rebases_nested_references(self):
        base = FeatureGraph([box()])
        solid = base.latest_solid
        top = max(range(len(solid.faces())), key=lambda i: solid.faces()[i].center().Z)
        face = make_reference('stock', solid, 'face', top, base.body_names['stock'])
        edge = make_reference('stock', solid, 'edge', 0, base.body_names['stock'], body_frame=True)
        plane = Feature('top', 'Top', 'datum_plane', {'face': face}, 'stock')
        rounded = Feature('round', 'Round', 'fillet', {'edges': [edge], 'radius': .5}, 'stock')
        graph = base.inserting(1, [plane, rounded, move('last', 'round', 7)])
        original = graph.to_data()
        prefix = editable_prefix(graph, 1)
        prefix.edit('stock', parameters=box(width=12).parameters)
        edited = prefix.inserting(1, [move('first', 'stock', 4), move('second', 'first', 6)])
        result = replay_after_edit(graph, 1, edited)
        self.assertEqual(result.blocked, {})
        self.assertEqual(result.feature_step('top').input_id, 'second')
        self.assertAlmostEqual(result.results['top'].origin.X, 10)
        self.assertEqual(result.feature_step('round').input_id, 'second')
        rebound = result.feature_step('round').parameters['edges'][0]
        self.assertEqual(rebound['feature_id'], 'second')
        self.assertEqual(rebound['local']['feature_id'], 'second')
        self.assertEqual(rebound['body_id'], edge['body_id'])
        self.assertEqual(result.feature_step('last'), graph.feature_step('last'))
        self.assertTrue(1190 < result.latest_solid.volume < 1200)
        self.assertAlmostEqual(reopen(result).latest_solid.volume, result.latest_solid.volume)
        self.assertEqual(graph.to_data(), original)

    def test_unrelated_solids_do_not_replace_the_edited_stock(self):
        graph = FeatureGraph([box(), move('use', 'stock', 1), box('part', 2), move('last', 'part', 30)])
        prefix = editable_prefix(graph, 1)
        for additions, expected in (([box('independent', 3)], 'stock'),
                                    ([move('change', 'stock', 5), box('independent', 3)], 'change')):
            result = replay_after_edit(graph, 1, prefix.inserting(1, additions))
            self.assertEqual(result.feature_step('use').input_id, expected)
            self.assertAlmostEqual(result.results['use'].volume, 1000)
            self.assertAlmostEqual(result.results['independent'].volume, 300)
            self.assertEqual(result.features[-2:], graph.features[-2:])
            self.assertAlmostEqual(result.latest_solid.volume, 200)
            self.assertAlmostEqual(result.latest_solid.center().X, 30)

    def test_multibody_move_keeps_other_body_and_tail_targets(self):
        base = FeatureGraph([box(), box('other', 2, 'stock')])
        names = base.body_names['other']
        shift = Feature('shift', 'Shift', 'move', {'translation': [20, 0, 0], 'body_targets': [names[0]]}, 'other')
        tail = Feature('later', 'Later', 'move', {'translation': [0, 5, 0], 'body_targets': [names[1]]}, 'other')
        graph = base.inserting(2, [tail])
        result = replay_after_edit(graph, 2, base.inserting(2, [shift]))
        self.assertEqual(result.body_names['later'], names)
        self.assertEqual(result.feature_step('later').input_id, 'shift')
        first, second = result.latest_solid.solids()
        self.assertAlmostEqual(first.center().X, 20)
        self.assertAlmostEqual(first.center().Y, 0)
        self.assertAlmostEqual(second.center().X, 0)
        self.assertAlmostEqual(second.center().Y, 5)

    def test_failed_cut_keeps_recipes_and_rebuilds_after_reopen_and_edit(self):
        disabled = replace(box('off'), suppressed=True)
        graph = cut_graph(disabled, box('free', 2), move('last', 'free', 23))
        original = graph.to_data()
        failed = shift_stock(graph, 100)
        self.assertEqual([f.id for f in failed.features], ['stock', 'shift', 'plane', 'circle', 'cut',
                                                          'after', 'off', 'free', 'last'])
        self.assertEqual(failed.feature_step('cut').parameters['base_id'], 'shift')
        self.assertEqual(failed.feature_step('cut').input_id, 'circle')
        self.assertEqual(set(failed.replay_errors), {'cut'})
        self.assertTrue(failed.replay_errors['cut'])
        self.assertEqual(failed.blocked['cut'], failed.replay_errors['cut'])
        self.assertEqual(set(failed.blocked), {'cut', 'after', 'off'})
        self.assertEqual({f.id for f in failed.features if f.suppressed}, {'off'})
        self.assertNotIn('cut', failed.body_names)
        self.assertNotIn('after', failed.results)
        self.assertEqual(failed.latest_solid_id, 'last')
        self.assertAlmostEqual(failed.latest_solid.center().X, 23)
        self.assertEqual(graph.to_data(), original)
        for restored in (reopen(failed), reopen(failed, previous=failed)):
            self.assertEqual(restored.replay_errors, failed.replay_errors)
            self.assertEqual(restored.blocked, failed.blocked)
            self.assertEqual(restored.before('cut').replay_errors, {})
            self.assertEqual(editable_prefix(restored, 5).replay_errors, failed.replay_errors)
            restored.rebuild()
            restored.edit('last', parameters={'translation': [12, 0, 0]})
            self.assertAlmostEqual(restored.latest_solid.center().X, 12)
            appended = restored.inserting(len(restored.features), [move('extra', 'last', 7)])
            self.assertEqual(appended.replay_errors, failed.replay_errors)
            self.assertIs(appended.results['last'], restored.results['last'])
            fixed = appended.replacing(move('shift', 'stock', 1))
            self.assertEqual(fixed.replay_errors, {})
            self.assertEqual(fixed.blocked, {'off': 'Suppressed'})
            self.assertAlmostEqual(fixed.results['after'].volume, 1000 - 10 * math.pi)
            self.assertAlmostEqual(fixed.latest_solid.center().X, 19)
            self.assertNotIn('replay_ids', fixed.to_data())
            self.assertEqual(reopen(fixed).to_data(), fixed.to_data())

    def test_replay_an_earlier_repair_and_retry_multiple_failures(self):
        other = Feature('second', 'Second cut', 'primitive', {
            'type': 'box', 'dimensions': [2, 2, 12], 'operation': 'cut',
        }, 'stock')
        graph = cut_graph(other)
        failed = shift_stock(graph, 100)
        self.assertEqual(set(failed.replay_errors), {'cut', 'second'})
        self.assertEqual(failed.latest_solid_id, 'shift')
        self.assertAlmostEqual(failed.latest_solid.volume, 1000)
        prefix = editable_prefix(reopen(failed), 2)
        prefix.edit('shift', parameters={'translation': [0, 0, 0]})
        repaired = replay_after_edit(failed, 2, prefix)
        self.assertEqual(repaired.blocked, {})
        self.assertEqual(repaired.replay_errors, {})
        self.assertAlmostEqual(repaired.results['cut'].volume, graph.results['cut'].volume)
        self.assertAlmostEqual(repaired.latest_solid.volume, 960)

    def test_explicit_suppression_pauses_replay_until_the_input_returns(self):
        suppressed = cut_graph().with_suppression(['plane'], True)
        unchanged = replay_after_edit(suppressed, 1, editable_prefix(suppressed, 1))
        self.assertEqual(unchanged.to_data(), suppressed.to_data())
        failed = shift_stock(cut_graph(), 100)
        for key in ('cut', 'plane'):
            paused = failed.with_suppression([key], True)
            self.assertEqual(paused.replay_errors, {})
            self.assertEqual(paused.blocked[key], 'Suppressed')
            resumed = reopen(paused).with_suppression([key], False)
            self.assertEqual(resumed.replay_errors, failed.replay_errors)
            self.assertFalse(any(f.suppressed for f in resumed.features))
            resumed.edit('shift', parameters={'translation': [0, 0, 0]})
            self.assertEqual(resumed.blocked, {})
            self.assertNotIn('replay_ids', resumed.to_data())

    def test_repair_can_expose_another_failure_in_the_previously_blocked_chain(self):
        def slot(key, parent, x):
            return Feature(key, key, 'primitive', {
                'type': 'box', 'operation': 'cut', 'dimensions': [1, 1, 12], 'position': [x, 0, 0],
            }, parent)

        graph = FeatureGraph([box(), slot('first', 'stock', 0), slot('next', 'first', 3)])
        failed = reopen(shift_stock(graph, 100))
        self.assertEqual(set(failed.replay_errors), {'first'})
        self.assertIn('next', failed.blocked)
        failed.edit('shift', parameters={'translation': [-4, 0, 0]})
        self.assertEqual(set(failed.replay_errors), {'next'})
        self.assertAlmostEqual(failed.latest_solid.volume, 990)
        failed.edit('shift', parameters={'translation': [0, 0, 0]})
        self.assertEqual(failed.replay_errors, {})
        self.assertAlmostEqual(failed.latest_solid.volume, 980)
        with self.assertRaises(RebuildError):
            failed.edit('shift', parameters={'translation': [-4, 0, 0]})
        self.assertAlmostEqual(failed.latest_solid.volume, 980)

    def test_new_and_changed_recipes_remain_strict_and_transactional(self):
        failed = shift_stock(cut_graph(), 100)
        original = failed.to_data()
        bad = box('bad', -1)
        with self.assertRaises(RebuildError) as raised:
            failed.inserting(len(failed.features), [bad])
        self.assertEqual(raised.exception.feature_id, 'bad')
        self.assertEqual(raised.exception.repair_prefix()[0].replay_errors, failed.replay_errors)
        with self.assertRaises(RebuildError):
            failed.edit('cut', parameters={'distance': 0})
        with self.assertRaises(RebuildError):
            failed.replacing(box('stock', -1))
        with self.assertRaises(RebuildError):
            FeatureGraph(failed.features)
        strict = failed.to_data()
        del strict['replay_ids']
        with self.assertRaises(RebuildError):
            FeatureGraph.from_data(strict, previous=failed)
        for ids in ('cut', ['missing'], ['cut', 'cut'], [1]):
            with self.assertRaises(ValueError):
                FeatureGraph.from_data({**original, 'replay_ids': ids})
        self.assertEqual(failed.to_data(), original)

    def test_broken_dimension_owner_does_not_prevent_independent_geometry(self):
        steps = add_aliases([box(), box('linked', 'd0 / 2'), box('free', 3)], {}, {('stock', 'dimensions:0')})
        graph = FeatureGraph(bind_edited_fields(steps, {}, {'linked'}))
        prefix = editable_prefix(graph, 1)
        prefix.edit('stock', parameters=box().parameters)
        result = replay_after_edit(graph, 1, prefix)
        self.assertIn('dimension', result.replay_errors['linked'])
        self.assertAlmostEqual(result.latest_solid.volume, 300)
        restored = reopen(result).replacing(steps[0])
        self.assertEqual(restored.replay_errors, {})
        self.assertAlmostEqual(restored.results['linked'].volume, 500)


if __name__ == '__main__':
    unittest.main()
