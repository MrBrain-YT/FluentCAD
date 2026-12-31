"""Free assembly translations must be atomic, replayable and constraint-safe."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from test_motion_link import assembly, link_for
from test_nested_component_rigid_group import nested_fixture
from test_rigid_group import fixture, joined
from test_zz_slider_contact_drive import fixture as slider_fixture
from test_zz_tangent_relationship import assemble, fixture as tangent_fixture
from UI.model.component_graph import (
    AS_BUILT_JOINT_KIND, RIGID_GROUP_KIND, RIGID_JOINT_KIND, create_components_from_bodies,
)
from UI.model.component_ground import set_parent_ground
from UI.model.component_pin import set_component_pin
from UI.model.component_placement import PLACEMENT_KIND, POSITION_SET_KIND, PositionSetPlan
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_PLANE_METHOD
from UI.model.rigid_group_drag import build_plan
from UI.model.rigid_joint import (
    drive_slider_joint, prepare_as_built_joint, prepare_rigid_group, prepare_rigid_joint,
)


_DELTA = (4.25, -7.5, 12.)


class RigidGroupDragTest(TestCase):
    def assert_translation(self, before, after, indices, offset=_DELTA, *, replay=False):
        self.assertEqual(after.body_names[after.latest_solid_id], before.body_names[before.latest_solid_id])
        self.assertFalse(before.results.keys() - after.results.keys())
        for i, (old, new) in enumerate(zip(before.latest_solid.solids(), after.latest_solid.solids(), strict=True)):
            if not replay:
                self.assertTrue(old.wrapped.IsPartner(new.wrapped))
            delta = cad.Vector(*offset) if i in indices else cad.Vector()
            self.assertLess((new.center() - old.center() - delta).length, 1.e-7)
            for axis in ('x_dir', 'z_dir'):
                self.assertLess((getattr(cad.Plane(old.location), axis)
                                 - getattr(cad.Plane(new.location), axis)).length, 1.e-8)

    def test_drag_from_anchor_or_payload_preserves_current_pose_and_replays(self):
        base, anchor, movers, _, _ = fixture()
        graph, joint = joined(base, anchor, movers)
        plane = Feature.create('Attached datum', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': movers[1].id}, joint.id)
        graph = graph.inserting(len(graph.features), [plane])
        graph.set_parameters({'fixed_x': '12', 'spin': '-58'})
        original = graph.to_data()
        for index in (0, 2, 4):
            plan = build_plan(graph, index)
            self.assertIs(plan.graph, graph)
            self.assertEqual(plan.groups, ((0, 1, 2, 3, 4),))
            self.assertEqual(plan.target, 0)
            self.assertEqual(plan.initial, (0., 0., 0.))
            self.assertEqual(plan.bounds, ((-1.e6, 1.e6),) * 3)
            self.assertEqual(plan.angular, (False,) * 3)
            self.assertEqual(plan.periodic, (False,) * 3)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('preview rebuilt the graph')):
            for offset in (plan.initial, _DELTA, (1.e6, 0., -1.e6)):
                location, = plan.coordinates(offset)
                self.assertIsInstance(location, cad.Location)
                self.assertEqual(tuple(location.position), offset)
            self.assertIs(plan.capture(plan.initial), graph)
            self.assertIs(plan.capture((1.e-10, 0., 0.)), graph)
        with patch.object(FeatureGraph, '_build', wraps=FeatureGraph._build) as rebuild:
            moved = plan.capture(_DELTA)
            self.assertEqual(rebuild.call_count, 1)
        placement, revised, datum = moved.features[-3:]
        self.assertEqual(placement.kind, POSITION_SET_KIND)
        self.assertEqual(len(placement.parameters['placements']), 3)
        self.assertEqual(revised, replace(joint, input_id=placement.id))
        self.assertEqual(datum, plane)
        self.assertEqual(graph.to_data(), original)
        self.assert_translation(graph, moved, range(5))
        self.assert_translation(graph, FeatureGraph.from_data(moved.to_data()), range(5), replay=True)
        again = build_plan(moved, 1).capture(_DELTA)
        self.assert_translation(moved, again, range(5))
        self.assertTrue(all(entry['prior'] == placement.id for entry in again.features[-3].parameters['placements']))

    def test_rigid_pair_translates_both_components_including_payload(self):
        base, anchor, movers, _, _ = fixture()
        for kind, prepare in ((RIGID_JOINT_KIND, prepare_rigid_joint), (AS_BUILT_JOINT_KIND, prepare_as_built_joint)):
            kwargs = dict(mode='full', offset=(1., -2., 3.), angle=58.) if kind == RIGID_JOINT_KIND else {}
            source, args = prepare(base, movers[0].id, anchor.id, **kwargs)
            joint = Feature.create('Pair', kind, args, source)
            graph = base.inserting(len(base.features), (joint,))
            for i in (0, 1, 2):
                plan = build_plan(graph, i)
                self.assertEqual(plan.groups, ((0, 1, 2),))
            moved = plan.capture(_DELTA)
            self.assert_translation(graph, moved, range(3))
            self.assertEqual(moved.feature_step(joint.id).parameters, args)
            other = build_plan(moved, 4)
            self.assertEqual(other.groups, ((3, 4),))
            self.assert_translation(moved, other.capture(_DELTA), (3, 4))

    def test_linked_peers_keep_their_drives_and_share_the_new_input(self):
        pair, hinge, slider, _, _ = assembly()
        base, _ = create_components_from_bodies(pair.before(hinge.id), [(6, 'Free')])
        pair = base.inserting(len(base.features), (hinge, slider))
        graph, link = link_for(pair, hinge, slider)
        for index in range(6):
            with self.subTest(index=index), self.assertRaises(ValueError):
                build_plan(graph, index)
        plan = build_plan(graph, 6)
        self.assertEqual(plan.groups, ((6,),))
        moved = plan.capture(_DELTA)
        placement, first, second, relation = moved.features[-4:]
        self.assertEqual(placement.kind, PLACEMENT_KIND)
        self.assertEqual(first, replace(hinge, input_id=placement.id))
        self.assertEqual(second, replace(slider, input_id=placement.id))
        self.assertEqual(relation, link)
        self.assert_translation(graph, moved, (6,))
        self.assertIn(link.id, drive_slider_joint(moved, slider.id, 4.).results)
        suppressed = pair.with_suppression([hinge.id], True)
        restored = build_plan(suppressed, 6).capture(_DELTA).with_suppression([hinge.id], False)
        self.assert_translation(pair, restored, (6,))

    def test_locked_anchor_root_support_and_unsolved_joint_are_never_dragged(self):
        base, anchor, movers, _, root = fixture()
        occurrence = base.results[anchor.id].occurrence
        pinned = set_component_pin(base, occurrence, True)
        graph, _ = joined(pinned, anchor, movers)
        for index in range(5):
            with self.assertRaises(ValueError):
                build_plan(graph, index)
        source, args = prepare_as_built_joint(base, movers[0].id, root.id)
        step = Feature.create('Root attachment', AS_BUILT_JOINT_KIND, args, source)
        graph = base.inserting(len(base.features), (step,))
        for index in (1, 2, 5):
            with self.assertRaises(ValueError):
                build_plan(graph, index)
        blocked = graph.with_suppression([root.id], True)
        with self.assertRaises(ValueError):
            build_plan(blocked, 2)

    def test_grounded_payload_follows_and_unrelated_ungrounded_child_stays_put(self):
        base, anchor, movers, _, _, child, leaf, _ = nested_fixture()
        graph, _ = joined(base, anchor, movers)
        self.assertEqual(build_plan(graph, 0).groups, ((0, 1, 3, 4),))
        for key in (child, leaf):
            base = set_parent_ground(base, base.results[key].occurrence.identity, True)
        graph, _ = joined(base, anchor, movers)
        plan = build_plan(graph, 2)
        self.assertEqual(plan.groups, ((0, 1, 2, 3, 4),))
        self.assert_translation(graph, plan.capture(_DELTA), range(5))

    def test_explicit_child_follows_its_group_with_the_remaining_native_travel(self):
        base, anchor, movers, *_ = nested_fixture()

        def group(fixed, first):
            source, args = prepare_rigid_group(base, fixed.id, [first.id, movers[1].id], include_children=True)
            step = Feature.create('All children', RIGID_GROUP_KIND, args, source)
            return base.inserting(len(base.features), (step,))

        graph = group(anchor, movers[0])
        graph.set_parameters({'fixed_x': '12', 'spin': '41'})
        plan = build_plan(graph, 2)
        self.assertEqual(plan.groups, ((0, 1, 2, 3, 4),))
        # The entire subtree now moves before the joint. The previous
        # follower rotation no longer consumes any of this translation.
        self.assertEqual(plan.bounds, ((-1.e6, 1.e6),) * 3)
        for call in (plan.coordinates, plan.capture):
            with self.assertRaises(ValueError):
                call((1.e6 + 1., 0., 0.))
        self.assert_translation(graph, plan.capture(_DELTA), range(5))
        anchored = group(movers[0], anchor)
        for pick in (0, 1, 2, 4):
            with self.subTest(pick=pick):
                drag = build_plan(anchored, pick)
                self.assertEqual(drag.groups, ((0, 1, 2, 3, 4),))
                moved = drag.capture(_DELTA)
                self.assert_translation(anchored, moved, range(5))
                self.assert_translation(anchored, FeatureGraph.from_data(moved.to_data()), range(5), replay=True)

    def test_stationary_slider_occurrence_and_tangent_support_cannot_move(self):
        graph, slider, _ = slider_fixture(mode='off')
        base = graph.before(slider.id)
        station = next(step for step in base.features if step.kind == 'component_create' and step.name == 'Fixed')
        # Also protect a stationary payload that carries no origin of its own.
        assign = Feature.create('Bracket', 'component_assign', {
            'destination': station.id, 'body_ids': [base.body_names[base.latest_solid_id][2]],
        }, base.latest_solid_id)
        graph = base.inserting(len(base.features), (assign, slider))
        self.assertIn(slider.id, graph.results)
        for index in (0, 1, 2):
            with self.assertRaises(ValueError):
                build_plan(graph, index)
        self.assert_translation(graph, build_plan(graph, 3).capture(_DELTA), (3,))
        graph, joints, faces = tangent_fixture(driver=None)
        tangent, _ = assemble(graph, joints[0], faces)
        for index in (4, 5):
            with self.assertRaises(ValueError):
                build_plan(tangent, index)

    def test_free_translation_respects_a_replayable_contact_stop(self):
        graph, slider, policy = slider_fixture(mode='sets', selected=('Near stop', 'Far stop'))
        with self.assertRaises(ValueError):
            build_plan(graph, 3)
        base = graph.before(slider.id)
        graph = base.inserting(len(base.features), (policy, slider))
        plan = build_plan(graph, 3)
        request = (0., 0., 50.)
        location, = plan.coordinates(request)
        self.assertAlmostEqual(location.position.Z, 16. - 1.e-6)
        moved = plan.capture(request)
        self.assert_translation(graph, moved, (3,), tuple(location.position))
        self.assertEqual(moved.features[-2].parameters['contact']['settings'], policy.id)

    def test_commit_rejects_a_valid_rebuild_in_the_wrong_pose(self):
        base, anchor, movers, _, _ = fixture()
        graph, _ = joined(base, anchor, movers)
        plan = build_plan(graph, 1)
        original = graph.to_data()
        arguments = PositionSetPlan.arguments

        def incorrect(positions, offsets):
            return arguments(positions, ((2., 0., 0.),) * len(offsets))

        with patch.object(PositionSetPlan, 'arguments', incorrect), self.assertRaisesRegex(ValueError, 'match'):
            plan.capture(_DELTA)
        self.assertEqual(graph.to_data(), original)

    def test_invalid_or_stale_previews_cannot_commit(self):
        base, anchor, movers, _, _ = fixture()
        graph, joint = joined(base, anchor, movers)
        self.assertIsNone(build_plan(base, 0))
        self.assertIsNone(build_plan(graph, 5))
        self.assertIsNone(build_plan(graph, -1))
        self.assertIsNone(build_plan(graph, 6))
        self.assertIsNone(build_plan(graph.with_suppression([joint.id], True), 2))
        plan = build_plan(graph, 0)
        for values in ((0.,), (0., 1., 2., 3.), (float('nan'), 0., 0.), (0., -1.e6 - 1., 0.), (0., True, 0.)):
            for call in (plan.coordinates, plan.capture):
                with self.subTest(values=values), self.assertRaises(ValueError):
                    call(values)
        graph.set_parameters({'fixed_x': '-30', 'spin': '28'})
        for call in (plan.coordinates, plan.capture):
            with self.assertRaises(ValueError):
                call(_DELTA)
        plan = build_plan(graph, 0)
        graph.body_names[joint.id] = tuple(reversed(graph.body_names[joint.id]))
        for call in (plan.coordinates, plan.capture):
            with self.assertRaises(ValueError):
                call(_DELTA)
        with self.assertRaises(ValueError):
            build_plan(graph, 2)
