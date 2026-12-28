"""Canonical base planes can receive certified live section links without moving them."""
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_origin_support import origin_support_parameters
from UI.model.sketch_redefine_plane import (
    compatible_redefine_origin_supports, redefine_sketch_plane_from_origin,
)
import test_sketch_redefine_exact_station_pair as exact_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


class RedefineStationToOriginTest(TestCase):
    def test_created_canonical_plane_preserves_exact_station_world_curve(self):
        graph, first, second, receiver, _, link = exact_fixture.receive(EXACT_COMPOSED_SKETCH_SECTION)
        before = graph.to_data()
        original = graph.results[receiver.id]
        choices = compatible_redefine_origin_supports(graph, receiver.id, allow_reorient=True)
        self.assertIn('origin:YZ', {choice.key for choice in choices})
        plan = redefine_sketch_plane_from_origin(graph, receiver.id, 'YZ', allow_reorient=True)
        candidate = plan.graph
        moved = candidate.results[receiver.id]
        self.assertEqual(plan.origin_plane, 'YZ')
        self.assertEqual(len(candidate.features), len(graph.features)+1)
        datum = candidate.feature_step(candidate.feature_step(receiver.id).input_id)
        self.assertEqual(datum.kind, 'datum_plane')
        self.assertIsNone(datum.input_id)
        self.assertTrue(candidate.feature_precedes(datum.id, receiver.id))
        self.assertEqual(tuple(moved.plane.z_dir), (1., 0., 0.))
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, original, moved)
        for source in (first, second):
            self.assertEqual(candidate.feature_step(source.id), graph.feature_step(source.id))
        self.assertEqual(candidate.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         link['direction_mode'])
        self.assertEqual(graph.to_data(), before)

    def test_existing_canonical_plane_reused_for_two_tracked_branches(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        canonical = Feature.create('Canonical XY', 'datum_plane', origin_support_parameters('XY'))
        graph = graph.inserting(len(graph.features)-1, [canonical])
        before = graph.to_data()
        original = graph.results[receiver.id]
        plan = redefine_sketch_plane_from_origin(graph, receiver.id, 'XY')
        moved = plan.graph.results[receiver.id]
        self.assertEqual(plan.origin_plane, 'XY')
        self.assertEqual(len(plan.graph.features), len(graph.features))
        self.assertEqual(plan.graph.feature_step(receiver.id).input_id, canonical.id)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(self, original, moved)
        self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in original.linked_edges))
        self.assertAlmostEqual(moved.profiles[0].center().Z, 0., places=8)
        self.assertEqual(graph.to_data(), before)

    def test_lost_tracked_branch_does_not_offer_an_origin_plane_or_commit(self):
        graph, _, second, receiver, _, _ = tracked_fixture.receive()
        step = graph.feature_step(second.id)
        graph.edit(second.id, parameters={**step.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]}})
        self.assertTrue(lost_projections(graph, receiver.id))
        before = graph.to_data()
        self.assertEqual(compatible_redefine_origin_supports(graph, receiver.id, allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_origin(graph, receiver.id, 'YZ', allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_dialog_offers_origin_alongside_earlier_datums_and_previews_on_request(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        previews = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, preview=previews.append)
        self.addCleanup(dialog.deleteLater)
        initial = graph.to_data()
        self.assertGreater(len(dialog.choices), 0)
        self.assertIn('origin:YZ', dialog.origin_choices)
        dialog.use_origin.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData('origin:YZ')
        self.assertGreaterEqual(index, 0)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(previews[-1], dialog.plan)
        self.assertEqual(dialog.plan.origin_plane, 'YZ')
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), initial)
