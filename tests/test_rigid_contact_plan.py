"""Contact plans for one straight drag of several assembled occurrences."""

from dataclasses import FrozenInstanceError
from math import sqrt
from unittest import TestCase
from unittest.mock import Mock, patch

import build123d as cad

from test_component_contact import assembly, with_policy
from UI.model.component_contact import (
    AXIAL_CYLINDER_SOLVER, BOX_GROUP_SOLVER, CLEARANCE_MM, CONTACT_SETTINGS_KIND,
    ORIENTED_SOLVER, PRIMITIVE_GROUP_SOLVER, group_contact_plan,
)
from UI.model.component_graph import prepare_child_component
from UI.model.component_ground import set_parent_ground
from UI.model.feature_graph import Feature


def plan_for(graph, indices, part=None):
    return group_contact_plan(graph.features, graph.results, graph.latest_solid if part is None else part,
                              graph.body_names[graph.latest_solid_id], indices)


def pose(*solids):
    # Keep real solids and explicit browser order, independent of the
    # pre-assembly poses in graph.results.
    part = Mock(spec=['solids'])
    part.solids.return_value = solids
    return part


def box(x, y=0., z=0.):
    return cad.Solid.make_box(2., 2., 2.).moved(cad.Pos(x - 1., y - 1., z - 1.))


