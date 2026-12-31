"""Compare viewport joint transforms with the actual captured CAD bodies."""

from unittest import TestCase
from unittest.mock import patch

import build123d as cad

import test_ball_joint as ball
import test_cylindrical_joint as cylindrical
import test_pin_slot_joint as pin
import test_planar_joint as planar
import test_revolute_joint as revolute
from test_component_contact import with_policy
from UI.model.component_pin import set_component_pin
from UI.model.feature_graph import FeatureGraph
from UI.model.multiaxis_drag import build_plan
from UI.model.rigid_joint import (
    CYLINDRICAL_LIMITS, EXTENDED_MOTION_LIMITS, MAX_JOINT_GAP_MM,
    drive_cylindrical_joint, drive_planar_joint,
)
from UI.model.transforms import place_bodies


_TILT = (29., -21., 44.)


def _examples():
    base, moving, fixed, _ = revolute.fixture(tilt=_TILT)
    graph, step = ball.joined(base, moving, fixed, (24., -31., 175.))
    yield graph, step, (24., -31., 175.), (119., 78., 221.), (True, True, True)

    base, moving, fixed, _ = pin.fixture(tilt=_TILT)
    graph, step = pin.joined(base, moving, fixed, distance=-5., angle=199.)
    yield graph, step, (-5., 199.), (17., -249.), (False, True)

    base, moving, fixed, _, _ = planar.fixture(tilt=_TILT)
    graph, step = planar.joined(base, moving, fixed, xy=(2., -4.), angle=44.)
    yield graph, step, (2., -4., 44.), (-17., 5., -196.), (False, False, True)

    base, moving, fixed, _ = cylindrical.fixture(tilt=_TILT)
    graph, step = cylindrical.jointed(base, moving, fixed, distance=7., angle=-229.)
    yield graph, step, (7., -229.), (0., 0.), (False, True)


