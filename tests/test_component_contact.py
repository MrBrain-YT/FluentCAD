"""Contracts for saved contact policies and bounded root-box motion."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from UI.model.component_contact import (
    CONTACT_SETTINGS_KIND, ORIENTED_SOLVER, Participant, active_contact_settings, contact_settings, solve_contact_motion,
)
from UI.model.component_graph import new_component_parameters
from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.oriented_box_contact import OrientedBox
from UI.model.snapshot import load_snapshot, save_snapshot


def cube(identity, x, y=0.):
    return Participant(identity, identity, identity, ((x, y, 0.), (x + 10., y + 10., 10.)))


def assembly():
    steps = []
    previous = None
    for i, x in enumerate((0., 20., 40.)):
        box = Feature.create(f'Box {i}', 'primitive',
                             {'type': 'box', 'position': [x, 0., 0.], 'dimensions': [10., 10., 10.]}, previous)
        previous = box.id
        steps.append(box)
    base = FeatureGraph(steps)
    names = base.body_names[previous]
    parts = []
    for i, label in enumerate(('Moving', 'Near', 'Far')):
        part = Feature.create(label, 'component_create', new_component_parameters(label))
        assignment = Feature.create(f'{label} ownership', 'component_assign',
                                    {'destination': part.id, 'body_ids': [names[i]]}, previous)
        steps.extend((part, assignment))
        parts.append(part)
    return FeatureGraph(steps, previous=base), tuple(parts)


def with_policy(graph, mode, pairs, *, solver=None):
    settings = {'mode': mode, 'sets': [{'name': 'Pair', 'components': list(pairs)}] if pairs else []}
    if solver is not None:
        settings['solver'] = solver
    step = Feature.create('Contact Settings', CONTACT_SETTINGS_KIND, settings)
    return graph.inserting(len(graph.features), [step]), step


class ContactPolicyTest(unittest.TestCase):
    def test_swept_box_stops_for_nearest_penetration_but_can_slide_or_retreat(self):
        a, b, c = cube('a', 0.), cube('b', 20.), cube('c', 45.)
        motion = solve_contact_motion(a, [c, b], (70., 0., 0.))
        self.assertEqual(motion.blocker, 'b')
        self.assertAlmostEqual(motion.displacement[0], 10. - 1.e-6, places=9)
        touching = cube('d', 10.)
        self.assertEqual(solve_contact_motion(a, [touching], (-7., 0., 0.)).displacement, (-7., 0., 0.))
        self.assertEqual(solve_contact_motion(a, [touching], (0., 7., 0.)).displacement, (0., 7., 0.))
        self.assertEqual(solve_contact_motion(a, [touching], (7., 0., 0.)).displacement, (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'already overlap'):
            solve_contact_motion(a, [cube('e', 9.)], (1., 0., 0.))

    def test_oriented_box_stop_uses_rotated_axes_not_aabb(self):
        frame = ((.6, .8, 0.), (-.8, .6, 0.), (0., 0., 1.))
        def body(label, center):
            return Participant(label, label, label, OrientedBox(center, frame, (2., 1.5, 1.)))
        moving = body('moving', (0., 0., 0.))
        obstacle = body('near', (4.8, 6.4, 0.))
        later = body('far', (7.2, 9.6, 0.))
        # Their enclosing world AABBs overlap during the pass, but their
        # actual swept boxes remain separated along the second local axis.
        bypass = body('bypass', (2., 8.5, 0.))
        result = solve_contact_motion(moving, (later, bypass, obstacle), (12., 16., 0.))
        self.assertEqual(result.blocker, 'near')
        self.assertAlmostEqual(result.displacement[0], 2.4 - .6e-6, places=10)
        self.assertAlmostEqual(result.displacement[1], 3.2 - .8e-6, places=10)
        self.assertEqual(solve_contact_motion(moving, (bypass,), (12., 16., 0.)).displacement, (12., 16., 0.))

    def test_rotated_obstacle_stops_translation_and_round_trips(self):
        from math import sqrt
        from UI.model.component_placement import RIGID_POSITION_SET_KIND, prepare_position_set, rigid_arguments
        from UI.model.component_rigid_motion import RootRigidMotion

        graph, (moving, near, _) = assembly()
        near_entry = graph.results[near.id]
        plan = prepare_position_set(graph, [near_entry.occurrence.identity], allow_single=True)
        pivot = tuple(graph.latest_solid.solids()[1].center())
        pose = RootRigidMotion(rotation=(0, 0, 45), pivot=pivot)
        turn = Feature.create('Turn obstacle', RIGID_POSITION_SET_KIND, rigid_arguments(plan, [pose]), plan.source)
        rotated = graph.inserting(len(graph.features), [turn])
        legacy, _ = with_policy(rotated, 'sets', (moving.id, near.id))
        with self.assertRaisesRegex(ValueError, 'world-axis box'):
            prepare_placement(legacy, moving.id, (35., 0., 0.))
        oriented, _ = with_policy(rotated, 'sets', (moving.id, near.id), solver=ORIENTED_SOLVER)
        source, args = prepare_placement(oriented, moving.id, (35., 0., 0.))
        self.assertAlmostEqual(args['translation'][0], 15. - 5.*sqrt(2.) - 1.e-6, places=8)
        step = Feature.create('Capture oriented position', PLACEMENT_KIND, args, source)
        candidate = oriented.inserting(len(oriented.features), [step])
        self.assertEqual(candidate.latest_solid_id, step.id)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'assembly.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 163)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1].parameters, args)
        self.assertEqual(restored.latest_solid_id, step.id)

    def test_selected_contact_is_not_all_contacts_and_policy_can_be_disabled(self):
        graph, (moving, near, far) = assembly()
        selected, policy = with_policy(graph, 'sets', (moving.id, far.id))
        self.assertEqual(active_contact_settings(selected.features, selected.results)[0], policy.id)
        _, args = prepare_placement(selected, moving.id, (60., 0., 0.))
        self.assertAlmostEqual(args['translation'][0], 30. - 1.e-6, places=9)
        self.assertEqual(args['contact']['settings'], policy.id)
        all_contacts, _ = with_policy(selected, 'all', (moving.id, far.id))
        _, args = prepare_placement(all_contacts, moving.id, (60., 0., 0.))
        self.assertAlmostEqual(args['translation'][0], 10. - 1.e-6, places=9)
        disabled, _ = with_policy(all_contacts, 'off', (moving.id, far.id))
        _, args = prepare_placement(disabled, moving.id, (60., 0., 0.))
        self.assertEqual(args['translation'], [60., 0., 0.])
        self.assertNotIn('contact', args)

    def test_captured_contact_position_reopens_without_moving_obstacles_and_stales_on_edit(self):
        graph, (moving, near, _) = assembly()
        graph, policy = with_policy(graph, 'sets', (moving.id, near.id))
        source, args = prepare_placement(graph, moving.id, (35., 0., 0.))
        step = Feature.create('Capture position', PLACEMENT_KIND, args, source)
        candidate = graph.inserting(len(graph.features), [step])
        self.assertEqual(candidate.latest_solid_id, step.id)
        before, after = graph.latest_solid.solids(), candidate.latest_solid.solids()
        self.assertAlmostEqual(after[0].center().X - before[0].center().X, 10. - 1.e-6, places=8)
        self.assertTrue(all(b.is_same(a) for a, b in zip(before[1:], after[1:], strict=True)))
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc, 'assembly.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 102)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1].parameters, args)
        near_box = candidate.features[1]
        changed = replace(near_box, parameters={**near_box.parameters, 'position': [22., 0., 0.]})
        rebuilt = candidate.replacing(changed)
        self.assertNotIn(step.id, rebuilt.results)
        self.assertIn('altered this contact stop', rebuilt.blocked[step.id])
        self.assertIn(policy.id, rebuilt.results)

    def test_contact_policy_checks_unique_components_and_names(self):
        for rows in ([{'name': 'Pair', 'components': ['a', 'a']}],
                     [{'name': 'Pair', 'components': ['a', 'b']}, {'name': 'PAIR', 'components': ['c', 'd']}]):
            with self.assertRaises(ValueError):
                contact_settings({'mode': 'sets', 'sets': rows})
