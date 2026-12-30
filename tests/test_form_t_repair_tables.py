"""Reconcile rounded and incomplete T-mesh edits on real feature graphs."""
from copy import deepcopy
from unittest import TestCase

import numpy as np

from UI.model.form_plane import form_chart
from UI.model.form_plane_t_mesh import (
    FORM_PLANE_T_MESH as MESH, T_MESH_HOLES, edit_t_mesh_segments, move_t_mesh_anchors,
)
from UI.model.form_t_repair import diagnose_t_mesh, line_draft, move_draft, repair_segment_table, repair_t_mesh
from UI.model.form_t_repair_output import finish_t_mesh
from test_form_plane_t_mesh import SEGMENTS, base
from test_form_t_repair import graph_for, small_mesh
from test_form_t_topology import crossing, line, scipy_lift, source


def draft_with(args, lines):
    offsets = args.get(MESH, {}).get('offsets_xyz', [])
    return {**args, MESH: {'segments': deepcopy(lines), 'offsets_xyz': deepcopy(offsets)}}


class TMeshTableRepairTest(TestCase):
    def test_rounding_at_crossed_extensions_transfers_the_old_displacement_exactly(self):
        plane = source()
        lines = crossing(plane)
        mesh = edit_t_mesh_segments(plane, lines[1:])
        moved = move_t_mesh_anchors(mesh, [(4, 5)], (.01, -.02, .37))
        graph, step = graph_for(moved)
        graph = finish_t_mesh(graph, step.id)
        draft = line_draft(moved, 'u', .81, 0., .230000001)
        original = deepcopy((graph.to_data(), draft))
        review = diagnose_t_mesh(graph, step.id, draft)
        self.assertEqual(review.code, 'topology')
        self.assertIn('0.230000001', review.message)
        self.assertIn('knot is 0.23', review.message)
        fixed = repair_t_mesh(graph, step.id, draft)
        self.assertEqual(fixed.proposal[MESH]['segments'], lines)
        self.assertEqual(len(fixed.proposal[MESH]['offsets_xyz']), 2)
        before, after = form_chart(moved), form_chart(fixed.proposal)
        np.testing.assert_allclose(scipy_lift(before, after), scipy_lift(after, before), atol=2.e-9, rtol=0.)
        self.assertGreater(after.t_mesh.rank_margin, 1.e-8)
        self.assertLessEqual(after.t_mesh.partition_error, 1.e-12)
        self.assertGreater(min(a.weight for a in after.t_mesh.anchors), 1.e-8)
        self.assertEqual(fixed.graph.features[-1], graph.features[-1])
        self.assertTrue(diagnose_t_mesh(fixed.graph, step.id).passed)
        self.assertEqual((graph.to_data(), draft), original)

    def test_joint_repair_of_multiple_rows_is_order_independent_and_idempotent(self):
        args = base(edited=True)
        rows = [line('v', .75, 4/6 - 1.e-9, 5/6 + 1.e-9),
                line('u', .25, 1/6 - 1.e-9, .26), line('u', .25, .21, 2/6 + 1.e-9)]
        original = deepcopy(rows)
        for requested in (rows, rows[::-1], SEGMENTS):
            self.assertEqual(repair_segment_table(args, requested), SEGMENTS)
        graph, step = graph_for(args)
        report = diagnose_t_mesh(graph, step.id, draft_with(args, rows))
        self.assertEqual([(item.axis, item.side, item.knot) for item in report.endpoint_corrections],
                         [('u', 'from', 1/6), ('u', 'to', 2/6), ('v', 'from', 4/6), ('v', 'to', 5/6)])
        fixed = repair_t_mesh(graph, step.id, draft_with(args, rows))
        self.assertEqual(fixed.proposal, edit_t_mesh_segments(args, SEGMENTS))
        self.assertEqual(rows, original)
        self.assertNotIn(MESH, graph.feature_step(step.id).parameters)

    def test_snap_only_to_a_real_crossing_and_preserve_distinct_intervals(self):
        args = small_mesh()
        for delta, expected in ((-1.e-9, .25), (1.e-9, .25), (-1.e-6, 0.)):
            rows = args[MESH]['segments'] + [line('v', .3, .25 + delta, .5 + 1.e-9)]
            self.assertEqual(repair_segment_table(args, rows)[1], line('v', .3, expected, .5))
        for delta, expected in ((1.e-8, .5), (1.01e-8, 1.)):
            rows = args[MESH]['segments'] + [line('v', .3, .25, .5 + delta)]
            self.assertEqual(repair_segment_table(args, rows)[1], line('v', .3, .25, expected))
        # A partial line at V=.25 does not reach U=.75. Its extension is not a cut.
        rows = [line('u', .25, 0., 1/6), line('v', .75, .25 - 1.e-9, .5)]
        self.assertEqual(repair_segment_table(base(), rows)[1], line('v', .75, 1/6, .5))
        rows = [line('u', .22, 0., 1/6 - 1.e-9), line('u', .22, 1/6 + 1.e-9, 2/6),
                line('u', .22, 4/6, 5/6)]
        expected = [line('u', .22, 0., 2/6), rows[-1]]
        self.assertEqual(repair_segment_table(base(), rows), expected)
        prior = edit_t_mesh_segments(base(), [line('u', .22, 0., 1/6)])
        graph, step = graph_for(prior)
        fixed = repair_t_mesh(graph, step.id, draft_with(prior, rows))
        self.assertEqual(fixed.proposal[MESH]['segments'], expected)

    def test_complete_shorter_corner_but_do_not_guess_a_tie_or_drop_a_segment(self):
        args = {'origin': [0., 0., 0.], 'span': [12., 14.], 'spans': [1, 1], 'heights': [0.] * 16}
        rows = [line('u', .3, 0., .6), line('v', .6, .3, 1.)]
        expected = [rows[0], line('v', .6, 0., 1.)]
        graph, step = graph_for(args)
        self.assertEqual(repair_segment_table(args, rows[::-1]), expected)
        fixed = repair_t_mesh(graph, step.id, draft_with(args, rows))
        self.assertEqual(fixed.proposal[MESH]['segments'], expected)
        self.assertEqual(len(form_chart(fixed.proposal).t_mesh.junctions), 1)
        for bad, reason in (
                ([line('u', .4, 0., .6), line('v', .6, .4, 1.)], 'Ambiguous corner'),
                ([line('u', .3, 0., 1.e-9)], 'collapse'),
                ([line('u', .3, 0., .6), line('u', .3 + 1.e-9, .6, 1.)], 'Separate T-mesh knots')):
            with self.subTest(rows=bad):
                draft = draft_with(args, bad)
                self.assertIn(reason, diagnose_t_mesh(graph, step.id, draft).message)
                with self.assertRaisesRegex(ValueError, reason):
                    repair_segment_table(args, bad)
                with self.assertRaisesRegex(ValueError, reason):
                    repair_t_mesh(graph, step.id, draft)

    def test_reject_uncertified_crossing_and_loss_of_even_a_tiny_authored_detail(self):
        args = base(edited=True)
        graph, step = graph_for(args)
        rows = [line('u', .25, .5, 4/6), line('v', .75, 2/6, .5)]
        draft = draft_with(args, rows)
        draft[MESH]['offsets_xyz'] = [{'anchor': [4, 5], 'delta': [0., 0., .01]}]
        review = diagnose_t_mesh(graph, step.id, draft)
        self.assertEqual(review.code, 'topology')
        self.assertIn('partition of unity', review.message)
        with self.assertRaisesRegex(ValueError, 'partition of unity'):
            repair_segment_table(args, rows)
        with self.assertRaisesRegex(ValueError, 'partition of unity'):
            repair_t_mesh(graph, step.id, draft_with(args, rows))

        moved = move_t_mesh_anchors(edit_t_mesh_segments(args, SEGMENTS), [(4, 5)], (0., 0., 1.e-10))
        graph, step = graph_for(moved)
        before = deepcopy(graph.to_data())
        rows = [line('u', .93, 1/6, 2/6 + 1.e-9), SEGMENTS[1]]
        with self.assertRaisesRegex(ValueError, 'exactly representable'):
            repair_segment_table(moved, rows)
        with self.assertRaisesRegex(ValueError, 'exactly representable'):
            repair_t_mesh(graph, step.id, draft_with(moved, rows))
        self.assertEqual(graph.to_data(), before)

    def test_unsorted_offsets_keep_full_vectors_and_ambiguous_offsets_fail(self):
        args = edit_t_mesh_segments(source(), crossing(source()))
        graph, step = graph_for(args)
        keys = [(4, 5), (5, 6)]
        moved = move_t_mesh_anchors(args, keys, (.01, -.02, .37))
        draft = deepcopy(moved)
        edits = draft[MESH]['offsets_xyz']
        edits.reverse()
        self.assertEqual(diagnose_t_mesh(graph, step.id, draft).code, 'offset')
        fixed = repair_t_mesh(graph, step.id, draft)
        self.assertEqual(fixed.fraction, 1.)
        self.assertEqual(fixed.proposal, moved)
        self.assertEqual(edits, moved[MESH]['offsets_xyz'][::-1])
        for bad in (42, [edits[0], dict(edits[0], delta=[0., 0., 1.])],
                    [dict(edits[0], delta=[0., float('nan'), 1.])],
                    [dict(edits[0], anchor=[6, 6])]):
            with self.subTest(offsets=bad):
                draft[MESH]['offsets_xyz'] = bad
                report = diagnose_t_mesh(graph, step.id, draft)
                self.assertEqual(report.code, 'offset')
                with self.assertRaises(ValueError):
                    repair_t_mesh(graph, step.id, draft)
        self.assertEqual(report.anchors, ((6, 6),))
        self.assertEqual(graph.feature_step(step.id).parameters, args)

    def test_trimmed_mesh_replays_old_surface_wall_and_stock_and_keeps_fold_witnesses(self):
        holes = [[[.61, .62], [.61, .8], [.75, .8], [.75, .62]]]
        args = {**small_mesh(), T_MESH_HOLES: holes}
        graph, step = graph_for(args, stock=True)
        surface = finish_t_mesh(graph, step.id)
        key, = form_chart(args).t_mesh.junctions
        move = move_draft(args, [key], (30., 0., .2))
        self.assertIn(key, diagnose_t_mesh(surface, step.id, move).anchors)
        reduced = repair_t_mesh(surface, step.id, move)
        self.assertEqual(reduced.proposal[T_MESH_HOLES], holes)
        self.assertEqual(len(reduced.graph.results[step.id].face.inner_wires()), 1)
        graph = finish_t_mesh(surface, step.id, thickness=.25)
        before = deepcopy(graph.to_data())
        draft = line_draft(args, 'v', .3, .25 - 1.e-9, .5 + 1.e-9)
        fixed = repair_t_mesh(graph, step.id, draft)
        self.assertEqual(fixed.proposal[T_MESH_HOLES], holes)
        self.assertEqual(fixed.graph.features[-2:], graph.features[-2:])
        self.assertEqual(fixed.graph.body_names, graph.body_names)
        self.assertEqual(len(fixed.graph.results[surface.features[-1].id].face.inner_wires()), 1)
        old, wall = fixed.graph.latest_solid.solids()
        self.assertTrue(old.is_same(graph.latest_solid.solids()[0]))
        self.assertTrue(wall.is_valid)
        self.assertAlmostEqual(wall.volume, 12. * 14. * (1. - .14 * .18) * .25)
        del draft[T_MESH_HOLES]
        with self.assertRaisesRegex(ValueError, 'cutouts'):
            repair_t_mesh(graph, step.id, draft)
        self.assertEqual(graph.to_data(), before)