class MultiaxisDragTest(TestCase):
    def assert_preview(self, graph, candidate, location):
        self.assertIsInstance(location, cad.Location)
        old, new = graph.latest_solid.solids(), candidate.latest_solid.solids()
        for i, (body, rebuilt) in enumerate(zip(old, new, strict=True)):
            self.assertTrue(body.wrapped.IsPartner(rebuilt.wrapped))
            expected = body.moved(location) if i in (1, 2) else body
            for a, b in zip(expected.vertices(), rebuilt.vertices(), strict=True):
                self.assertLess((a.center() - b.center()).length, 1.e-7)

    def test_native_axes_preview_and_single_replacement_from_tilted_nonzero_poses(self):
        for graph, step, initial, target, angular in _examples():
            with self.subTest(kind=step.kind):
                before = graph.to_data()
                with patch.object(FeatureGraph, '_build', side_effect=AssertionError('preview rebuilt the graph')):
                    plan = build_plan(graph, 2)
                    self.assertIs(plan.graph, graph)
                    self.assertEqual((plan.groups, plan.target), (((1, 2),), 0))
                    self.assertEqual((plan.initial, plan.angular), (initial, angular))
                    self.assertEqual(plan.periodic, (False,) * len(initial))
                    self.assertEqual(plan.bounds, tuple((-360., 360.) if angle else
                                                        (-MAX_JOINT_GAP_MM, MAX_JOINT_GAP_MM) for angle in angular))
                    self.assertIs(plan.capture(initial), graph)
                    location, = plan.coordinates(target)
                    self.assert_preview(graph, graph, plan.coordinates(initial)[0])
                with patch.object(graph, 'replacing_many', wraps=graph.replacing_many) as replace:
                    candidate = plan.capture(target)
                    replace.assert_called_once()
                    self.assertEqual(set(replace.call_args.args[0]), {step.id})
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(build_plan(candidate, 1).initial, target)
                self.assert_preview(graph, candidate, location)

    def test_planar_one_sided_limits_fixed_axis_and_rest_are_preserved(self):
        base, moving, fixed, _, _ = planar.fixture()
        graph, step = planar.joined(base, moving, fixed)
        limits = {'x': {'minimum': -4., 'rest': 1.}, 'y': {'minimum': -6., 'maximum': -6.},
                  'twist': {'maximum': 225.}}
        graph = drive_planar_joint(graph, step.id, (2., -6.), 179., limits=limits)
        plan = build_plan(graph, 1)
        self.assertEqual(plan.bounds, ((-4., MAX_JOINT_GAP_MM), (-6., -6.), (-360., 225.)))
        for values in ((-4.1, -6., 0.), (2., -5., 10.), (2., -6., 225.1), (2., -6., float('nan')),
                       (float('inf'), -6., 0.), (2., -6.), (True, -6., 1.)):
            for operation in (plan.coordinates, plan.capture):
                with self.subTest(values=values, operation=operation.__name__), self.assertRaises(ValueError):
                    operation(values)
        values = (51., -6., 225.)
        candidate = plan.capture(values)
        self.assert_preview(graph, candidate, plan.coordinates(values)[0])
        self.assertEqual(candidate.feature_step(step.id).parameters[EXTENDED_MOTION_LIMITS], limits)
        self.assertEqual(build_plan(candidate, 2).initial, values)

    def test_cylindrical_separate_intervals_and_fully_fixed_motion(self):
        base, moving, fixed, _ = cylindrical.fixture()
        graph, step = cylindrical.jointed(base, moving, fixed)
        limits = {'travel': {'minimum': 3., 'maximum': 3.}, 'twist': {'minimum': 190., 'rest': 220.}}
        graph = drive_cylindrical_joint(graph, step.id, 3., 200., limits=limits)
        plan = build_plan(graph, 2)
        self.assertEqual(plan.bounds, ((3., 3.), (190., 360.)))
        for operation in (plan.coordinates, plan.capture):
            for values in ((4., 200.), (3., -160.), (3., 360.1)):
                with self.assertRaises(ValueError):
                    operation(values)
        changed = plan.capture((3., 360.))
        self.assertEqual(changed.feature_step(step.id).parameters[CYLINDRICAL_LIMITS], limits)
        limits['twist'] = {'minimum': 200., 'maximum': 200.}
        locked = drive_cylindrical_joint(graph, step.id, 3., 200., limits=limits)
        with self.assertRaisesRegex(ValueError, 'fixed'):
            build_plan(locked, 1)

    def test_preserves_later_independent_rigid_joint_and_ignores_other_picks(self):
        base, moving, fixed, sibling = revolute.fixture(tilt=_TILT)
        hinge, _ = revolute.with_hinge(base, moving, fixed)
        self.assertIsNone(build_plan(hinge, 1))
        graph, step = ball.joined(base, moving, fixed, (10., 20., 30.))
        self.assertIsNone(build_plan(graph.with_suppression([step.id], True), 1))
        graph, rigid = revolute.with_rigid(graph, sibling)
        for index in (-1, 0, 3, 4, 5):
            self.assertIsNone(build_plan(graph, index))
        plan = build_plan(graph, 2)
        values = (-15., 29., 80.)
        changed = plan.capture(values)
        self.assertEqual(changed.feature_step(rigid.id), rigid)
        self.assert_preview(graph, changed, plan.coordinates(values)[0])

    def test_pin_and_applicable_contacts_prevent_unsafe_drags(self):
        base, moving, fixed, _ = pin.fixture()
        graph, step = pin.joined(base, moving, fixed)
        pinned = set_component_pin(base, step.parameters['occurrence'], True)
        blocked = pinned.inserting(len(pinned.features), [step])
        self.assertIn(step.id, blocked.blocked)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            build_plan(blocked, 2)
        components = [item.id for item in graph.steps_of_kind('component_create')]
        for mode, pair in (('all', []), ('sets', components)):
            guarded, _ = with_policy(graph, mode, pair)
            with self.assertRaisesRegex(ValueError, 'contacts'):
                build_plan(guarded, 1)
            released, _ = with_policy(guarded, 'off', pair)
            self.assertIsNotNone(build_plan(released, 1))

    def test_changing_contact_policy_during_drag_invalidates_the_preview_and_capture(self):
        base, moving, fixed, _ = pin.fixture()
        graph, _ = pin.joined(base, moving, fixed)
        graph, policy = with_policy(graph, 'off', [])
        plan = build_plan(graph, 2)
        graph.edit(policy.id, parameters={'mode': 'all', 'sets': []})
        for operation in (plan.coordinates, plan.capture):
            with self.assertRaisesRegex(ValueError, 'changed'):
                operation((3., 25.))

    def test_rejects_stale_body_names_and_changed_document(self):
        base, moving, fixed, _ = revolute.fixture()
        graph, step = ball.joined(base, moving, fixed)
        plan = build_plan(graph, 1)
        names = list(graph.body_names[step.id])
        names[1], names[2] = names[2], names[1]
        with patch.dict(graph.body_names, {step.id: tuple(names)}):
            with self.assertRaises(ValueError):
                build_plan(graph, 2)
            for operation in (plan.coordinates, plan.capture):
                with self.assertRaises(ValueError):
                    operation(plan.initial)
        graph.edit(step.id, name='Changed after press')
        with self.assertRaisesRegex(ValueError, 'changed'):
            plan.capture((20., 10., 0.))

    def test_capture_rejects_a_misplaced_payload_or_unrelated_body(self):
        base, moving, fixed, _ = pin.fixture()
        graph, step = pin.joined(base, moving, fixed)
        plan = build_plan(graph, 1)
        values = (5., 40.)
        for index in (2, 4):
            wrong = plan.capture(values)
            wrong.results[step.id] = place_bodies(wrong.latest_solid, [index], cad.Pos(1., 0., 0.))
            with patch.object(graph, 'replacing_many', return_value=wrong):
                with self.assertRaisesRegex(ValueError, 'preview'):
                    plan.capture(values)
