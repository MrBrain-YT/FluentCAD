"""Advance an earlier-anchored native Patch through only reviewed independent datums."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.exact_affine_sketch_section import EXACT_COMPOSED_SKETCH_SECTION
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_later_surfaces, redefine_sketch_plane_from_later_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE
import test_sketch_redefine_exact_station_pair as exact
from test_sketch_redefine_station_across_datums import frame
import test_sketch_redefine_station_to_patch as patch_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked


def later_patch_across_datums(graph, receiver, *, tilted=False):
    graph, datum, outline, patch, offset = patch_fixture.with_patch(graph, receiver, tilted=tilted)
    graph.set_parameters({**graph.parameters, 'other_height': '17 mm'})
    earlier = [item for item in graph.features if item not in (patch, offset)]
    first = Feature.create('Independent middle plane', 'datum_plane', {'origin': [2., 1., 'other_height']})
    second = Feature.create('Independent tilted middle plane', 'datum_plane', {
        'origin': [0., 5., 13.], 'normal': [1., 0., 1.], 'x_dir': [0., 1., 0.]})
    prepared = FeatureGraph([*earlier, first, second, patch, offset], graph.parameters)
    return prepared, datum, outline, patch, offset, first, second


class RedefineStationPatchAcrossDatumsTest(TestCase):
    def test_move_preserves_patch_native_outline_and_intermediate_frames_after_fcad_roundtrip(self):
        graph, _, _, receiver, _, _ = exact.receive(EXACT_COMPOSED_SKETCH_SECTION)
        graph, base, outline, patch, offset, first, second = later_patch_across_datums(graph, receiver)
        baseline = graph.to_data()
        (offer,) = compatible_redefine_later_surfaces(graph, receiver.id, visible_ids=[patch.id, offset.id])
        self.assertEqual(offer.source_id, patch.id)
        plan = redefine_sketch_plane_from_later_surface(graph, receiver.id, patch.id)
        result = plan.graph
        support = result.feature_step(result.feature_step(receiver.id).input_id)
        self.assertEqual((support.input_id, support.parameters['method']), (patch.id, SURFACE_SKETCH_PLANE))
        self.assertEqual(plan.advanced_surface.affected_ids, (receiver.id, first.id, second.id, patch.id))
        self.assertEqual(plan.advanced_surface.old_position - plan.advanced_surface.new_position, 3)
        self.assertEqual([step.id for step in result.features[-6:]],
                         [patch.id, support.id, receiver.id, first.id, second.id, offset.id])
        self.assertEqual(result.feature_step(outline.id), graph.feature_step(outline.id))
        self.assertEqual(result.feature_step(patch.id), graph.feature_step(patch.id))
        for datum in (first, second):
            self.assertEqual(frame(result, datum), frame(graph, datum))
            self.assertEqual(result.feature_step(datum.id), graph.feature_step(datum.id))
        exact.RedefineExactStationPairTest.assert_same_section(
            self, graph.results[receiver.id], result.results[receiver.id])
        self.assertEqual(graph.to_data(), baseline)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Linked sketch on advanced Patch.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.to_data(), result.to_data())
        restored.edit(base.id, parameters={'origin': [30., 2., 11.]})
        restored.set_parameters({**restored.parameters, 'other_height': '18 mm'})
        self.assertAlmostEqual(restored.results[receiver.id].profiles[0].center().Z
                               - result.results[receiver.id].profiles[0].center().Z, 3., places=8)
        self.assertEqual(frame(restored, first)[0][2], 18.)
        self.assertEqual(frame(restored, second), frame(result, second))
        self.assertFalse(lost_projections(restored, receiver.id))
        exact.RedefineExactStationPairTest.assert_same_section(
            self, result.results[receiver.id], restored.results[receiver.id])

    def test_hidden_suppressed_or_protected_intermediate_and_too_far_are_not_offered(self):
        for scenario in ('hidden', 'blocked', 'grouped', 'too far'):
            graph, _, _, receiver, _, _ = tracked.receive()
            graph, _, _, patch, _, first, second = later_patch_across_datums(graph, receiver)
            protected = (second.id,) if scenario == 'grouped' else ()
            visible = () if scenario == 'hidden' else (patch.id,)
            if scenario == 'blocked':
                graph = graph.with_suppression([first.id], True)
            elif scenario == 'too far':
                i = next(i for i, step in enumerate(graph.features) if step.id == patch.id)
                fillers = [Feature.create(f'Additional datum {j}', 'datum_plane', {'origin': [0., 0., 20. + j]})
                           for j in range(6)]
                graph = graph.inserting(i, fillers)
            current = graph.to_data()
            self.assertEqual(compatible_redefine_later_surfaces(graph, receiver.id, visible_ids=visible,
                                                               protected_ids=protected), ())
            if scenario != 'hidden':
                with self.subTest(scenario=scenario), self.assertRaisesRegex(
                        ValueError, 'Timeline group|only active independent datum planes|eight Timeline steps'):
                    redefine_sketch_plane_from_later_surface(graph, receiver.id, patch.id, protected_ids=protected)
            self.assertEqual(graph.to_data(), current)

    def test_tilted_patch_preview_does_not_change_live_tracked_sources_or_timeline(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _ = tracked.receive()
        graph, _, _, patch, offset, first, second = later_patch_across_datums(graph, receiver, tilted=True)
        baseline = graph.to_data()
        seen = []
        dialog = SketchRedefinePlaneDialog(graph, receiver.id, visible_surface_ids=(patch.id, offset.id), preview=seen.append)
        self.addCleanup(dialog.deleteLater)
        dialog.use_later_surface.setChecked(True)
        dialog.allow_reorient.setChecked(True)
        index = dialog.plane.findData(f'surface:{patch.id}')
        self.assertGreaterEqual(index, 0)
        self.assertEqual(dialog.plane.findData(f'surface:{offset.id}'), -1)
        dialog.plane.setCurrentIndex(index)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertEqual(dialog.plan.advanced_surface.affected_ids, (receiver.id, first.id, second.id, patch.id))
        tracked.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])
        dialog.reject()
        self.assertIsNone(seen[-1])
        self.assertEqual(graph.to_data(), baseline)
