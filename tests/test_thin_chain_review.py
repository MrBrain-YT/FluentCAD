"""A changed tangent connection is reviewed, never silently applied."""
from dataclasses import replace
import math
import unittest

from UI.model.feature_graph import Feature, RebuildError
from UI.model.thin_chain_review import prepare_thin_chain_review
from UI.model.thin_tangent_chain import resolve_tangent_plan
from test_thin_tangent_chain import path_graph


def design(*, two=False):
    graph, sketch, names = path_graph(corner=True)
    seed = [[sketch.id, names[0]]]
    plan, _ = resolve_tangent_plan(seed, sketch.id, graph.results)
    params = {'distance': 5., 'thickness': 1., 'wall': 'center', 'curves': plan.references,
              'thin_tangent_chain': plan.record(), 'operation': 'new_body'}
    first = Feature.create('First wall', 'extrude', params, sketch.id)
    result = graph.inserting(len(graph.features), [first])
    if not two:
        return result, sketch, [first]
    second = Feature.create('Upper wall', 'extrude', {**params, 'offset': 20., 'base_id': first.id}, sketch.id)
    return result.inserting(len(result.features), [second]), sketch, [first, second]


def detached_end(sketch):
    args = sketch.parameters
    args['points']['C1'] = [5., 9.]
    return replace(sketch, parameters=args)


def failure(graph, proposed):
    try:
        graph.replacing(proposed)
    except RebuildError as error:
        return error
    raise AssertionError('Changed chain was silently rebuilt.')


class ThinChainReviewTest(unittest.TestCase):
    def test_exact_atomic_candidate_contains_all_changed_memberships(self):
        graph, sketch, features = design(two=True)
        old_data = graph.to_data()
        self.assertAlmostEqual(graph.latest_solid.volume, 10. * (10. + 2. * math.pi), places=5)
        requested = detached_end(sketch)
        error = failure(graph, requested)
        self.assertRegex(str(error), 'review its chain')
        proposal = prepare_thin_chain_review(error, graph)
        self.assertIsNotNone(proposal)
        self.assertIs(proposal.original, graph)
        self.assertEqual(graph.to_data(), old_data)
        self.assertEqual([change.feature_id for change in proposal.reviews], [feature.id for feature in features])
        for operation, change in zip(features, proposal.reviews, strict=True):
            self.assertEqual((len(change.removed), len(change.added), len(change.retained)), (1, 0, 2))
            self.assertEqual((change.old_wires, change.new_wires), (1, 1))
            rebuilt = next(item for item in proposal.candidate.features if item.id == operation.id)
            self.assertEqual(len(rebuilt.parameters['curves']), 2)
            self.assertEqual(rebuilt.parameters['thin_tangent_chain']['seeds'],
                             operation.parameters['thin_tangent_chain']['seeds'])
            self.assertEqual(proposal.candidate.body_names[operation.id], graph.body_names[operation.id])
        self.assertAlmostEqual(proposal.candidate.latest_solid.volume, 10. * (5. + 2. * math.pi), places=5)
        self.assertEqual(next(item for item in proposal.candidate.features if item.id == sketch.id), requested)

    def test_disappearing_seed_and_unrelated_failure_have_no_automatic_proposal(self):
        graph, sketch, _ = design()
        params = sketch.parameters
        params['entities'] = params['entities'][1:]
        error = failure(graph, replace(sketch, parameters=params))
        self.assertIn('seed is missing', str(error))
        self.assertIsNone(prepare_thin_chain_review(error, graph))
        self.assertIsNone(prepare_thin_chain_review(ValueError('unrelated'), graph))


class ThinChainReviewNativeTest(unittest.TestCase):
    def test_preview_cancel_and_apply_keep_the_sketch_and_walls_in_one_undo(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from UI.main.thin_chain_review_dialog import ThinChainReviewDialog
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        graph, sketch, features = design(two=True)
        manager.install_parametric_graph(graph, reset_history=True)
        old = manager.current_part
        proposed = detached_end(sketch)
        error = failure(graph, proposed)
        original_visibility = manager.plotter.actors['main_part'].GetVisibility()
        original_camera = manager.plotter.camera_position

        def open_review():
            self.assertTrue(owner.offer_reference_repair(error))
            dialog = owner.active_operation_dialog
            self.addCleanup(dispose_viewport_test_widget, dialog)
            self.assertIsInstance(dialog, ThinChainReviewDialog)
            self.assertIs(manager.parametric_graph, graph)
            self.assertIs(manager.current_part, old)
            self.assertIsNotNone(dialog.preview.actor)
            self.assertFalse(dialog.preview.actor.GetPickable())
            self.assertAlmostEqual(dialog.candidate.latest_solid.volume, 10. * (5. + 2. * math.pi), places=5)
            self.assertEqual(dialog.choices.currentData(), features[0].id)
            self.assertEqual(dialog.labels['removed'][1].text(), '1')
            self.assertTrue(dialog.actors)
            self.assertTrue(all(not actor.GetPickable() for actor in dialog.actors))
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.accept()
            self.assertIs(manager.parametric_graph, graph)
            return dialog

        dialog = open_review()
        dialog.reject()
        self.assertFalse(dialog.actors)
        self.assertIsNone(dialog.preview.actor)
        self.assertEqual(manager.plotter.actors['main_part'].GetVisibility(), original_visibility)
        self.assertEqual(manager.plotter.camera_position, original_camera)
        self.assertFalse(manager.graph_undo)

        dialog = open_review()
        dialog.choices.setCurrentIndex(1)
        self.assertEqual(dialog.choices.currentData(), features[1].id)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        self.assertFalse(dialog.actors)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertAlmostEqual(result.latest_solid.volume, 10. * (5. + 2. * math.pi), places=5)
        actual = next(item for item in result.features if item.id == sketch.id)
        self.assertEqual(actual, proposed)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), result.to_data())

    def test_finish_sketch_reviews_pending_graph_and_cancel_keeps_editing(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from UI.main.thin_chain_review_dialog import ThinChainReviewDialog
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        graph, sketch, _ = design()
        manager.install_parametric_graph(graph, reset_history=True)
        manager.thin_chain_sketch_review = lambda error: owner.offer_reference_repair(error, finish_sketch=True)
        manager.start_history_sketch(sketch.id)
        self.assertTrue(manager.sketch_editing)
        manager.move_history_point('C1', (5., 9.))
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertIsInstance(dialog, ThinChainReviewDialog)
        self.assertTrue(dialog.finish_sketch)
        self.assertTrue(manager.sketch_editing)
        dialog.reject()
        self.assertTrue(manager.sketch_editing)
        self.assertEqual(manager.history_edit_id, sketch.id)
        self.assertIs(manager.parametric_graph, graph)

        manager.move_history_point('C1', (5., 9.))
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertIsInstance(dialog, ThinChainReviewDialog)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        self.assertFalse(manager.sketch_editing)
        self.assertIsNone(manager.history_edit_id)
        self.assertAlmostEqual(manager.current_part.volume, 5. * (5. + 2. * math.pi), places=5)
        edited = next(item for item in manager.parametric_graph.features if item.id == sketch.id)
        self.assertEqual(edited.parameters.get('constraints'), sketch.parameters.get('constraints'))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
