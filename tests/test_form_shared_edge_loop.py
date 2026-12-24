"""One real closed cage loop traverses shared faces without duplicating poles."""

from copy import deepcopy
from itertools import pairwise
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.form_box import FACE_AXES, FORM_BOX_AXIS_KNOTS
from UI.model.form_plane import MAX_SPANS, _greville, form_pick_sites
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE, SHARED_CREASE_CAGE, SharedCageFoldError, build_shared_form_box, insert_shared_volume_knot,
    shared_box_arguments, shared_box_chart, shared_box_edge_loop, shared_box_face_strip, shared_box_selection,
    shared_box_volume,
    shared_face_chart, shared_face_indices, transform_shared_box_cage, native_shared_box_face,
)
from UI.model.shared_box_topology import (
    insert_shared_loop_station, plan_shared_loop_insertion, shared_loop_insertion_station, slide_shared_edge_loop,
    shared_single_edge_slide_target,slide_shared_single_edge,crease_shared_loop,shared_crease_anchor,
    uncrease_shared_loop,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def edit(args, side, row, col, mode, delta, *, factor=1., degrees=0.):
    return transform_shared_box_cage(args, side, row, col, mode, translation=delta,
                                     rotation_axis='z', degrees=degrees, factor=factor)


class SharedCageLoopGeometryTest(unittest.TestCase):
    def assert_cyclic(self, chart, keys, station_axis, station):
        self.assertEqual(len(set(keys)), len(keys))
        self.assertTrue(all(key[station_axis] == station for key in keys))
        axes = [i for i in range(3) if i != station_axis]
        shape = chart.points.shape[:3]
        self.assertEqual(len(keys), 2 * sum(shape[i] - 1 for i in axes))
        for first, second in pairwise((*keys, keys[0])):
            self.assertEqual(sum(abs(a - b) for a, b in zip(first, second, strict=True)), 1)
        for key in keys:
            self.assertTrue(any(key[axis] in (0, shape[axis] - 1) for axis in axes))
        all_projected = {(key[axes[0]], key[axes[1]]) for key in keys}
        self.assertNotIn((1, 1), all_projected)

    def test_six_faces_both_directions_follow_authored_edge_and_one_turn(self):
        chart = shared_box_chart(shared_box_arguments(size=(31., 27., 19.), spans=(1, 2, 4)))
        for face in range(6):
            for mode in ('u_loop', 'v_loop'):
                for (row, col) in ((0, 0), (1, 2), (2, 1)):
                    with self.subTest(face=face, mode=mode, start=(row, col)):
                        keys = shared_box_edge_loop(chart, face, row, col, mode)
                        indices = shared_face_indices(chart, face)
                        successor = indices[row][col + 1] if mode == 'u_loop' else indices[row + 1][col]
                        self.assertEqual(keys[:2], (indices[row][col], successor))
                        axes = FACE_AXES[face]
                        station_axis = 2 - axes[1 if mode == 'u_loop' else 0]
                        self.assert_cyclic(chart, keys, station_axis, keys[0][station_axis])

    def test_nonuniform_refinement_loop_has_closed_poles_without_touching_interior(self):
        initial = shared_box_arguments(origin=(7., -18., 3.))
        config = insert_shared_volume_knot(insert_shared_volume_knot(initial, 0, .39), 2, .63)
        config = edit(config, 4, 1, 1, 'vertex', (.01, .04, 0.))
        before = shared_box_chart(config)
        loop = shared_box_edge_loop(before, 5, 2, 1, 'u_loop')
        saved = deepcopy(config)
        displacement = np.array([.08, .03, -.07])
        edited = edit(config, 5, 2, 1, 'u_loop', displacement.tolist())
        result = shared_box_chart(edited)
        diff = (result.points - before.points) * np.asarray(before.size)
        changed = {tuple(key) for key in np.argwhere(np.linalg.norm(diff, axis=-1) > 1.e-9)}
        self.assertSetEqual(changed, set(loop))
        for key in loop:
            np.testing.assert_allclose(diff[key], displacement, atol=1.e-11, rtol=0.)
        np.testing.assert_allclose(result.offsets[1, 2, 1], before.offsets[1, 2, 1], atol=1.e-12)
        self.assertEqual(config, saved)
        self.assertTrue(build_shared_form_box(edited).is_valid)
        self.assertEqual(edited['spans'], saved['spans'])

    def test_legacy_face_only_row_remains_local_and_fold_rejects_whole_closed_move(self):
        args = shared_box_arguments()
        chart = shared_box_chart(args)
        row = shared_box_selection(chart, 5, 2, 1, 'u_row')
        ring = shared_box_selection(chart, 5, 2, 1, 'u_loop')
        self.assertLess(len(row), len(ring))
        self.assertTrue(set(row) < set(ring))
        self.assertEqual(len({entry[0] for entry in row}), 1)
        self.assertGreater(len({entry[0] for entry in ring}), 1)
        original = deepcopy(args)
        with self.assertRaises(SharedCageFoldError):
            edit(args, 5, 2, 1, 'u_loop', (0., 0., 12.))
        self.assertEqual(args, original)

    def test_loop_uses_single_center_for_rotation_across_multiple_faces(self):
        args = shared_box_arguments()
        original = shared_box_chart(args)
        keys = shared_box_edge_loop(original, 5, 1, 1, 'v_loop')
        size = np.asarray(original.size)
        world = np.array([original.points[key] * size for key in keys])
        moved = shared_box_chart(edit(args, 5, 1, 1, 'v_loop', (0., 0., 0.), factor=.99, degrees=1.5))
        current = np.array([moved.points[key] * size for key in keys])
        np.testing.assert_allclose(current.mean(axis=0), world.mean(axis=0), atol=1.e-11)
        np.testing.assert_allclose(np.linalg.norm(np.diff(current, axis=0), axis=1),
                                   .99 * np.linalg.norm(np.diff(world, axis=0), axis=1), atol=1.e-12)
        self.assertTrue(build_shared_form_box(edit(args, 5, 1, 1, 'v_loop', (0., 0., 0.),
                                                   factor=.99, degrees=1.5)).is_valid)

    def test_terminal_row_and_column_cannot_be_a_seam_anchor_for_disabled_edges(self):
        chart = shared_box_chart(shared_box_arguments())
        edges = shared_face_indices(chart, 5)
        for mode, row, col in (('u_loop', 1, len(edges[0])-1), ('v_loop', len(edges)-1, 1),
                               ('vertex', 1, 1)):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                shared_box_edge_loop(chart, 5, row, col, mode)


class SharedCageFaceStripTest(unittest.TestCase):
    def test_same_change_from_opposing_chart_directions_maps_to_identical_faces(self):
        chart = shared_box_chart(shared_box_arguments(spans=(1, 3, 5)))
        for side in range(6):
            for mode in ('faces_u_loop', 'faces_v_loop'):
                with self.subTest(side=side, mode=mode):
                    lower, upper = shared_box_face_strip(chart, side, 1, 1, mode)
                    self.assertEqual(len(lower), len(upper))
                    self.assertSetEqual(set(lower) & set(upper), set())
                    self.assertEqual(len(set(lower + upper)), 2 * len(lower))
                    four = shared_face_indices(chart, side)
                    cell = {four[j][i] for j in (1, 2) for i in (1, 2)}
                    self.assertTrue(cell <= set(lower + upper))
                    quads = [{lower[i], lower[(i + 1) % len(lower)], upper[(i + 1) % len(lower)], upper[i]}
                             for i in range(len(lower))]
                    self.assertIn(cell, quads)
                    for one, two in pairwise(quads + quads[:1]):
                        self.assertEqual(len(one & two), 2)
                    self.assertGreater(len({key[2-side//2] for key in lower + upper}), 2)

    def test_all_band_poles_move_but_interior_volume_and_next_row_controls_do_not(self):
        args = shared_box_arguments(spans=(2, 3, 2))
        source = shared_box_chart(args)
        first, second = shared_box_face_strip(source, 5, 2, 1, 'faces_u_loop')
        selected = set(first + second)
        result = edit(args, 5, 2, 1, 'faces_u_loop', (.16, 0., -.08))
        output = shared_box_chart(result)
        difference = (output.points - source.points) * np.asarray(source.size)
        changed = {tuple(key) for key in np.argwhere(np.linalg.norm(difference, axis=-1) > 1.e-9)}
        self.assertSetEqual(changed, selected)
        for key in selected:
            np.testing.assert_allclose(difference[key], (.16, 0., -.08), atol=1.e-11, rtol=0.)
        np.testing.assert_array_equal(output.points[1, 2, 1], source.points[1, 2, 1])
        np.testing.assert_array_equal(output.points[-1, 4], source.points[-1, 4])
        self.assertTrue(build_shared_form_box(result).is_valid)

    def test_zero_displacement_is_exact_even_for_already_distorted_ring(self):
        args = shared_box_arguments()
        initial = edit(args, 5, 2, 1, 'faces_u_loop', (.006, .037, -.043))
        for mode in ('vertex', 'u_loop', 'faces_u_loop'):
            with self.subTest(mode=mode):
                result = edit(initial, 5, 2, 1, mode, (0., 0., 0.))
                self.assertEqual(result, initial)
                self.assertIsNot(result[SHARED_VOLUME_CAGE], initial[SHARED_VOLUME_CAGE])

    def test_only_complete_control_cell_is_a_strip_witness(self):
        chart = shared_box_chart(shared_box_arguments())
        for mode, j, i in (('faces_v', 1, 1), ('faces_u_loop', 4, 1), ('faces_v_loop', 1, 4)):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                shared_box_face_strip(chart, 5, j, i, mode)



class SharedLoopInsertionTest(unittest.TestCase):
    def test_selects_global_axis_and_reselects_loop_across_all_oriented_faces(self):
        args = shared_box_arguments(size=(29., 31., 23.), spans=(1, 2, 3))
        args = insert_shared_volume_knot(args, 0, .39)
        source = edit(args, 5, 1, 1, 'vertex', (.07, .12, .23))
        previous = deepcopy(source)
        before = shared_box_chart(source)
        for side in range(6):
            for mode in ('u_loop', 'v_loop'):
                with self.subTest(side=side, mode=mode):
                    forward = shared_loop_insertion_station(before, side, 1, 1, mode, 1)
                    reverse = shared_loop_insertion_station(before, side, 1, 1, mode, -1)
                    target = FACE_AXES[side][1 if mode == 'u_loop' else 0]
                    self.assertEqual(forward[0], target)
                    self.assertEqual(reverse[0], target)
                    self.assertLess(reverse[1], forward[1])
                    refined, anchor = insert_shared_loop_station(source, side, 1, 1, mode, 1, exact=True)
                    after = shared_box_chart(refined)
                    self.assertEqual(after.knots[target], tuple(sorted((*before.knots[target], forward[1]))))
                    self.assertEqual(tuple(a-b for a,b in zip(after.spans,before.spans)), tuple(int(i==target) for i in range(3)))
                    loop = shared_box_edge_loop(after, side, *anchor, mode)
                    self.assertEqual(len(loop), len(shared_box_edge_loop(before, side, 1, 1, mode)))
                    self.assertTrue(all(loop[0][2-target] == pole[2-target] for pole in loop))
        self.assertEqual(source, previous)

    def test_exact_keeps_every_face_and_simple_can_change_warped_geometry(self):
        from OCP.BRepAdaptor import BRepAdaptor_Surface

        args = edit(shared_box_arguments(), 5, 1, 1, 'vertex', (.02, -.025, .18))
        exact, exact_anchor = insert_shared_loop_station(args, 5, 1, 1, 'u_loop', -1, exact=True)
        simple, simple_anchor = insert_shared_loop_station(args, 5, 1, 1, 'u_loop', -1, exact=False)
        self.assertEqual(exact_anchor, simple_anchor)
        self.assertEqual(exact[FORM_BOX_AXIS_KNOTS], simple[FORM_BOX_AXIS_KNOTS])
        self.assertTrue(build_shared_form_box(simple).is_valid)
        self.assertAlmostEqual(shared_box_volume(shared_box_chart(args)),
                               shared_box_volume(shared_box_chart(exact)), places=8)
        changes = []
        for side in range(6):
            maps = tuple(BRepAdaptor_Surface(native_shared_box_face(shared_box_chart(item), side).wrapped)
                         for item in (args, exact, simple))
            for u, v in ((.12, .22), (.31, .46), (.51, .65), (.79, .84)):
                reference, preserved, moved = (face.Value(u,v) for face in maps)
                self.assertLess(reference.Distance(preserved), 1.e-9)
                changes.append(reference.Distance(moved))
        self.assertGreater(max(changes), 1.e-5)

    def test_simple_insertion_that_cannot_certify_the_new_cage_does_not_change_the_source(self):
        args = edit(shared_box_arguments(), 5, 1, 1, 'vertex', (.12, -.16, .7))
        saved = deepcopy(args)
        with self.assertRaises(SharedCageFoldError):
            insert_shared_loop_station(args, 5, 1, 1, 'u_loop', -1, exact=False)
        self.assertEqual(args, saved)
        exact, _ = insert_shared_loop_station(args, 5, 1, 1, 'u_loop', -1, exact=True)
        self.assertTrue(build_shared_form_box(exact).is_valid)

    def test_outward_limit_and_invalid_choices_do_not_mutate_input(self):
        args = shared_box_arguments(spans=(1, MAX_SPANS, 1))
        saved = deepcopy(args)
        with self.assertRaisesRegex(ValueError, 'another span'):
            insert_shared_loop_station(args, 5, 1, 1, 'u_loop', 1, exact=True)
        with self.assertRaisesRegex(ValueError, 'neighboring'):
            insert_shared_loop_station(args, 5, 0, 1, 'u_loop', -1, exact=True)
        for mode, direction, exact in (('vertex', 1, True), ('u_loop', 0, True), ('u_loop', 1, 'exact')):
            with self.subTest(mode=mode,direction=direction,exact=exact), self.assertRaises(ValueError):
                insert_shared_loop_station(args, 5, 1, 1, mode, direction, exact=exact)
        self.assertEqual(args, saved)




    def test_explicit_both_uses_the_two_original_neighbor_intervals(self):
        flat = shared_box_arguments(spans=(1, 3, 1))
        flat[FORM_BOX_AXIS_KNOTS] = [[], [.28, .68], []]
        args = edit(flat, 5, 2, 1, 'vertex', (.02, -.025, .14))
        saved = deepcopy(args)
        original = shared_box_chart(args)
        controls = _greville(original.knots[1])
        row = 2
        expected = tuple(controls[row] + .25*(controls[row+i]-controls[row]) for i in (-1,1))
        plan = plan_shared_loop_insertion(args,5,row,1,'u_loop',(-1,1),exact=True,fraction=.25)
        self.assertEqual(plan.axis,1)
        np.testing.assert_allclose(plan.stations,expected,atol=1.e-13)
        self.assertEqual(len(plan.preview_rings),2)
        self.assertNotEqual(plan.preview_rings[0],plan.preview_rings[1])
        self.assertEqual(len(plan.preview_rings[0]),len(plan.preview_rings[1]))
        self.assertAlmostEqual(shared_box_volume(original),shared_box_volume(shared_box_chart(plan.parameters)),places=8)
        self.assertEqual(tuple(plan.parameters['spans']), (1, 5, 1))
        self.assertEqual(args,saved)
        after = shared_box_chart(plan.parameters)
        result = shared_box_edge_loop(after,5,*plan.anchor,'u_loop')
        selected = tuple(tuple(after.points[key]*after.size+after.origin) for key in result)
        self.assertNotIn(selected,plan.preview_rings)
        single = plan_shared_loop_insertion(args,5,row,1,'u_loop',(1,),exact=True,fraction=.25)
        self.assertEqual(single.stations,(plan.stations[1],))

    def test_manual_collision_or_invalid_second_side_does_not_change_the_source(self):
        params = shared_box_arguments(spans=(1, 3, 1))
        params[FORM_BOX_AXIS_KNOTS] = [[], [.28, .68], []]
        saved = deepcopy(params)
        chart = shared_box_chart(params)
        controls = _greville(chart.knots[1])
        row = next(i for i in range(1,len(controls)-1) if controls[i] < .28 < controls[i+1])
        collision = (.28-controls[row])/(controls[row+1]-controls[row])
        with self.assertRaisesRegex(ValueError,'too close to an existing knot'):
            plan_shared_loop_insertion(params,5,row,1,'u_loop',(-1,1),exact=True,fraction=float(collision))
        for fraction in (0.,1.,-1.,float('nan'),True):
            with self.subTest(fraction=fraction), self.assertRaisesRegex(ValueError,'between 0% and 100%'):
                plan_shared_loop_insertion(params,5,2,1,'u_loop',(-1,1),exact=True,fraction=fraction)
        with self.assertRaisesRegex(ValueError,'no neighboring'):
            plan_shared_loop_insertion(params,5,0,1,'u_loop',(-1,1),exact=True,fraction=.4)
        limit = shared_box_arguments(spans=(1, MAX_SPANS-1, 1))
        with self.assertRaisesRegex(ValueError,'another span'):
            plan_shared_loop_insertion(limit,5,2,1,'u_loop',(-1,1),exact=True,fraction=.47)
        self.assertEqual(params,saved)


class SharedCageEdgeSlideTest(unittest.TestCase):
    def test_slides_only_perimeter_between_matching_poles_in_all_axes_and_directions(self):
        args = shared_box_arguments(origin=(7., -18., 3.), size=(29., 31., 23.), spans=(1, 2, 3))
        args = insert_shared_volume_knot(insert_shared_volume_knot(args, 0, .39), 2, .54)
        args = edit(args, 5, 1, 1, 'vertex', (.10, .18, .24))
        unchanged = deepcopy(args)
        source = shared_box_chart(args)
        for side in range(6):
            for mode in ('u_loop', 'v_loop'):
                for fraction in (-.11, .035):
                    with self.subTest(side=side, mode=mode, fraction=fraction):
                        axis = 2 - FACE_AXES[side][1 if mode == 'u_loop' else 0]
                        ring = shared_box_edge_loop(source, side, 1, 1, mode)
                        destination = slide_shared_edge_loop(args, side, 1, 1, mode, fraction)
                        after = shared_box_chart(destination)
                        diff = np.linalg.norm(after.points-source.points, axis=-1)
                        self.assertEqual({tuple(key) for key in np.argwhere(diff>1e-10)}, set(ring))
                        shift = np.eye(3,dtype=int)[axis] * (1 if fraction>0 else -1)
                        samples = []
                        for pole in ring:
                            peer = tuple(np.asarray(pole)+shift)
                            movement = abs(fraction)*(source.points[peer]-source.points[pole])
                            np.testing.assert_allclose(after.points[pole],source.points[pole]+movement,atol=1.e-13)
                            samples.append(movement)
                        if side == 5 and mode == 'u_loop' and fraction == .035:
                            self.assertGreater(np.ptp(np.asarray(samples)[:, 2]), 1e-4)
                        self.assertEqual(after.knots, source.knots)
                        self.assertTrue(build_shared_form_box(destination).is_valid)
        with self.assertRaises(SharedCageFoldError):
            slide_shared_edge_loop(args,5,1,1,'u_loop',.13)
        self.assertEqual(args,unchanged)

    def test_neighboring_faces_name_the_same_physical_loop_and_result(self):
        args = edit(shared_box_arguments(), 5, 2, 1, 'vertex', (.04, .07, .16))
        chart = shared_box_chart(args)
        initial = shared_box_edge_loop(chart, 5, 2, 1, 'u_loop')
        expected = slide_shared_edge_loop(args, 5, 2, 1, 'u_loop', .12)
        witnesses = set()
        for side in range(6):
            candidate = shared_face_indices(chart,side)
            for mode in ('u_loop','v_loop'):
                for row,column in np.ndindex(len(candidate)-1,len(candidate[0])-1):
                    ring = shared_box_edge_loop(chart,side,row,column,mode)
                    if set(initial) == set(ring):
                        self.assertEqual(slide_shared_edge_loop(args,side,row,column,mode,.12),expected)
                        witnesses.add(side)
        self.assertEqual(len(witnesses),4)

    def test_zero_refusing_outer_rim_and_bad_percent_preserve_authored_cage(self):
        params = edit(shared_box_arguments(), 5, 1, 1, 'vertex', (.04, .07, .16))
        previous = deepcopy(params)
        still = slide_shared_edge_loop(params,5,1,1,'u_loop',0.)
        self.assertEqual(still,previous)
        self.assertIsNot(still[SHARED_VOLUME_CAGE],params[SHARED_VOLUME_CAGE])
        with self.assertRaisesRegex(ValueError,'interior cage loop'):
            slide_shared_edge_loop(params,5,0,1,'u_loop',.3)
        for invalid in (False,'0.2',float('nan'),float('inf'),.46,-.46):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError,'relative distance'):
                slide_shared_edge_loop(params,5,1,1,'u_loop',invalid)
        self.assertEqual(params,previous)



class SharedSingleEdgeSlideTest(unittest.TestCase):
    def test_oriented_edges_move_exactly_two_poles_including_ones_shared_at_a_seam(self):
        params = shared_box_arguments(origin=(7., -18., 3.), size=(29., 31., 23.), spans=(1, 2, 3))
        params = insert_shared_volume_knot(params,0,.39)
        params = edit(params,5,1,1,'vertex',(.06,.08,.2))
        source = shared_box_chart(params)
        baseline = deepcopy(params)
        for side in range(6):
            for mode in ('u_edge','v_edge'):
                row,col = (1,0) if mode=='u_edge' else (0,1)
                for fraction in (-.03,.04):
                    with self.subTest(side=side,mode=mode,fraction=fraction):
                        axis = FACE_AXES[side][1 if mode=='u_edge' else 0]
                        xyz,station,edge = shared_single_edge_slide_target(source,side,row,col,mode)
                        self.assertEqual(xyz,axis)
                        self.assertEqual(len(edge),2)
                        self.assertEqual(station,edge[0][2-axis])
                        self.assertEqual(edge,shared_box_selection(source,side,row,col,mode))
                        ring = shared_box_edge_loop(source,side,row,col,
                                                    'u_loop' if mode=='u_edge' else 'v_loop')
                        self.assertTrue(set(edge)<set(ring))
                        proposal = slide_shared_single_edge(params,side,row,col,mode,fraction)
                        after = shared_box_chart(proposal)
                        changes = np.linalg.norm(after.points-source.points,axis=-1)
                        self.assertEqual({tuple(key) for key in np.argwhere(changes>1.e-10)},set(edge))
                        delta = np.eye(3,dtype=int)[2-axis] * (1 if fraction>0 else -1)
                        for key in edge:
                            peer=tuple(key+delta)
                            expected=source.points[key]+abs(fraction)*(source.points[peer]-source.points[key])
                            np.testing.assert_allclose(after.points[key],expected,atol=1.e-13)
                        self.assertEqual(after.knots,source.knots)
                        self.assertTrue(build_shared_form_box(proposal).is_valid)
        self.assertEqual(params,baseline)

    def test_bad_mode_outer_edge_and_fold_preserve_the_signature(self):
        params = shared_box_arguments(size=(29., 31., 23.), spans=(1, 2, 3))
        params = insert_shared_volume_knot(insert_shared_volume_knot(params,0,.39),2,.54)
        params = edit(params,5,1,1,'vertex',(.10,.18,.24))
        start=deepcopy(params)
        with self.assertRaisesRegex(ValueError,'Choose one U or V'):
            slide_shared_single_edge(params,5,1,1,'u_loop',.07)
        with self.assertRaisesRegex(ValueError,'interior cage edge'):
            slide_shared_single_edge(params,5,0,1,'u_edge',.08)
        with self.assertRaises(SharedCageFoldError):
            slide_shared_single_edge(params,5,1,1,'u_edge',.44)
        same=slide_shared_single_edge(params,5,1,1,'u_edge',0.)
        self.assertEqual(same,start)
        self.assertIsNot(same[SHARED_VOLUME_CAGE],params[SHARED_VOLUME_CAGE])
        self.assertEqual(params,start)


class NativeSharedCageLoopTest(unittest.TestCase):
    def test_double_click_selects_and_moves_full_loop_then_native_undo(self):
        self._native_selection(strip=False)

    def test_adjacent_face_double_click_selects_closed_band(self):
        self._native_selection(strip=True)

    def test_shift_drag_of_closed_face_strip_previews_cancels_and_commits_one_move(self):
        self._native_selection(strip=True, drag=True)

    def test_shift_drag_of_edge_loop_rebuilds_every_incident_face_in_one_step(self):
        self._native_selection(strip=False, drag=True)

    def test_double_click_enables_exact_insertion_next_to_the_selected_native_loop(self):
        self._native_selection(strip=False, insertion=True)

    def test_double_click_enables_slide_only_for_the_selected_perimeter(self):
        self._native_selection(strip=False, slide=True)

    def test_both_numeric_locations_show_two_native_rings_without_repicking(self):
        self._native_selection(strip=False, both=True)

    def test_cancel_discards_both_insertions_and_the_preview(self):
        self._native_selection(strip=False, both=True, cancel=True)

    def test_single_click_slides_the_selected_edge_without_converting_to_a_loop(self):
        self._native_selection(strip=False,single=True)

    def test_double_click_and_crease_keeps_the_exact_sharp_section_selected(self):
        self._native_selection(strip=False, crease=True)

    def test_uncrease_existing_graph_recovers_smooth_body_and_one_undo_restores_crease(self):
        self._native_selection(strip=False, uncrease=True)

    def _native_selection(self, *, strip, drag=False, insertion=False, slide=False, both=False,
                          cancel=False,single=False,crease=False,uncrease=False):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() != 'xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work) / 'settings.ini'), QtCore.QSettings.IniFormat)
            window = QtWidgets.QMainWindow()
            central = QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, central)
            window.setCentralWidget(central)
            window.resize(1150, 760)
            window.show()
            window.activateWindow()
            self.addCleanup(owner.plotter.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            manager = owner.action_manager
            viewport = owner.plotter
            args = shared_box_arguments()
            base_feature=None
            if uncrease:
                from UI.model.feature_graph import Feature,FeatureGraph
                args=crease_shared_loop(args,5,2,1,'u_loop',-.12)
                base_feature=Feature.create('Existing crease','form_box',args)
                starting=FeatureGraph([base_feature])
                manager.install_parametric_graph(starting,record=False)
            baseline = manager.parametric_graph
            chart = shared_box_chart(args)
            kind = 'face' if strip else 'u_edge'
            if strip:
                first, second = shared_box_face_strip(chart, 5, 2, 1, 'faces_u_loop')
                expected = first + second
            elif single:
                expected = shared_box_selection(chart,5,2,1,'u_edge')
            else:
                expected = shared_box_edge_loop(chart, 5, 2, 1, 'u_loop')
            sites = dict(form_pick_sites(shared_face_chart(chart, 5), kind))
            subject = sites[(2, 1)]
            actor_name = ('shared-form-box-selected-strip' if strip else
                          'shared-form-box-selected-edge' if single else 'shared-form-box-selected-loop')
            errors = []

            def drive():
                pane = owner.panel_inputs.active_dialog
                try:
                    mode = pane.findChild(QtWidgets.QComboBox, 'sharedFormSelection')
                    if uncrease:
                        command=pane.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
                        self.assertTrue(command.isEnabled())
                        self.assertIn('Y',command.toolTip())
                        command.click()
                        self.assertFalse(command.isEnabled())
                        self.assertIs(manager.parametric_graph,baseline)
                        host,_,buttons=owner.operation_panel.hosted_buttons
                        self.assertIs(host,pane)
                        buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                        return
                    mode.setCurrentIndex(mode.findData(kind))
                    loop_insert = pane.findChild(QtWidgets.QPushButton, 'sharedFormInsertByLoop')
                    self.assertFalse(loop_insert.isEnabled())
                    slide_loop = pane.findChild(QtWidgets.QPushButton, 'sharedFormSlideLoop')
                    self.assertFalse(slide_loop.isEnabled())
                    camera = (41., -30., 77.) if drag else (18., 12.5, 90.)
                    viewport.camera_position = [camera, (18., 12.5, 0.), (0., 1., 0.)]
                    viewport.camera.parallel_projection = True
                    viewport.camera.parallel_scale = 21.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    def pixel(site):
                        x, y, _ = project(viewport, site)
                        return QtCore.QPoint(round(x), round(y))

                    if strip:
                        QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=pixel(sites[(0, 0)]))
                        QtTest.QTest.mouseDClick(viewport, QtCore.Qt.LeftButton, pos=pixel(subject))
                        self.assertEqual(mode.currentData(), 'face')  # Non-adjacent cells do not make a strip.
                        self.assertNotIn(actor_name, viewport.actors)
                        QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=pixel(sites[(2, 0)]))
                    if single:
                        QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=pixel(subject))
                    else:
                        QtTest.QTest.mouseDClick(viewport,QtCore.Qt.LeftButton,pos=pixel(subject))
                    self.assertEqual(mode.currentData(), 'faces_u_loop' if strip else 'u_edge' if single else 'u_loop')
                    line = viewport.actors[actor_name]
                    mesh = line.GetMapper().GetInput()
                    self.assertEqual(mesh.GetNumberOfPoints(), len(expected))
                    if strip:
                        self.assertEqual(mesh.GetNumberOfPolys(), len(first))
                        self.assertEqual(mesh.GetNumberOfLines(), 0)
                    else:
                        self.assertEqual(mesh.GetNumberOfLines(), 1)
                    self.assertFalse(line.GetPickable())
                    np.testing.assert_allclose(mesh.GetPoint(0), tuple(chart.points[expected[0]] * chart.size), atol=1.e-6)
                    if crease:
                        command = pane.findChild(QtWidgets.QPushButton,'sharedFormCrease')
                        self.assertTrue(command.isEnabled())
                        self.assertIn('Y',command.toolTip())
                        pane.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(-12.)
                        command.click()
                        self.assertFalse(command.isEnabled())  # A second crease is not silently allowed.
                        self.assertEqual(mode.currentData(),'u_loop')
                        self.assertIs(manager.parametric_graph,baseline)
                        proposal=crease_shared_loop(args,5,2,1,'u_loop',-.12)
                        anchor=shared_crease_anchor(args,proposal,5,2,1,'u_loop')
                        refined=shared_box_chart(proposal)
                        points=shared_box_edge_loop(refined,5,*anchor,'u_loop')
                        actual=viewport.actors[actor_name].GetMapper().GetInput()
                        for ordinal,key in enumerate(points):
                            np.testing.assert_allclose(actual.GetPoint(ordinal),refined.points[key]*refined.size,atol=1.e-6)
                    elif both:
                        direction = pane.findChild(QtWidgets.QComboBox, 'sharedFormLoopDirection')
                        location = pane.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormLoopLocation')
                        numeric = pane.findChild(QtWidgets.QCheckBox, 'sharedFormLoopCustom')
                        numeric.setChecked(True)
                        direction.setCurrentIndex(direction.findData(0))
                        location.setValue(28.)
                        self.assertTrue(loop_insert.isEnabled())
                        self.assertEqual(mode.currentData(),'u_loop')
                        selected = viewport.actors[actor_name].GetMapper().GetInput()
                        np.testing.assert_allclose(selected.GetPoint(0), mesh.GetPoint(0), atol=1e-6)
                        pending = viewport.actors['shared-form-box-loop-insertion']
                        self.assertFalse(pending.GetPickable())
                        rings = pending.GetMapper().GetInput()
                        self.assertEqual(rings.GetNumberOfLines(),2)
                        self.assertIs(manager.parametric_graph,baseline)
                        plan = plan_shared_loop_insertion(args,5,2,1,'u_loop',(-1,1),exact=True,fraction=.28)
                        points = [point for ring in plan.preview_rings for point in ring]
                        self.assertEqual(rings.GetNumberOfPoints(),len(points))
                        for ordinal,point in enumerate(points):
                            np.testing.assert_allclose(rings.GetPoint(ordinal),point,atol=1e-6)
                        loop_insert.click()
                        self.assertEqual(mode.currentData(),'u_loop')
                        self.assertIn(actor_name,viewport.actors)
                    elif insertion:
                        direction = pane.findChild(QtWidgets.QComboBox, 'sharedFormLoopDirection')
                        direction.setCurrentIndex(direction.findData(-1))
                        self.assertTrue(loop_insert.isEnabled())
                        self.assertIn('Y', loop_insert.toolTip())
                        self.assertEqual(pane.findChild(QtWidgets.QComboBox, 'sharedFormAxis').currentData(), 0)
                        loop_insert.click()
                        self.assertEqual(mode.currentData(), 'u_loop')
                        self.assertIn(actor_name, viewport.actors)
                        self.assertIsNot(viewport.actors[actor_name], line)
                    elif single:
                        self.assertTrue(slide_loop.isEnabled())
                        self.assertIn('edge',slide_loop.text().lower())
                        self.assertIn('Y', slide_loop.toolTip())
                        self.assertNotIn('shared-form-box-selected-loop',viewport.actors)
                        pane.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormSlideFraction').setValue(-8.)
                        slide_loop.click()
                        self.assertEqual(mode.currentData(),'u_edge')
                        self.assertNotIn('shared-form-box-selected-loop',viewport.actors)
                        preview = viewport.actors[actor_name].GetMapper().GetInput()
                        adjusted = shared_box_chart(slide_shared_single_edge(args,5,2,1,'u_edge',-.08))
                        for ordinal,pole in enumerate(expected):
                            np.testing.assert_allclose(preview.GetPoint(ordinal),
                                                       adjusted.points[pole]*chart.size,atol=1.e-6)
                    elif slide:
                        self.assertTrue(slide_loop.isEnabled())
                        self.assertIn('Y', slide_loop.toolTip())
                        self.assertEqual(pane.findChild(QtWidgets.QComboBox, 'sharedFormAxis').currentData(), 0)
                        pane.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormSlideFraction').setValue(-12.)
                        slide_loop.click()
                        self.assertEqual(mode.currentData(), 'u_loop')
                        self.assertIn(actor_name, viewport.actors)
                        preview = viewport.actors[actor_name].GetMapper().GetInput()
                        adjusted = shared_box_chart(slide_shared_edge_loop(args,5,2,1,'u_loop',-.12))
                        for ordinal,pole in enumerate(expected):
                            np.testing.assert_allclose(preview.GetPoint(ordinal),
                                                       adjusted.points[pole]*chart.size,atol=1.e-6)
                    elif drag:
                        initial = np.array([mesh.GetPoint(i) for i in range(len(expected))])

                        def dragged_positions():
                            active = viewport.actors[actor_name].GetMapper().GetInput()
                            return np.array([active.GetPoint(i) for i in range(len(expected))])

                        start = pixel(subject)
                        screen = project(viewport, subject)
                        lifted = project(viewport, np.array(subject) + (0., 0., .2))
                        dx, dy = lifted[:2] - screen[:2]
                        end = QtCore.QPointF(start.x() + dx, start.y() + dy)
                        left, no_button = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
                        shift = QtCore.Qt.ShiftModifier
                        def send(kind, pos, button, buttons):
                            glob = viewport.mapToGlobal(pos.toPoint())
                            evt = QtGui.QMouseEvent(kind, pos, QtCore.QPointF(glob), button, buttons, shift)
                            QtCore.QCoreApplication.sendEvent(viewport, evt)
                        def move():
                            QtTest.QTest.mousePress(viewport, left, shift, pos=start)
                            send(QtCore.QEvent.MouseMove, end, no_button, left)
                            self.assertIs(manager.parametric_graph, baseline)
                            self.assertEqual(len(manager.graph_undo), 0)
                            self.assertTrue(np.allclose(dragged_positions() - initial, (0., 0., .2), atol=.02))
                        QtTest.QTest.mousePress(viewport, left, shift, pos=start)
                        send(QtCore.QEvent.MouseButtonRelease, QtCore.QPointF(start), left, no_button)
                        np.testing.assert_array_equal(dragged_positions(), initial)
                        move()
                        QtTest.QTest.keyClick(viewport, QtCore.Qt.Key_Escape)
                        send(QtCore.QEvent.MouseButtonRelease, end, left, no_button)
                        np.testing.assert_array_equal(dragged_positions(), initial)
                        self.assertIs(manager.parametric_graph, baseline)
                        move()
                        if strip:
                            mode.setCurrentIndex(mode.findData('faces_u'))
                            mode.setCurrentIndex(mode.findData('faces_u_loop'))
                            send(QtCore.QEvent.MouseButtonRelease, end, left, no_button)
                            np.testing.assert_array_equal(dragged_positions(), initial)
                            move()
                        send(QtCore.QEvent.MouseButtonRelease, end, left, no_button)
                        self.assertTrue(np.allclose(dragged_positions() - initial, (0., 0., .2), atol=.02))
                    else:
                        pane.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormOffsetZ').setValue(.2)
                        pane.findChild(QtWidgets.QPushButton, 'sharedFormMove').click()
                    self.assertIs(manager.parametric_graph, baseline)
                    host, _, buttons = owner.operation_panel.hosted_buttons
                    self.assertIs(host, pane)
                    if cancel:
                        buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        return
                    confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                    self.assertTrue(confirm.isVisible())
                    self.assertTrue(confirm.isEnabled())
                    confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    if pane is not None:
                        pane.reject()

            QtCore.QTimer.singleShot(100, drive)
            try:
                accepted = open_shared_form_box(owner, edit_id=base_feature.id if base_feature is not None else None)
                if errors:
                    raise errors[0]
                if cancel:
                    self.assertFalse(accepted)
                    self.assertIs(manager.parametric_graph,baseline)
                    self.assertNotIn(actor_name,viewport.actors)
                    self.assertNotIn('shared-form-box-loop-insertion',viewport.actors)
                    self.assertFalse(manager.undo_solid())
                    return
                self.assertTrue(accepted)
                self.assertNotIn(actor_name, viewport.actors)
                result = manager.parametric_graph
                feature = result.features[-1]
                if uncrease:
                    expected_box=uncrease_shared_loop(args)
                    self.assertEqual(feature.id,base_feature.id)
                    self.assertNotIn(SHARED_CREASE_CAGE,feature.parameters)
                    self.assertEqual(result.body_names[feature.id],baseline.body_names[feature.id])
                    np.testing.assert_allclose(feature.parameters[SHARED_VOLUME_CAGE],expected_box[SHARED_VOLUME_CAGE],atol=1.e-12)
                elif crease:
                    expected_crease=crease_shared_loop(args,5,2,1,'u_loop',-.12)
                    self.assertEqual(feature.parameters[SHARED_CREASE_CAGE],expected_crease[SHARED_CREASE_CAGE])
                    self.assertEqual(feature.parameters[FORM_BOX_AXIS_KNOTS],expected_crease[FORM_BOX_AXIS_KNOTS])
                    self.assertEqual(len(result.features),1 if baseline is None else len(baseline.features)+1)
                    self.assertEqual(len(result.latest_solid.solids()),1)
                elif both:
                    plan = plan_shared_loop_insertion(args,5,2,1,'u_loop',(-1,1),exact=True,fraction=.28)
                    self.assertEqual(feature.parameters[FORM_BOX_AXIS_KNOTS],plan.parameters[FORM_BOX_AXIS_KNOTS])
                    self.assertEqual(feature.parameters['spans'],plan.parameters['spans'])
                    self.assertNotIn('shared-form-box-loop-insertion',viewport.actors)
                    self.assertEqual(len(result.features),1 if baseline is None else len(baseline.features)+1)
                elif insertion:
                    reference, _ = insert_shared_loop_station(args, 5, 2, 1, 'u_loop', -1, exact=True)
                    self.assertEqual(feature.parameters[FORM_BOX_AXIS_KNOTS], reference[FORM_BOX_AXIS_KNOTS])
                    self.assertEqual(feature.parameters['spans'], reference['spans'])
                    self.assertEqual(len(result.features), 1 if baseline is None else len(baseline.features)+1)
                    self.assertAlmostEqual(result.latest_solid.volume, build_shared_form_box(args).volume, places=6)
                elif single:
                    reference=slide_shared_single_edge(args,5,2,1,'u_edge',-.08)
                    np.testing.assert_allclose(feature.parameters[SHARED_VOLUME_CAGE],reference[SHARED_VOLUME_CAGE],atol=1.e-12)
                    self.assertEqual(len(result.features),1 if baseline is None else len(baseline.features)+1)
                    changes=np.linalg.norm(shared_box_chart(feature.parameters).points-chart.points,axis=-1)
                    self.assertEqual({tuple(key) for key in np.argwhere(changes>1.e-10)},set(expected))
                elif slide:
                    reference = slide_shared_edge_loop(args,5,2,1,'u_loop',-.12)
                    np.testing.assert_allclose(feature.parameters[SHARED_VOLUME_CAGE],reference[SHARED_VOLUME_CAGE],atol=1.e-12)
                    self.assertEqual(feature.parameters['spans'],args['spans'])
                    self.assertEqual(len(result.features),1 if baseline is None else len(baseline.features)+1)
                else:
                    updated = np.array(feature.parameters[SHARED_VOLUME_CAGE]).reshape(chart.points.shape)
                    changed = {tuple(k) for k in np.argwhere(np.abs(updated[..., 2]) > 1.e-9)}
                    self.assertSetEqual(changed, set(expected))
                    for key in expected:
                        self.assertAlmostEqual(updated[key][2], .2, delta=.02 if drag else 1.e-10)
                file = Path(work) / 'Closed cage loop.fcad'
                save_snapshot(file, result.latest_solid, [], [], feature_graph=result)
                reopened = load_snapshot(file, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), result.to_data())
                self.assertTrue(manager.undo_solid())
                if uncrease:
                    self.assertEqual(manager.parametric_graph.to_data(),baseline.to_data())
                    self.assertIn(SHARED_CREASE_CAGE,manager.parametric_graph.feature_step(base_feature.id).parameters)
                else:
                    self.assertIsNone(manager.current_part)
                self.assertTrue(manager.redo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), result.to_data())
            finally:
                window.removeEventFilter(owner.recovery)


if __name__ == '__main__':
    unittest.main()
