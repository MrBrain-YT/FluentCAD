"""Advance an independent Patch while preserving reviewed sketch links."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_surfaces, redefine_sketch_plane_from_later_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
import test_sketch_redefine_exact_station_pair as exact_fixture
import test_sketch_redefine_station_to_patch as patch_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


def append_patch(graph, receiver, *, tilted=False):
    graph, datum, outline, patch, offset = patch_fixture.with_patch(graph, receiver, tilted=tilted)
    earlier = [step for step in graph.features if step not in (patch, offset)]
    farther = Feature.create('Farther Patch using the same outline', PATCH_KIND, patch.parameters, outline.id)
    fresh = FeatureGraph([*earlier, patch, farther], graph.parameters)
    return fresh, datum, outline, patch, farther


class RedefineStationToNextPatchTest(TestCase):
    def test_advances_only_the_patch_and_reopened_profile_follows_it(self):
        graph, first, second, receiver, _, _ = exact_fixture.receive(EXACT_COMPOSED_SKETCH_SECTION)
        graph, datum, outline, patch, farther = append_patch(graph, receiver)
        baseline = graph.to_data()
        original = graph.results[receiver.id]
        (offer,) = compatible_redefine_later_surfaces(graph, receiver.id, visible_ids=(patch.id, farther.id))
        self.assertEqual(offer.source_id, patch.id)
        plan = redefine_sketch_plane_from_later_surface(graph, receiver.id, patch.id)
        rebuilt = plan.graph
        self.assertEqual(plan.advanced_surface.affected_ids, (receiver.id, patch.id))
        self.assertEqual((plan.advanced_surface.old_position, plan.advanced_surface.new_position),
                         (offer.position, offer.position-1))
        support = rebuilt.feature_step(rebuilt.feature_step(receiver.id).input_id)
        self.assertEqual((support.input_id, support.parameters['method']), (patch.id, SURFACE_SKETCH_PLANE))
        self.assertTrue(rebuilt.feature_precedes(outline.id, patch.id))
        self.assertTrue(rebuilt.feature_precedes(patch.id, support.id))
        self.assertTrue(rebuilt.feature_precedes(support.id, receiver.id))
        self.assertTrue(rebuilt.feature_precedes(receiver.id, farther.id))
        for source in (first, second, datum, outline, patch, farther):
            self.assertEqual(rebuilt.feature_step(source.id), graph.feature_step(source.id))
        moved = rebuilt.results[receiver.id]
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, original, moved)
        self.assertEqual(graph.to_data(), baseline)

        with TemporaryDirectory() as work:
            path = Path(work)/'Earlier Patch after advance.fcad'
            save_snapshot(path, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
            opened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), rebuilt.to_data())
        opened.edit(datum.id, parameters={'origin': [30., 2., 11.]})
        updated = opened.results[receiver.id]
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertAlmostEqual(updated.profiles[0].center().Z - moved.profiles[0].center().Z, 3., places=8)
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, moved, updated)

    def test_hidden_protected_or_nonadjacent_patch_cannot_advance(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, farther = append_patch(graph, receiver, tilted=True)
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_later_surfaces(
            graph, receiver.id, visible_ids=[farther.id], allow_reorient=True), ())
        self.assertEqual(compatible_redefine_later_surfaces(
            graph, receiver.id, visible_ids=[patch.id], allow_reorient=True, protected_ids=[receiver.id]), ())
        for candidate, protected, reason in ((farther, (), 'only active independent datum planes'),
                                               (patch, (patch.id,), 'Timeline group')):
            with self.subTest(candidate=candidate.name), self.assertRaisesRegex(ValueError, reason):
                redefine_sketch_plane_from_later_surface(graph, receiver.id, candidate.id,
                                                          allow_reorient=True, protected_ids=protected)
        self.assertEqual(graph.to_data(), baseline)

    def test_patch_derived_from_receiver_never_crosses_its_own_source(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        (key,) = graph.results[receiver.id].profile_keys
        patch = Feature.create('Patch of the very sketch being moved', PATCH_KIND, {'profile_key': key}, receiver.id)
        graph = graph.inserting(len(graph.features), [patch])
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_later_surfaces(
            graph, receiver.id, visible_ids=[patch.id], allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'All inputs of the later surface'):
            redefine_sketch_plane_from_later_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_dialog_review_reorders_nothing_before_accept_and_removes_preview_on_cancel(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, farther = append_patch(graph, receiver, tilted=True)
        baseline = graph.to_data()
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, preview=seen.append,
                                           visible_surface_ids=(patch.id, farther.id))
        self.addCleanup(dialog.deleteLater)
        self.assertIn(f'surface:{patch.id}', dialog.later_surface_choices)
        dialog.use_later_surface.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        selected = dialog.plane.findData(f'surface:{patch.id}')
        self.assertGreaterEqual(selected, 0)
        self.assertEqual(dialog.plane.findData(f'surface:{farther.id}'), -1)
        dialog.plane.setCurrentIndex(selected)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertAlmostEqual(dialog.plan.tilt, 45.)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)

    def test_lost_pair_cannot_use_a_visible_adjacent_patch_to_bypass_relink(self):
        graph, _, second, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, _ = append_patch(graph, receiver)
        feature = graph.feature_step(second.id)
        graph.edit(second.id, parameters={
            **feature.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]},
        })
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 2)
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_later_surfaces(
            graph, receiver.id, visible_ids=[patch.id], allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_later_surface(graph, receiver.id, patch.id, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
