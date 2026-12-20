"""Revolute→Slider→Revolute replay, linked limits, and native BREP inheritance."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np

from UI.model.assembly_animation import AssemblyMotion
from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.joint_origin import JOINT_CIRCLE_CENTER, live_joint_frame, prepare_joint_circle_center, prepare_joint_offset
from UI.model.rigid_joint import (
    drive_revolute_joint, drive_slider_joint, prepare_revolute_joint, prepare_slider_joint,
)
from UI.model.serial_joint import SERIAL_PARENT, serial_descendants
from UI.model.snapshot import load_snapshot, save_snapshot
from test_zz_assembly_motion import append_link, poses, rewrite_version


def neutral_chain(*, tilted=True, branch=False):
    rows = (('Ground', 'cylinder', (4., 7.), (0., 0., 0.)),
            ('Revolute pin', 'cylinder', (2., 4.), (0., 0., 5.5)),
            ('Slider support', 'cylinder', (3., 5.), (12., 3., 2.)),
            ('Slider pin', 'cylinder', (2., 4.), (12., 3., 11.)),
            ('Wrist support', 'cylinder', (3., 4.), (19., 5., 8.)),
            ('Wrist pin', 'cylinder', (2., 3.), (19., 5., 11.5)),
            ('Marker', 'box', (2., 3., 4.), (24., 7., 13.)),
            ('Detached', 'box', (3., 4., 5.), (44., 30., 5.)))
    if branch:
        rows += (('Branch support', 'cylinder', (2., 4.), (9., 16., 1.)),
                 ('Branch pin', 'cylinder', (1.5, 3.), (9., 16., 4.5)),
                 ('Branch marker', 'box', (2., 3., 4.), (12., 17., 5.)))
    items = []
    for label, kind, dimensions, position in rows:
        items.append(Feature.create(label, 'primitive',
                                    dict(type=kind, dimensions=list(dimensions), position=list(position)),
                                    items[-1].id if items else None))
    base = items[-1].id
    baseline = FeatureGraph(items)
    names = baseline.body_names[base]
    carriers = (('Carrier', (1, 2, 8) if branch else (1, 2)), ('Rail', (3, 4)), ('Wrist', (5, 6)))
    if branch:
        carriers += (('Branch', (9, 10)),)
    for title, indices in carriers:
        comp = Feature.create(title, 'component_create', new_component_parameters(title))
        items.extend((comp, Feature.create('Assign', 'component_assign', dict(
            body_ids=[names[i] for i in indices], destination=comp.id), base)))
    elbow = Feature.create('Perpendicular carrier rail', 'move', dict(
        rotation=[0., 90., 0.], pivot=[12., 3., 7.], body_targets=list(names[2:7])), base)
    items.append(elbow)
    if tilted:
        items.append(Feature.create('Orient assembly', 'move', dict(
            rotation=[21., -35., 19.], translation=[-10., 4., 13.], body_targets=list(names)), elbow.id))
    graph = FeatureGraph(items, previous=baseline)
    body = graph.latest_solid
    edges = body.edges()
    origins = []
    pairs = ((0, 1), (2, 3), (4, 5), (8, 9)) if branch else ((0, 1), (2, 3), (4, 5))
    for i, j in pairs:
        first, second = (body.solids()[k] for k in (i, j))
        pair = min(((a, b) for a in first.edges() if a.geom_type == cad.GeomType.CIRCLE
                    for b in second.edges() if b.geom_type == cad.GeomType.CIRCLE),
                   key=lambda ab: (ab[0].arc_center - ab[1].arc_center).length)
        for rim in pair:
            edge = next(k for k, item in enumerate(edges) if item.is_same(rim))
            source, args = prepare_joint_circle_center(graph, edge)
            origins.append(Feature.create(f'Axis {len(origins)}', JOINT_CIRCLE_CENTER, args, source))
    graph = graph.inserting(len(graph.features), origins)
    for origin in origins:
        graph = prepare_joint_offset(graph, origin.id, (0., 0., 0.), body_attached=True)
    return graph, tuple(origin.id for origin in origins)


def append_joint(graph, kind, moving, support, *, coordinate=0., follow=False, limits=None):
    if kind == REVOLUTE_JOINT_KIND:
        base, args = prepare_revolute_joint(graph, moving, support, angle=coordinate,
                                            limits=limits, follow_support=follow)
    else:
        base, args = prepare_slider_joint(graph, moving, support, distance=coordinate,
                                          limits=limits, follow_support=follow)
    feature = Feature.create('Native following joint' if follow else 'Native root joint', kind, args, base)
    new = graph.inserting(len(graph.features), (feature,))
    if feature.id not in new.results:
        raise AssertionError(new.blocked)
    return new, feature


def native_chain(*, tilted=True, add_link=False):
    neutral, origins = neutral_chain(tilted=tilted)
    g, first = append_joint(neutral, REVOLUTE_JOINT_KIND, origins[1], origins[0], coordinate=24.,
                            limits={'minimum': -70., 'maximum': 100.})
    g, second = append_joint(g, SLIDER_JOINT_KIND, origins[3], origins[2], coordinate=2.5,
                             follow=True, limits={'minimum': -4., 'maximum': 10.})
    g, third = append_joint(g, REVOLUTE_JOINT_KIND, origins[5], origins[4], coordinate=-27.,
                            follow=True, limits={'minimum': -120., 'maximum': 90.})
    link = None
    if add_link:
        g, link = append_link(g, first, second, (48., 5.))
    return neutral, g, (first, second, third), link, origins


def location_vector(location, vector):
    return tuple((location * cad.Pos(*vector)).position)


class SerialJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.neutral, cls.graph, cls.steps, _, cls.origins = native_chain()

    def test_downstream_breps_and_centers_follow_parent_with_local_drives_held(self):
        initial, (a, b, c) = self.graph, self.steps
        neutral = self.neutral
        self.assertNotIn(SERIAL_PARENT, a.parameters)
        self.assertEqual(b.parameters[SERIAL_PARENT], a.id)
        self.assertEqual(c.parameters[SERIAL_PARENT], b.id)
        self.assertEqual(serial_descendants(initial.features, [a.id], solved=initial.results), (b.id, c.id))
        axis = live_joint_frame(neutral, self.origins[0]).location
        turn = axis * cad.Rot(0., 0., 43.) * axis.inverse()
        updated = drive_revolute_joint(initial, a.id, 67.)
        self.assertEqual(poses(updated, self.steps), (67., 2.5, -27.))
        for index, (prior, after) in enumerate(zip(initial.latest_solid.solids(), updated.latest_solid.solids(), strict=True)):
            if index in (0, 7):
                self.assertTrue(prior.is_same(after))
            else:
                self.assertTrue(prior.wrapped.IsPartner(after.wrapped))
                np.testing.assert_allclose(location_vector(turn, tuple(prior.center())), tuple(after.center()), atol=1e-8)
        prior_support = live_joint_frame(updated, self.origins[2])
        moved = drive_slider_joint(updated, b.id, 5.)
        travel = prior_support.z_dir * 2.5
        for index, (before, after) in enumerate(zip(updated.latest_solid.solids(), moved.latest_solid.solids(), strict=True)):
            if index in (3, 4, 5, 6):
                np.testing.assert_allclose(tuple(after.center() - before.center()), tuple(travel), atol=1e-8)
            else:
                self.assertTrue(before.is_same(after))
        repeated = drive_revolute_joint(updated, a.id, 24.)
        for old, again in zip(initial.latest_solid.solids(), repeated.latest_solid.solids(), strict=True):
            np.testing.assert_allclose(tuple(old.center()), tuple(again.center()), atol=1e-8)

    def test_two_branches_share_one_moving_support_and_replay_through_an_upstream_edit(self):
        neutral, origins = neutral_chain(branch=True)
        a_graph, a = append_joint(neutral, REVOLUTE_JOINT_KIND, origins[1], origins[0], coordinate=24.)
        b_graph, b = append_joint(a_graph, SLIDER_JOINT_KIND, origins[3], origins[2], coordinate=2.5, follow=True)
        c_graph, c = append_joint(b_graph, REVOLUTE_JOINT_KIND, origins[5], origins[4], coordinate=-27., follow=True)
        graph, d = append_joint(c_graph, REVOLUTE_JOINT_KIND, origins[7], origins[6], coordinate=18., follow=True)
        self.assertEqual(serial_descendants(graph.features, [a.id]), (b.id, c.id, d.id))
        self.assertEqual(d.parameters[SERIAL_PARENT], a.id)
        self.assertTrue(d.parameters['shared_stationary'])
        driven = drive_slider_joint(graph, b.id, 4.)
        for index in (0, 1, 2, 7, 8, 9, 10):
            old, new = graph.latest_solid.solids()[index], driven.latest_solid.solids()[index]
            # This sibling is replayed atop a different prefix, so its
            # TopLoc datum node can be new while its exact shape/pose match.
            self.assertTrue(old.wrapped.IsPartner(new.wrapped))
            self.assertLess((old.center() - new.center()).length, 1.e-8)
            old_frame, new_frame = cad.Plane(old.location), cad.Plane(new.location)
            self.assertLess((old_frame.x_dir - new_frame.x_dir).length, 1.e-8)
            self.assertLess((old_frame.z_dir - new_frame.z_dir).length, 1.e-8)
            if index in (0, 7):
                self.assertTrue(old.is_same(new))
        mount = next(step for step in neutral.features if step.name == 'Orient assembly')
        params = dict(mount.parameters)
        shift = np.array((3., -2., 5.))
        params['translation'] = list(map(float, np.asarray(params['translation']) + shift))
        shifted = driven.replacing(replace(mount, parameters=params))
        self.assertFalse(shifted.blocked)
        for before, after in zip(driven.latest_solid.solids(), shifted.latest_solid.solids(), strict=True):
            np.testing.assert_allclose(tuple(after.center() - before.center()), shift, atol=1e-8)

    def test_serial_edges_are_explicit_and_never_reattach_to_a_different_owner(self):
        a,b,c = self.steps
        first = self.graph.before(b.id)
        with self.assertRaisesRegex(ValueError, 'support for another'):
            append_joint(first, SLIDER_JOINT_KIND, self.origins[3], self.origins[2])
        with self.assertRaisesRegex(ValueError, 'earlier active'):
            append_joint(first, SLIDER_JOINT_KIND, self.origins[3], self.origins[0], follow=True)
        for forgery in (b.id, c.id, '', True):
            with self.subTest(forgery=forgery):
                try:
                    failed = self.graph.replacing(replace(b, parameters={**b.parameters, SERIAL_PARENT: forgery}))
                except RebuildError:
                    # A forward, invalid or cyclic declaration is rejected
                    # before any geometry changes.
                    self.assertIn(forgery, (b.id, c.id, '', True))
                else:
                    # An earlier ID with the wrong owner fails at replay.
                    self.assertNotIn(b.id, failed.results)
        wrong = self.graph.replacing(replace(c, parameters={**c.parameters, SERIAL_PARENT: a.id}))
        self.assertNotIn(c.id, wrong.results)
        self.assertIn('exact support', wrong.blocked[c.id])

    def test_suppressed_parent_blocks_dependents_then_restores_original_identities(self):
        a,b,c = self.steps
        off = self.graph.with_suppression([a.id], True)
        self.assertNotIn(a.id, off.results)
        self.assertNotIn(b.id, off.results)
        self.assertNotIn(c.id, off.results)
        self.assertIn('exact support', off.blocked[b.id])
        on = off.with_suppression([a.id], False)
        self.assertEqual(self.graph.to_data(), on.to_data())
        self.assertEqual(on.body_names[on.latest_solid_id], self.graph.body_names[self.graph.latest_solid_id])

    def test_playback_child_and_parent_drive_compose_in_timeline_order(self):
        _, ready, steps, link, _ = native_chain(add_link=True)
        plan = AssemblyMotion(ready)
        self.assertTrue(plan.serial)
        self.assertEqual(plan.focused_drivers(link=link.id), (0, None))
        self.assertEqual(plan.focused_drivers(joint=steps[-1].id), (None, 0))
        for time, drivers in ((0., (0, None)), (.7, (0, None)), (1.3, (1, 0)), (.44, (None, 0))):
            with self.subTest(time=time, drivers=drivers):
                transforms, current = plan.frame(time, drivers)
                endpoint = steps[1] if drivers[0] == 1 else steps[0]
                value = current[0][drivers[0] or 0]
                candidate = (drive_slider_joint(ready, endpoint.id, value) if endpoint.kind == SLIDER_JOINT_KIND
                             else drive_revolute_joint(ready, endpoint.id, value))
                candidate = drive_revolute_joint(candidate, steps[2].id, current[1][0])
                for group, transform in zip(plan.groups, transforms, strict=True):
                    for body in group:
                        initial = ready.latest_solid.solids()[body]
                        actual = candidate.latest_solid.solids()[body]
                        np.testing.assert_allclose(location_vector(transform, tuple(initial.center())),
                                                   tuple(actual.center()), atol=2e-7)
        with self.assertRaisesRegex(ValueError, 'linked Slider|maximum'):
            drive_revolute_joint(ready, steps[0].id, 100.)

    def test_reviewed_pose_capture_applies_one_linked_edit_and_no_partial_results(self):
        _, ready, steps, link, _ = native_chain(add_link=True)
        plan = AssemblyMotion(ready)
        _, frame = plan.frame(1.7, (1, 0))
        candidate = plan.capture(ready, frame)
        self.assertEqual(poses(candidate, steps), (*frame[0], *frame[1]))
        self.assertEqual(candidate.results[link.id], ready.results[link.id])
        self.assertIs(plan.capture(ready, plan.initial), ready)
        with self.assertRaisesRegex(ValueError, 'shared Motion Link range'):
            plan.capture(ready, ((frame[0][0], frame[0][1] + .1), frame[1]))
        with self.assertRaisesRegex(ValueError, 'outside its joint limits'):
            plan.capture(ready, (frame[0], (999.,)))
        with self.assertRaisesRegex(ValueError, 'model changed'):
            plan.capture(candidate, frame)
        self.assertEqual(poses(ready, steps), (24., 2.5, -27.))

    def test_deleting_parent_lists_followers_and_links_but_not_body_or_origin_features(self):
        _, graph, steps, link, _ = native_chain(add_link=True)
        dependencies = graph.deletion_order(steps[0].id)
        self.assertEqual([x.id for x in dependencies], [step.id for step in (*steps, link)])
        cleaned = graph.without_features(dependencies)
        self.assertFalse(any(step.id in cleaned.results for step in steps))
        self.assertEqual(cleaned.body_names[cleaned.latest_solid_id], graph.body_names[graph.latest_solid_id])

    def test_archive_version_gates_current_and_history(self):
        graph = self.graph
        with TemporaryDirectory() as folder:
            path = Path(folder, 'serial.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), graph.to_data())
            self.assertEqual(rewrite_version(path, 238), 239)
            with self.assertRaisesRegex(ValueError, 'following assembly joint archive version'):
                load_snapshot(path)