class RigidContactPlanTest(TestCase):
    def test_swept_group_stops_at_thin_wall_and_reuses_the_current_pose(self):
        graph, _ = assembly()
        graph, policy = with_policy(graph, 'all', (), solver=BOX_GROUP_SOLVER)
        # The two moving boxes already overlap each other. Only the leading
        # box reaches the thin wall first, long before the requested pose.
        wall = cad.Solid.make_box(1. / 1024., 50., 2.).moved(cad.Pos(10., 0., -1.))
        part = pose(box(0.), box(1.5), wall)
        plan = plan_for(graph, (1, 0), part)
        self.assertEqual(plan.witness, policy.id)
        with self.assertRaises(FrozenInstanceError):
            plan.witness = 'changed'
        part.solids.assert_called_once_with()
        part.solids.side_effect = AssertionError('read BRep during a drag')
        with patch('UI.model.component_contact.component_projection', side_effect=AssertionError), \
                patch('UI.model.component_contact.oriented_box', side_effect=AssertionError), \
                patch('UI.model.group_translation_contact._box_frame', side_effect=AssertionError):
            for dx in (8., 50., 500000.):
                result = plan.resolve((dx, 2. * dx, 0.))
                stop = 7.5 - CLEARANCE_MM / sqrt(5.)
                self.assertEqual(result.blocker, 'Far')
                self.assertAlmostEqual(result.displacement[0], stop, places=10)
                self.assertAlmostEqual(result.displacement[1], 2. * stop, places=10)
            for offset in ((0., 0., 0.), (7.5, 15., 0.), (-35., 0., 0.)):
                self.assertEqual(plan.resolve(offset).displacement, offset)
            for bad in ((1.,), (True, 0., 0.), (0., 0., float('nan')), (0., -1.1e6, 0.)):
                with self.assertRaises(ValueError):
                    plan.resolve(bad)

    def test_sets_apply_to_each_member_individually_and_exclude_internal_pairs(self):
        base, (a, b, c) = assembly()
        internal, _ = with_policy(base, 'sets', (a.id, b.id))
        with patch('UI.model.component_contact.exact_box_bounds', side_effect=AssertionError):
            self.assertIsNone(plan_for(internal, (0, 1)))
            self.assertIsNone(plan_for(internal, (2,)))
        # B is 20 mm closer to C but is not in a set with C.
        rows = [(a, b), (a, c), (c, a)]
        policy = Feature.create('Contact sets', CONTACT_SETTINGS_KIND, {
            'mode': 'sets', 'sets': [{'name': str(i), 'components': [x.id, y.id]}
                                     for i, (x, y) in enumerate(rows)],
        })
        graph = internal.inserting(len(internal.features), [policy])
        selected = plan_for(graph, (0, 1))
        self.assertEqual(len(selected.pairs), 1)
        self.assertAlmostEqual(selected.resolve((100., 0., 0.)).displacement[0], 30. - CLEARANCE_MM)
        all_contacts, _ = with_policy(graph, 'all', (a.id, c.id))
        plan = plan_for(all_contacts, (0, 1))
        self.assertAlmostEqual(plan.resolve((100., 0., 0.)).displacement[0], 10. - CLEARANCE_MM)
        self.assertIsNone(plan_for(all_contacts, (0, 1, 2)))
        disabled, _ = with_policy(all_contacts, 'off', (a.id, c.id))
        self.assertIsNone(plan_for(disabled, (0, 1)))

    def test_only_explicitly_carried_nested_bodies_inherit_root_contact_sets(self):
        graph, (parent, _, stop) = assembly()
        graph, child = prepare_child_component(graph, graph.results[parent.id].occurrence.identity, 'Holder')
        graph, leaf = prepare_child_component(graph, graph.results[child].occurrence.identity, 'Tip')
        source = graph.latest_solid_id
        transfer = Feature.create('Tip body', 'component_assign', {
            'destination': leaf, 'body_ids': [graph.body_names[source][1]],
        }, source)
        graph = graph.inserting(len(graph.features), [transfer])
        for solver in (None, BOX_GROUP_SOLVER):
            selected, _ = with_policy(graph, 'sets', (parent.id, stop.id), solver=solver)
            for indices, distance in (((0,), 30.), ((0, 1), 10.)):
                motion = plan_for(selected, indices).resolve((80., 0., 0.))
                self.assertEqual(motion.blocker, 'Far')
                self.assertAlmostEqual(motion.displacement[0], distance - CLEARANCE_MM)
        for component in (child, leaf):
            graph = set_parent_ground(graph, graph.results[component].occurrence.identity, True)
        legacy, _ = with_policy(graph, 'sets', (parent.id, stop.id))
        with self.assertRaisesRegex(ValueError, 'contact-set'):
            plan_for(legacy, (0, 1))
        grouped, _ = with_policy(graph, 'all', (), solver=BOX_GROUP_SOLVER)
        self.assertAlmostEqual(plan_for(grouped, (0, 1)).resolve((80., 0., 0.)).displacement[0],
                               10. - CLEARANCE_MM)

    def test_touch_is_directional_and_external_overlap_blocks_plan_construction(self):
        base, (a, _, c) = assembly()
        graph, _ = with_policy(base, 'all', (), solver=ORIENTED_SOLVER)
        plan = plan_for(graph, (0, 1), pose(box(-5.), box(0.), box(2.)))
        self.assertEqual(plan.resolve((1., 0., 0.)).displacement, (0., 0., 0.))
        for offset in ((-5., 0., 0.), (0., 6., 0.)):
            self.assertEqual(plan.resolve(offset).displacement, offset)
        overlapping = pose(box(-5.), box(0.), box(1.))
        with self.assertRaisesRegex(ValueError, 'already overlap'):
            plan_for(graph, (0, 1), overlapping)
        selected, _ = with_policy(base, 'sets', (a.id, c.id), solver=ORIENTED_SOLVER)
        self.assertAlmostEqual(plan_for(selected, (0, 1), overlapping).resolve((9., 0., 0.)).displacement[0],
                               4. - CLEARANCE_MM)

    def test_rotated_boxes_preserve_gaps_and_stop_on_actual_faces(self):
        base, _ = assembly()
        graph, _ = with_policy(base, 'all', (), solver=BOX_GROUP_SOLVER)
        # At y=2, the box corner reaches the 45-degree face after the
        # enclosing world-axis box would have stopped the drag.
        rotated = box(0.).moved(cad.Pos(10., 0., 0.) * cad.Rot(0., 0., 45.))
        plan = plan_for(graph, (0, 1), pose(box(0., 2.), box(0., -4.), rotated))
        self.assertAlmostEqual(plan.resolve((100., 0., 0.)).displacement[0], 10. - sqrt(2.) - CLEARANCE_MM)
        gap = plan_for(graph, (0, 1), pose(box(0., 3.), box(0., -3.), rotated))
        self.assertIsNone(gap.resolve((100., 0., 0.)).blocker)

    def test_round_pairs_use_curved_boundaries_and_validate_axes_before_drag(self):
        base, _ = assembly()
        for solver, solid in ((PRIMITIVE_GROUP_SOLVER, cad.Solid.make_sphere(2.)),
                              (AXIAL_CYLINDER_SOLVER, cad.Solid.make_cylinder(2., 4.))):
            graph, _ = with_policy(base, 'all', (), solver=solver)
            with self.subTest(solver=solver):
                other = solid.moved(cad.Pos(10., 3., 0.))
                plan = plan_for(graph, (0, 1), pose(box(-8.), solid, other))
                result = plan.resolve((100., 0., 0.))
                self.assertAlmostEqual(result.displacement[0], 10. - sqrt(7.) - CLEARANCE_MM)
                self.assertEqual(result.blocker, 'Far')
                grazing = solid.moved(cad.Pos(10., 4., 0.))
                tangent = plan_for(graph, (0, 1), pose(box(-8.), solid, grazing))
                self.assertIsNone(tangent.resolve((100., 0., 0.)).blocker)
                with self.assertRaisesRegex(ValueError, 'already overlap'):
                    plan_for(graph, (0, 1), pose(box(-8.), solid, solid.moved(cad.Pos(1., 0., 0.))))
                # The box's far corner enters the inflated slab first, but
                # misses the actual round surface until the later stop.
                corner = pose(box(-8.), solid, box(10., 2.))
                hit = plan_for(graph, (0, 1), corner).resolve((80., 0., 0.))
                self.assertAlmostEqual(hit.displacement[0], 9. - sqrt(3.) - CLEARANCE_MM)
                reverse = plan_for(graph, (2,), corner).resolve((-80., 0., 0.))
                self.assertAlmostEqual(reverse.displacement[0], -hit.displacement[0])
                if solver == AXIAL_CYLINDER_SOLVER:
                    tilted = solid.moved(cad.Pos(50., 0., 0.) * cad.Rot(25., 0., 0.))
                    with self.assertRaisesRegex(ValueError, 'requires parallel'):
                        plan_for(graph, (0, 1), pose(box(-8.), solid, tilted))

    def test_equal_contacts_keep_stable_blocker_and_earliest_true_surface_wins(self):
        graph, (_, a, b) = assembly()
        graph, _ = with_policy(graph, 'all', (), solver=PRIMITIVE_GROUP_SOLVER)
        sphere = cad.Solid.make_sphere(2.)
        fixed = sphere.moved(cad.Pos(10., 0., 0.))
        plan = plan_for(graph, (0,), pose(sphere, fixed, fixed.moved(cad.Location())))
        self.assertEqual(plan.resolve((50., 0., 0.)).blocker, 'Near' if a.id < b.id else 'Far')
        # A's enclosing slab begins earlier, but its offset in Y puts the
        # actual collision behind B's. Check both orders of the tie-break.
        glancing = sphere.moved(cad.Pos(9., 3.9, 0.))
        for pair, name in (((glancing, fixed), 'Far'), ((fixed, glancing), 'Near')):
            result = plan_for(graph, (0,), pose(sphere, *pair)).resolve((50., 0., 0.))
            self.assertEqual(result.blocker, name)
            self.assertAlmostEqual(result.displacement[0], 6. - CLEARANCE_MM)

    def test_unavailable_body_in_relevant_set_and_invalid_indices_fail_closed(self):
        base, (a, _, c) = assembly()
        graph, _ = with_policy(base, 'sets', (a.id, c.id), solver=BOX_GROUP_SOLVER)
        bad = cad.Solid.make_cone(2., 3., 4.).moved(cad.Pos(10., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'contact-set'):
            plan_for(graph, (0, 1), pose(box(0.), box(5.), bad))
        for indices in ((1, 1), (-1,), (True,), (3,)):
            with self.assertRaises(ValueError):
                plan_for(graph, indices)
