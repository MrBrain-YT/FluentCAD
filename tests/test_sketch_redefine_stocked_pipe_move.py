"""One explicit native Move of the tube must not move any earlier stock."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_stocked_pipe import stocked_fixture
from UI.model.body_visibility import describe_body, solid_body_reference
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import FIXED_SECTION_PIPE_AXIS
from UI.model.sketch_plane_preview import _terminal_placement_geometry
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture_with_move(*, conic=True):
    graph, sketch, datum, root, base, pipe = stocked_fixture(conic=conic)
    bodies, names = graph.results[pipe.id].solids(), graph.body_names[pipe.id]
    body = bodies[-1]
    params = {'translation': [4.5, -2., 3.25], 'rotation': [0., 0., 0.],
              'pivot': list(body.bounding_box().center()), 'copy': False,
              'body_targets': [solid_body_reference(bodies, names, len(bodies) - 1)]}
    move = Feature.create('Tube position', 'move', params, pipe.id)
    return graph.inserting(len(graph.features), [move]), sketch, datum, root, base, pipe, move


class RedefineStockedPipeMoveTest(TestCase):
    def assert_same_final(self, previous, current, pipe, move):
        names = previous.body_names[pipe.id]
        self.assertEqual(len(names), 3)
        self.assertEqual(current.body_names[pipe.id], names)
        self.assertEqual(previous.body_names[move.id], current.body_names[move.id])
        self.assertEqual(current.body_names[move.id], names)
        self.assertEqual(current.feature_step(move.id), previous.feature_step(move.id))
        for graph in (previous, current):
            sources = tuple(graph.results[pipe.id].solids())
            output = tuple(graph.results[move.id].solids())
            for stock, retained_stock in zip(sources[:-1], output[:-1], strict=True):
                self.assertTrue(stock.is_same(retained_stock))
            displacement = output[-1].center() - sources[-1].center()
            self.assertLess((displacement - cad.Vector(*move.parameters['translation'])).length, 1.e-7)
            self.assertAlmostEqual(output[-1].volume, sources[-1].volume, places=7)
        old = tuple(previous.results[move.id].solids())
        new = tuple(current.results[move.id].solids())
        for before, after in zip(old, new, strict=True):
            self.assertAlmostEqual(before.volume, after.volume, places=7)
            self.assertLess((before.center() - after.center()).length, 1.e-7)
            for corner in ('min', 'max'):
                self.assertLess((getattr(before.bounding_box(), corner) -
                                 getattr(after.bounding_box(), corner)).length, 1.e-7)

    def test_stationary_ellipse_and_placed_tube_survive_reopen_and_parameter_edit(self):
        graph, sketch, datum, _, _, pipe, move = fixture_with_move()
        baseline = graph.to_data()
        self.assertTrue(can_review_redefine_placements(graph, sketch.id))
        with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
            redefine_sketch_plane(graph, sketch.id, datum.id, allow_reorient=True)
        plan = redefine_sketch_plane(graph, sketch.id, datum.id, allow_reorient=True, allow_placements=True)
        self.assertEqual(plan.fixed_pipes, (pipe.name,))
        self.assertEqual(plan.fixed_pipe_move_ids, (move.id,))
        self.assertFalse(plan.rigid_consumer_ids)
        proof, = plan.retained_moves
        self.assertEqual(proof.targets, ('body:' + pipe.id,))
        self.assertEqual(proof.translation, tuple(move.parameters['translation']))
        self.assertEqual(proof.rotation, (0., 0., 0.))
        self.assertEqual(proof.pivot, tuple(move.parameters['pivot']))
        self.assertEqual(plan.graph.feature_step(pipe.id).parameters[FIXED_SECTION_PIPE_AXIS],
                         list(graph.results[sketch.id].plane.z_dir))
        self.assertEqual(graph.to_data(), baseline)
        self.assert_same_final(graph, plan.graph, pipe, move)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Moved tube and fixed stock.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assert_same_final(graph, reopened, pipe, move)
        before = tuple(reopened.results[move.id].solids())
        reopened.set_parameters({'radius_control': '4 mm'})
        live = tuple(reopened.results[move.id].solids())
        self.assertGreater(live[-1].volume, before[-1].volume * 1.3)
        self.assertEqual(reopened.feature_step(move.id), move)
        self.assertEqual(reopened.body_names[move.id], graph.body_names[move.id])
        self.assertLess((live[-1].center() - reopened.results[pipe.id].solids()[-1].center()
                         - cad.Vector(*move.parameters['translation'])).length, 1.e-7)

    def test_wrong_targets_rotation_copy_geometric_fallback_and_more_consumers_are_refused(self):
        graph, sketch, datum, root, _, pipe, move = fixture_with_move(conic=False)
        cases = {
            'stock only': {'body_targets': ['body:' + root.id]},
            'tube and stock': {'body_targets': ['body:' + pipe.id, 'body:' + root.id]},
            'shape fallback': {'body_targets': [describe_body(graph.results[pipe.id].solids()[-1])]},
            'rotation': {'rotation': [0., 0., 5.]},
            'copy': {'copy': True},
        }
        def assert_rejected(rebuilt):
            original = rebuilt.to_data()
            self.assertIn(move.id, rebuilt.results)
            self.assertFalse(can_review_redefine_placements(rebuilt, sketch.id))
            with self.assertRaisesRegex(ValueError, 'isolated circular Pipe'):
                redefine_sketch_plane(rebuilt, sketch.id, datum.id, allow_reorient=True, allow_placements=True)
            self.assertEqual(rebuilt.to_data(), original)
        for label, params in cases.items():
            with self.subTest(label=label):
                assert_rejected(graph.replacing(replace(move, parameters={**move.parameters, **params})))
        for parent in (pipe.id, move.id):
            with self.subTest(parent=parent):
                other = Feature.create('Another consumer', 'move', {
                    'translation': [2., 1., 0.], 'body_targets': ['body:' + pipe.id],
                }, parent)
                candidate = graph.inserting(len(graph.features), [other])
                self.assertIn(other.id, candidate.results)
                assert_rejected(candidate)

    def test_native_review_only_highlights_translated_tube_and_commits_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, sketch, datum, _, _, pipe, move = fixture_with_move(conic=False)
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        original = graph.to_data()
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
                    self.assertIn('миров', dialog.review_label.text().lower())
                    wire = _terminal_placement_geometry(dialog.plan)
                    self.assertGreater(wire.n_points, 2)
                    tube = graph.results[move.id].solids()[-1].bounding_box()
                    for point in wire.points:
                        for value, lower, upper in zip(point, tube.min, tube.max, strict=True):
                            self.assertLessEqual(lower - 1.e-6, value)
                            self.assertLessEqual(value, upper + 1.e-6)
                    self.assertEqual(manager.parametric_graph.to_data(), original)
                    dialog.confirm.click() if accept else dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            self.assertEqual(view.redefine_project_sketch_plane(sketch.id), accept)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo), int(accept))
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id, datum.id)
        self.assert_same_final(graph, manager.parametric_graph, pipe, move)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
