"""A following independent datum may advance without moving two-sketch section links."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_AFFINE_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_later_datums, redefine_sketch_plane_from_later_datum
from UI.model.snapshot import load_snapshot, save_snapshot
import test_sketch_redefine_exact_station_pair as exact_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


def append_datums(graph, *, tilted=False):
    authored = {'origin': [1., 3., 'target_level']}
    if tilted:
        authored.update({'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    target = Feature.create('Independent following datum', 'datum_plane', authored)
    end = Feature.create('Farther datum', 'datum_plane', {'origin': [0., 0., 36.]})
    graph.set_parameters({**graph.parameters, 'target_level': '10 mm'})
    return graph.inserting(len(graph.features), [target, end]), target, end


class RedefineStationToNextDatumTest(TestCase):
    def test_exact_section_survives_one_step_reorder_and_later_parameter_replay(self):
        graph, first, second, receiver, _, _ = exact_fixture.receive(EXACT_AFFINE_SKETCH_SECTION)
        graph, target, farther = append_datums(graph)
        before = graph.to_data()
        original = graph.results[receiver.id]
        choice, later = compatible_redefine_later_datums(graph, receiver.id)
        self.assertEqual(later.identifier, farther.id)
        self.assertEqual(choice.identifier, target.id)
        plan = redefine_sketch_plane_from_later_datum(graph, receiver.id, target.id)
        candidate = plan.graph
        self.assertEqual(plan.advanced_datum.affected_ids, (receiver.id, target.id))
        self.assertEqual((plan.advanced_datum.old_position, plan.advanced_datum.new_position),
                         (choice.position, choice.position-1))
        self.assertTrue(candidate.feature_precedes(target.id, receiver.id))
        self.assertTrue(candidate.feature_precedes(receiver.id, farther.id))
        self.assertEqual(candidate.feature_step(receiver.id).input_id, target.id)
        self.assertEqual(candidate.feature_step(target.id), graph.feature_step(target.id))
        for source in (first, second, farther):
            self.assertEqual(candidate.feature_step(source.id), graph.feature_step(source.id))
        self.assertEqual(candidate.feature_step(receiver.id).parameters['links'],
                         graph.feature_step(receiver.id).parameters['links'])
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, original, candidate.results[receiver.id])
        self.assertEqual(graph.to_data(), before)

        with TemporaryDirectory() as work:
            file = Path(work)/'Receiver with advanced datum.fcad'
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        initial = reopened.results[receiver.id]
        reopened.set_parameters({**reopened.parameters, 'target_level': '12.5 mm'})
        moved = reopened.results[receiver.id]
        self.assertFalse(lost_projections(reopened, receiver.id))
        self.assertAlmostEqual(moved.profiles[0].center().Z - initial.profiles[0].center().Z, 2.5, places=8)
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, initial, moved)

    def test_later_plane_protection_and_reorientation_filter_are_atomic(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, target, farther = append_datums(graph, tilted=True)
        before = graph.to_data()
        (parallel,) = compatible_redefine_later_datums(graph, receiver.id)
        self.assertEqual(parallel.identifier, farther.id)
        self.assertEqual([item.identifier for item in compatible_redefine_later_datums(
            graph, receiver.id, allow_reorient=True)], [target.id, farther.id])
        self.assertEqual(compatible_redefine_later_datums(
            graph, receiver.id, allow_reorient=True, protected_ids=[target.id]), ())
        for bad, protected, error in (
                (farther.id, (target.id,), 'Timeline group'),
                (target.id, (target.id,), 'Timeline group'),
                (target.id, (receiver.id,), 'Timeline group')):
            with self.subTest(bad=bad, protected=protected), self.assertRaisesRegex(ValueError, error):
                redefine_sketch_plane_from_later_datum(graph, receiver.id, bad, allow_reorient=True,
                                                       protected_ids=protected)
        self.assertEqual(graph.to_data(), before)

    def test_lost_sections_do_not_grant_later_datum_reordering(self):
        graph, _, second, receiver, _, _ = tracked_fixture.receive()
        graph, target, _ = append_datums(graph)
        step = graph.feature_step(second.id)
        graph.edit(second.id, parameters={**step.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]}})
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        self.assertEqual(compatible_redefine_later_datums(graph, receiver.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_later_datum(graph, receiver.id, target.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_dialog_reviews_tilt_and_preserves_both_tracked_branches_before_commit(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, target, _ = append_datums(graph, tilted=True)
        baseline = graph.to_data()
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        self.assertIn(target.id, dialog.later_choices)
        dialog.use_later.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(target.id)
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertAlmostEqual(dialog.plan.tilt, 45.)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)
