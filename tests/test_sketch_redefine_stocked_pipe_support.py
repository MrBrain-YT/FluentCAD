"""The receiving sketch does not own the stationary tube's fixture coordinates."""
from dataclasses import replace
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_downstream_support_move import supports
from test_sketch_redefine_stocked_pipe import stocked_fixture
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.referenced_move import REFERENCED_MOVE
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.sketch_reprojected_moves import ReprojectedSupportMove
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, early=True, conic=False):
    model, receiver, datum, root, stock, pipe = stocked_fixture(conic=conic)
    model, frame, axis = supports(model)
    if early:
        steps = list(model.features[:-2])
        position = next(index for index, step in enumerate(steps) if step.id == receiver.id)
        steps[position:position] = [frame, axis]
        model = FeatureGraph(steps, model.parameters)
    return model, receiver, datum, root, stock, pipe, frame, axis


def place(model, pipe, parent, name, **recipe):
    step = Feature.create(name, 'move', {**recipe, 'copy': False, 'body_targets': [f'body:{pipe.id}']}, parent.id)
    return model.inserting(len(model.features), [step]), step


def about(axis):
    return {'mode': 'axis', 'axis': {'kind': 'datum', 'source': axis.id}, 'angle': 'swing', 'reverse': True}


def about_frame(frame, letter):
    return {'mode': 'axis', 'axis': {'kind': 'frame', 'source': frame.id, 'axis': letter},
            'angle': 'swing', 'reverse': True}


def along(frame, *, distance=4.):
    return {'mode': 'translate', 'frame': frame.id, 'values': ['travel', 2., distance]}


def propose(graph, receiver, datum, *, review=True):
    return redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True, allow_placements=review)


def four_placements(*, conic=False):
    graph, receiver, datum, root, stock, pipe, frame, axis = design(conic=conic)
    graph, world = place(graph, pipe, pipe, 'Сдвиг в мировой системе', translation=[9., -1., 3.])
    graph, spin = place(graph, pipe, world, 'Поворот вокруг оси СК', **{REFERENCED_MOVE: about_frame(frame, 'Y')})
    graph, axis_spin = place(graph, pipe, spin, 'Поворот вокруг построенной оси', **{REFERENCED_MOVE: about(axis)})
    graph, last = place(graph, pipe, axis_spin, 'Конечный сдвиг трубы', **{REFERENCED_MOVE: along(frame, distance=35.)})
    return graph, receiver, datum, pipe, frame, axis, (world, spin, axis_spin, last)


def rotate_point(center, anchor, direction, degrees):
    offset = center - anchor
    theta = radians(degrees)
    return (anchor + offset * cos(theta) + direction.cross(offset) * sin(theta)
            + direction * offset.dot(direction) * (1. - cos(theta)))


