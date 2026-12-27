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


def fixture_with_move(*, conic=True, rotation=(0.,0.,0.), translation=(4.5,-2.,3.25)):
    graph, sketch, datum, root, base, pipe = stocked_fixture(conic=conic)
    bodies, names = graph.results[pipe.id].solids(), graph.body_names[pipe.id]
    body = bodies[-1]
    params = {'translation':list(translation),'rotation':list(rotation),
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
            pivot=cad.Vector(*move.parameters['pivot'])
            position=cad.Pos(*(pivot+cad.Vector(*move.parameters['translation'])))
            rotation=cad.Rot(*move.parameters['rotation'])
            intended=sources[-1].moved(position*rotation*cad.Pos(*(-pivot)))
            self.assertLess((output[-1].center()-intended.center()).length, 1.e-7)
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

    def test_stationary_stocked_pipe_preserves_exact_world_pivot_and_rigid_placement(self):
        rotation=(10.,-18.,27.)
        for conic,translation in ((False,(4.5,-2.,3.25)),(True,(4.5,-2.,3.25)),(True,(0.,0.,0.))):
            with self.subTest(conic=conic,translation=translation):
                graph,sketch,datum,_,_,pipe,move=fixture_with_move(
                    conic=conic,rotation=rotation,translation=translation)
                baseline=graph.to_data()
                self.assertTrue(can_review_redefine_placements(graph,sketch.id))
                with self.assertRaisesRegex(ValueError,'isolated circular Pipe'):
                    redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True)
                plan=redefine_sketch_plane(graph,sketch.id,datum.id,allow_reorient=True,allow_placements=True)
                self.assertEqual(graph.to_data(),baseline)
                self.assertEqual(plan.fixed_pipes,(pipe.name,))
                self.assertEqual(plan.fixed_pipe_move_ids,(move.id,))
                proof,=plan.retained_moves
                self.assertEqual(proof.rotation,rotation)
                self.assertEqual(proof.translation,translation)
                self.assertEqual(proof.pivot,tuple(move.parameters['pivot']))
                with TemporaryDirectory() as work:
                    path=Path(work,'Fixed pivot on stocked Pipe.fcad')
                    save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
                    reopened=load_snapshot(path,include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(),plan.graph.to_data())
                for model in (graph,plan.graph,reopened):
                    inputs=tuple(model.results[pipe.id].solids())
                    outputs=tuple(model.results[move.id].solids())
                    self.assertTrue(all(a.is_same(b) for a,b in zip(inputs[:-1],outputs[:-1],strict=True)))
                    pivot=cad.Vector(*proof.pivot)
                    placement=cad.Pos(*(pivot+cad.Vector(*translation)))*cad.Rot(*rotation)*cad.Pos(*(-pivot))
                    expected=inputs[-1].moved(placement)
                    self.assertTrue(outputs[-1].is_valid)
                    self.assertLess((outputs[-1].center()-expected.center()).length,1.e-7)
                    self.assertAlmostEqual(outputs[-1].volume,expected.volume,places=7)
                    self.assertAlmostEqual(outputs[-1].intersect(expected).volume,expected.volume,places=7)
                    for key in ('min','max'):
                        self.assertLess((getattr(expected.bounding_box(),key)
                                         -getattr(outputs[-1].bounding_box(),key)).length,1.e-7)
                self.assertEqual(reopened.feature_step(move.id),move)
                self.assertEqual(reopened.body_names[move.id],graph.body_names[move.id])

    def test_wrong_targets_unpinned_rotation_copy_and_more_consumers_are_refused(self):
        graph, sketch, datum, root, _, pipe, move = fixture_with_move(conic=False)
        cases = {
            'stock only': {'body_targets': ['body:' + root.id]},
            'tube and stock': {'body_targets': ['body:' + pipe.id, 'body:' + root.id]},
            'shape fallback': {'body_targets': [describe_body(graph.results[pipe.id].solids()[-1])]},
            'no move': {'translation': [0., 0., 0.]},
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
        no_pivot={key:value for key,value in move.parameters.items() if key!='pivot'}
        assert_rejected(graph.replacing(replace(move,parameters={**no_pivot,'rotation':[0.,0.,5.]})))
        sibling = Feature.create('Another consumer', 'move', {
            'translation': [2., 1., 0.], 'body_targets': ['body:' + pipe.id],
        }, pipe.id)
        assert_rejected(graph.inserting(len(graph.features), [sibling]))
        second = Feature.create('Second dependent pose', 'move', {
            'translation': [2., 1., 0.], 'body_targets': ['body:' + pipe.id],
        }, move.id)
        fork = Feature.create('Branch off first dependent pose', 'move', {
            'translation': [0., 1., 1.], 'body_targets': ['body:' + pipe.id],
        }, move.id)
        assert_rejected(graph.inserting(len(graph.features), [second, fork]))

    def test_native_review_rotated_stocked_tube_shows_fixed_world_pivot_and_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, sketch, datum, _, _, pipe, move = fixture_with_move(conic=False,rotation=(10.,-18.,27.))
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
                    self.assertIn('фиксированная мировая точка поворота',dialog.review_label.text())
                    self.assertIn('+27°',dialog.review_label.text())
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
