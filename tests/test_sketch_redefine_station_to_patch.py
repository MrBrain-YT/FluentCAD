"""Only an earlier independent planar Patch can drive a reviewed paired receiver."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_AFFINE_SKETCH_SECTION
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SURFACE_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
import test_sketch_redefine_exact_station_pair as exact_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


def with_patch(graph, receiver, *, tilted=False):
    parameters = {'origin': [30., 2., 8.]}
    if tilted:
        parameters.update({'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.]})
    datum = Feature.create('Independent Patch plane', 'datum_plane', parameters)
    outline = Feature.create('Independent rectangular boundary', 'planar_sketch', {
        'points': {'a': [-4., -3.], 'b': [4., -3.], 'c': [4., 3.], 'd': [-4., 3.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, datum.id)
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [datum, outline])
    (key,) = graph.results[outline.id].profile_keys
    patch = Feature.create('Independent native Patch', PATCH_KIND, {'profile_key': key}, outline.id)
    offset = Feature.create('Later derivative of the visible Patch', SURFACE_KIND, {'distance': 2.}, patch.id)
    graph = graph.inserting(position+2, [patch, offset])
    return graph, datum, outline, patch, offset


class RedefineStationToPatchTest(TestCase):
    def test_exact_section_is_stationary_when_patch_drives_the_reopened_sketch(self):
        graph, first, second, receiver, _, _ = exact_fixture.receive(EXACT_AFFINE_SKETCH_SECTION)
        graph, datum, outline, patch, _ = with_patch(graph, receiver)
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_surface_supports(graph, receiver.id, visible_ids=[]), ())
        (option,) = compatible_redefine_surface_supports(graph, receiver.id, visible_ids=[patch.id])
        self.assertEqual(option.source_id, patch.id)
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id)
        candidate = plan.graph
        result = candidate.results[receiver.id]
        self.assertEqual(plan.support_surface, option)
        support = candidate.feature_step(candidate.feature_step(receiver.id).input_id)
        self.assertEqual(support.parameters['method'], SURFACE_SKETCH_PLANE)
        self.assertEqual(feature_dependencies(support), {patch.id})
        self.assertEqual(candidate.feature_step(receiver.id).parameters['links'],
                         graph.feature_step(receiver.id).parameters['links'])
        for source in (first, second, outline):
            self.assertEqual(candidate.feature_step(source.id), graph.feature_step(source.id))
        exact_fixture.RedefineExactStationPairTest.assert_same_section(
            self, graph.results[receiver.id], result)
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as work:
            file = Path(work)/'Exact station on Patch.fcad'
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), candidate.to_data())
        loaded.edit(datum.id, parameters={'origin': [30., 2., 11.]})
        moved = loaded.results[receiver.id]
        self.assertFalse(lost_projections(loaded, receiver.id))
        self.assertAlmostEqual(moved.plane.origin.Z - result.plane.origin.Z, 3., places=8)
        self.assertAlmostEqual(moved.profiles[0].center().Z - result.profiles[0].center().Z, 3., places=8)
        exact_fixture.RedefineExactStationPairTest.assert_same_section(self, result, moved)

    def test_only_visible_independent_earlier_patch_is_offered_for_tracked_branches(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, _, outline, patch, offset = with_patch(graph, receiver, tilted=True)
        later = Feature.create('Later independent Patch', PATCH_KIND, patch.parameters, outline.id)
        graph = graph.inserting(len(graph.features), [later])
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=[patch.id, offset.id, later.id]), ())
        (option,) = compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=[patch.id, offset.id, later.id], allow_reorient=True)
        self.assertEqual(option.source_id, patch.id)
        for bad, reason in ((offset, 'independent planar Patch'), (later, 'before this sketch')):
            with self.subTest(candidate=bad.name), self.assertRaisesRegex(ValueError, reason):
                redefine_sketch_plane_from_surface(graph, receiver.id, bad.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'required rotation'):
            redefine_sketch_plane_from_surface(graph, receiver.id, patch.id)
        candidate = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertAlmostEqual(candidate.tilt, 45.)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], candidate.graph.results[receiver.id])
        self.assertEqual(graph.to_data(), baseline)

    def test_dialog_lists_visible_patch_and_clears_preview_without_changing_links(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, offset = with_patch(graph, receiver)
        baseline = graph.to_data()
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, visible_surface_ids=(patch.id, offset.id),
                                           preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        dialog.use_surface.setChecked(True)
        selection = dialog.plane.findData(f'surface:{patch.id}')
        self.assertGreaterEqual(selection, 0)
        self.assertEqual(dialog.plane.findData(f'surface:{offset.id}'), -1)
        dialog.plane.setCurrentIndex(selection)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIs(seen[-1], dialog.plan)
        self.assertEqual(dialog.plan.support_surface.source_id, patch.id)
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)

    def test_lost_paired_sections_do_not_admit_even_an_independent_visible_patch(self):
        graph, _, second, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, _ = with_patch(graph, receiver)
        feature = graph.feature_step(second.id)
        graph.edit(second.id, parameters={
            **feature.parameters, 'points': {'a': [-1., 7.5], 'b': [1.2, 8.6]},
        })
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        self.assertEqual(compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=[patch.id], allow_reorient=True), ())
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reproject=True)
        self.assertEqual(graph.to_data(), baseline)