class StationaryPipeFixtureMoveTest(TestCase):
    def assert_pose(self, model, pipe, step, expected_center, parent):
        original = model.results[parent.id].solids()
        result = model.results[step.id].solids()
        self.assertEqual(model.feature_step(step.id), step)
        self.assertEqual(model.body_names[step.id], model.body_names[pipe.id])
        self.assertEqual(len(result), 3)
        for previous, unchanged in zip(original[:-1], result[:-1], strict=True):
            self.assertTrue(previous.is_same(unchanged))
        self.assertTrue(result[-1].is_valid)
        self.assertAlmostEqual(result[-1].volume, original[-1].volume, places=7)
        self.assertLess((result[-1].center()-expected_center).length, 1.e-7)

    def assert_same_world_tube(self, old, new, stage):
        initial = old.results[stage.id].solids()[-1]
        proposed = new.results[stage.id].solids()[-1]
        self.assertLess((initial.center()-proposed.center()).length, 1.e-7)
        self.assertAlmostEqual(initial.intersect(proposed).volume, initial.volume, places=7)

    def test_earlier_named_axis_and_ucs_keep_their_order_and_live_values_after_reopen(self):
        graph, receiver, datum, _, _, pipe, frame, axis = design()
        graph, first = place(graph, pipe, pipe, 'First pose about fixture axis', **{REFERENCED_MOVE: about(axis)})
        graph, last = place(graph, pipe, first, 'Terminal travel along fixture', **{REFERENCED_MOVE: along(frame)})
        before = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, receiver.id))
        with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
            propose(graph, receiver, datum, review=False)
        plan = propose(graph, receiver, datum)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(plan.fixed_pipe_move_ids, (first.id, last.id))
        rotation, travel = plan.retained_moves
        self.assertIsInstance(rotation, ReprojectedSupportMove)
        self.assertIsInstance(travel, ReprojectedSupportMove)
        self.assertEqual((rotation.motion.support, rotation.motion.angle), (axis.name, -30.))
        self.assertEqual((travel.motion.support, travel.motion.components), (frame.name, (4., 2., 4.)))
        self.assertLess((cad.Vector(*travel.motion.displacement)-cad.Vector(-2., 4., 4.)).length, 1.e-8)
        self.assertEqual(plan.graph.feature_step(frame.id), frame)
        self.assertEqual(plan.graph.feature_step(axis.id), axis)
        for step in (first, last):
            self.assert_same_world_tube(graph, plan.graph, step)
        with TemporaryDirectory() as directory:
            filename = Path(directory, 'Independent named Pipe motions.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        reopened.set_parameters({**reopened.parameters, 'swing': '15 deg', 'heading': '0 deg', 'travel': '7 mm'})
        anchor, direction = cad.Vector(3., 4., 5.), cad.Vector(1., 0., 0.)
        published_axis = reopened.results[axis.id]
        self.assertLess((published_axis.position-anchor).length, 1.e-8)
        self.assertLess((published_axis.direction-direction).length, 1.e-8)
        seed = reopened.results[pipe.id].solids()[-1]
        offset = seed.center()-anchor
        theta = radians(-15.)
        intermediate = anchor + offset*cos(theta) + direction.cross(offset)*sin(theta) + (
            direction*offset.dot(direction)*(1.-cos(theta)))
        self.assert_pose(reopened, pipe, first, intermediate, pipe)
        self.assert_pose(reopened, pipe, last, intermediate+cad.Vector(7., 2., 4.), first)
        self.assertGreater((reopened.results[last.id].solids()[-1].center() -
                            plan.graph.results[last.id].solids()[-1].center()).length, 1.)

    def test_fixed_world_pose_then_earlier_frame_travel_keeps_same_conic_tube(self):
        graph, receiver, datum, _, _, pipe, frame, _ = design(conic=True)
        graph, first = place(graph, pipe, pipe, 'Move in world', translation=[12., 1., -3.])
        graph, last = place(graph, pipe, first, 'Move in fixture', **{REFERENCED_MOVE: along(frame)})
        plan = propose(graph, receiver, datum)
        self.assertEqual(plan.fixed_pipe_move_ids, (first.id, last.id))
        self.assert_same_world_tube(graph, plan.graph, first)
        self.assert_same_world_tube(graph, plan.graph, last)
        seed = plan.graph.results[pipe.id].solids()[-1].center()
        self.assert_pose(plan.graph, pipe, first, seed+cad.Vector(12., 1., -3.), pipe)
        self.assert_pose(plan.graph, pipe, last, seed+cad.Vector(10., 5., 1.), first)

    def test_built_but_late_unsupported_or_retargeted_movements_are_not_certified(self):
        early, receiver, datum, root, _, pipe, frame, axis = design()
        late, late_receiver, late_datum, _, _, late_pipe, late_frame, late_axis = design(early=False)
        cases = []
        for recipe in (along(late_frame), about(late_axis), about_frame(late_frame, 'X')):
            candidate, step = place(late, late_pipe, late_pipe, 'Late fixture', **{REFERENCED_MOVE: recipe})
            cases.append((candidate, late_receiver, late_datum, step))
        candidate, step = place(early, pipe, pipe, 'Unsupported world reference', **{
            REFERENCED_MOVE: {**about(axis), 'axis': {'kind': 'world', 'axis': 'Z'}},
        })
        cases.append((candidate, receiver, datum, step))
        _, rooted_move = place(early, pipe, pipe, 'Change original proven recipe', **{REFERENCED_MOVE: about(axis)})
        for args in ({'copy': True}, {'body_targets': [f'body:{root.id}']},
                     {'body_targets': [f'body:{pipe.id}', f'body:{root.id}']}):
            step = replace(rooted_move, parameters={**rooted_move.parameters, **args})
            cases.append((early.inserting(len(early.features), [step]), receiver, datum, step))
        for candidate, source, plane, step in cases:
            with self.subTest(step=step.parameters):
                self.assertIn(step.id, candidate.results)
                before = candidate.to_data()
                self.assertFalse(can_review_redefine_placements(candidate, source.id))
                with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                    propose(candidate, source, plane)
                self.assertEqual(candidate.to_data(), before)

    def test_named_frame_axes_keep_signed_pivot_and_certify_complete_stationary_tube(self):
        for letter, direction in (('X', (0., 1., 0.)), ('Y', (-1., 0., 0.)), ('Z', (0., 0., 1.))):
            with self.subTest(local_axis=letter):
                graph, receiver, datum, _, _, pipe, frame, _ = design()
                graph, spin = place(graph, pipe, pipe, f'Move around local {letter}',
                                    **{REFERENCED_MOVE: about_frame(frame, letter)})
                before = graph.to_data()
                self.assertTrue(can_review_redefine_placements(graph, receiver.id))
                plan = propose(graph, receiver, datum)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(plan.fixed_pipe_move_ids, (spin.id,))
                reviewed, = plan.retained_moves
                self.assertEqual(reviewed.motion.support, f'{frame.name} / {letter}')
                self.assertEqual(reviewed.motion.angle, -30.)
                anchor = cad.Vector(-4., 3., 5.)
                axis = cad.Vector(direction)
                self.assertLess((cad.Vector(reviewed.motion.origin) - anchor).length, 1.e-9)
                self.assertLess((cad.Vector(reviewed.motion.direction) - axis).length, 1.e-9)
                self.assertEqual(len(reviewed.motion.basis), 3)
                for actual, expected in zip(reviewed.motion.basis, ((0., 1., 0.), (-1., 0., 0.), (0., 0., 1.)), strict=True):
                    self.assertLess((cad.Vector(actual) - cad.Vector(expected)).length, 1.e-9)
                self.assert_same_world_tube(graph, plan.graph, spin)
                center = graph.results[pipe.id].solids()[-1].center()
                self.assert_pose(plan.graph, pipe, spin, rotate_point(center, anchor, axis, -30.), pipe)

    def test_four_mixed_stages_retain_stock_and_follow_driving_ucs_after_reopen(self):
        graph, receiver, datum, pipe, frame, axis, stages = four_placements(conic=True)
        world, spin, axis_spin, last = stages
        before = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, receiver.id))
        with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
            propose(graph, receiver, datum, review=False)
        plan = propose(graph, receiver, datum)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(plan.fixed_pipe_move_ids, tuple(stage.id for stage in stages))
        self.assertEqual(tuple(stage.input_id for stage in plan.retained_moves), (pipe.id, world.id, spin.id, axis_spin.id))
        self.assertEqual(tuple(stage.targets for stage in plan.retained_moves), ((f'body:{pipe.id}',),) * 4)
        self.assertEqual(plan.graph.feature_step(frame.id), frame)
        self.assertEqual(plan.graph.feature_step(axis.id), axis)
        for stage in stages:
            self.assert_same_world_tube(graph, plan.graph, stage)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Four exact mixed Pipe poses.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        reopened.set_parameters({**reopened.parameters, 'heading': '0 deg', 'travel': '7 mm', 'swing': '15 deg'})
        anchor = cad.Vector(3., 4., 5.)
        p0 = reopened.results[pipe.id].solids()[-1].center()
        p1 = p0 + cad.Vector(9., -1., 3.)
        p2 = rotate_point(p1, anchor, cad.Vector(0., 1., 0.), -15.)
        p3 = rotate_point(p2, anchor, cad.Vector(1., 0., 0.), -15.)
        p4 = p3 + cad.Vector(7., 2., 35.)
        for step, expected, parent in zip(stages, (p1, p2, p3, p4), (pipe, world, spin, axis_spin), strict=True):
            self.assert_pose(reopened, pipe, step, expected, parent)
        self.assertGreater((reopened.results[last.id].solids()[-1].center()
                            - plan.graph.results[last.id].solids()[-1].center()).length, 1.)

    def test_native_russian_review_of_four_mixed_stages_shows_only_final_tube_and_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, receiver, datum, _, frame, axis, stages = four_placements()
        _, _, penultimate, last = stages
        data = graph.to_data()
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        for confirm in (False, True):
            errors = []

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.allow_placements.isVisible())
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(datum.id))
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.allow_placements.setChecked(True)
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    label = dialog.review_label.text()
                    for text in (*(stage.name for stage in stages), axis.name, frame.name + ' / Y',
                                 '-30°', '+4, +2, +35', 'только конечное положение'):
                        self.assertIn(text, label)
                    self.assertEqual(dialog.plan.fixed_pipe_move_ids, tuple(stage.id for stage in stages))
                    overlay = _terminal_placement_geometry(dialog.plan)
                    intermediate = graph.results[penultimate.id].solids()[-1].bounding_box()
                    final = graph.results[last.id].solids()[-1].bounding_box()
                    self.assertGreater(final.min.Z, intermediate.max.Z+1.)
                    self.assertGreater(overlay.n_points, 2)
                    for point in overlay.points:
                        for value, lower, upper in zip(point, final.min, final.max, strict=True):
                            self.assertLessEqual(lower-1.e-6, value)
                            self.assertLessEqual(value, upper+1.e-6)
                    self.assertEqual(manager.parametric_graph.to_data(), data)
                    dialog.confirm.click() if confirm else dialog.reject()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            self.assertEqual(view.redefine_project_sketch_plane(receiver.id), confirm)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo), int(confirm))
        self.assertEqual(manager.parametric_graph.feature_step(receiver.id).input_id, datum.id)
        for stage in stages:
            self.assert_same_world_tube(graph, manager.parametric_graph, stage)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), data)
