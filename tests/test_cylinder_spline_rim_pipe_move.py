"""One reviewed terminal translation may follow the exact live rim Pipe."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_cylinder_spline_rim_pipe as rim_fixture
import test_native_sketch_dimension_edit as native_fixture
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def layout():
    base, stock, source, receiver, datum, raised, _, _, params = rim_fixture.layout(reverse=True, both=True)
    pipe = Feature.create('Live exact rim tube', 'pipe', params, receiver.id)
    graph = base.inserting(len(base.features), [pipe])
    move = Feature.create('Перенос трубы', 'move', {
        'translation': [4.5, -2., 3.25], 'rotation': [0., 0., 0.], 'copy': False,
        'pivot': list(graph.results[pipe.id].solids()[-1].bounding_box().center()),
        'body_targets': ['body:' + pipe.id],
    }, pipe.id)
    return graph.inserting(len(graph.features), [move]), stock, source, receiver, datum, raised, pipe, move


class CylinderSplineRimPipeMoveTest(TestCase):
    def assert_world_outputs(self, baseline, reviewed, stock, pipe, move):
        names = (*baseline.body_names[stock.id], 'body:' + pipe.id)
        for graph in (baseline, reviewed):
            old_stock, tube = graph.results[pipe.id].solids()
            retained, output = graph.results[move.id].solids()
            self.assertTrue(retained.is_same(old_stock))
            self.assertTrue(retained.is_same(graph.results[stock.id].solids()[0]))
            self.assertEqual(graph.body_names[move.id], names)
            self.assertLess((output.center() - tube.center() - cad.Vector(*move.parameters['translation'])).length, 1.e-7)
        old, new = baseline.results[move.id].solids()[-1], reviewed.results[move.id].solids()[-1]
        self.assertAlmostEqual(old.volume, new.volume, places=8)
        self.assertLess((old.center() - new.center()).length, 1.e-7)
        self.assertEqual(reviewed.feature_step(move.id), move)
        self.assertEqual(reviewed.feature_step(pipe.id), pipe)
        self.assertNotIn(FIXED_SECTION_PIPE_AXIS, reviewed.feature_step(pipe.id).parameters)

    def test_requires_explicit_review_and_preserves_pipe_and_move_on_two_planes_and_reopen(self):
        graph, stock, _, receiver, datum, raised, pipe, move = layout()
        original = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, receiver.id))
        for target in (datum, raised):
            with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
            plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True, allow_placements=True)
            self.assertEqual(plan.fixed_pipes, (pipe.name,))
            self.assertEqual(plan.fixed_pipe_move_ids, (move.id,))
            self.assertEqual(plan.retained_moves[0].targets, ('body:' + pipe.id,))
            self.assertFalse(plan.rigid_consumer_ids)
            self.assert_world_outputs(graph, plan.graph, stock, pipe, move)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Moved exact sector rim tube.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assert_world_outputs(graph, opened, stock, pipe, move)
        self.assertEqual(graph.to_data(), original)

    def test_refuses_unreviewed_target_rotation_copy_and_later_consumers(self):
        graph, stock, _, receiver, datum, _, pipe, move = layout()
        stock_name, = graph.body_names[stock.id]
        variants = (
            {'body_targets': [stock_name]}, {'body_targets': ['body:' + pipe.id, stock_name]},
            {'rotation': [0., 0., 5.]}, {'copy': True},
        )
        for params in variants:
            with self.subTest(params=params):
                candidate = graph.replacing(replace(move, parameters={**move.parameters, **params}))
                self.assertIn(move.id, candidate.results)
                self.assertFalse(can_review_redefine_placements(candidate, receiver.id))
                with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                    redefine_sketch_plane(candidate, receiver.id, datum.id, allow_reorient=True, allow_placements=True)
        for parent in (pipe.id, move.id):
            other = Feature.create('Unreviewed move', 'move', {
                'translation': [2., 1., 0.], 'body_targets': ['body:' + pipe.id],
            }, parent)
            candidate = graph.inserting(len(graph.features), [other])
            self.assertFalse(can_review_redefine_placements(candidate, receiver.id))
            with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                redefine_sketch_plane(candidate, receiver.id, datum.id, allow_reorient=True, allow_placements=True)

    def test_native_russian_review_accepts_only_after_explicit_checkbox_then_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, stock, _, receiver, datum, _, pipe, move = layout()
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        baseline = graph.to_data()
        for accept in (False, True):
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
                    self.assertIn('Трубы останутся на прежнем месте', dialog.review_label.text())
                    self.assertIn(move.name, dialog.review_label.text())
                    self.assertEqual(dialog.plan.retained_moves[0].targets, ('body:' + pipe.id,))
                    self.assertEqual(manager.parametric_graph.to_data(), baseline)
                    dialog.confirm.click() if accept else dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            self.assertEqual(view.redefine_project_sketch_plane(receiver.id), accept)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo), int(accept))
        self.assert_world_outputs(graph, manager.parametric_graph, stock, pipe, move)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
