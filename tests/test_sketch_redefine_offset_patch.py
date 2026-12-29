"""Move linked sketches onto an exact earlier root Patch offset, not a lookalike face."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_elliptic_spline_inside_rim_links import inside_rim_scene
from test_planar_patch_surface import _brep
from test_sketch_redefine_elliptic_projections import design
import test_sketch_redefine_weighted_sections as weighted


def with_offsets(factory=None, *, distances=(3.25, -1.5, 2.0)):
    graph, receiver, spline, ellipse, level, _tilt, patch, extrude = (
        design(factory) if factory is not None else design())
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    parent = patch
    offsets = []
    for index, distance in enumerate(distances, 1):
        parent = Feature.create(f'Смещение заплатки {index}', 'offset_surface', {'distance': distance}, parent.id)
        offsets.append(parent)
    graph = graph.inserting(position, offsets)
    return graph, receiver, spline, ellipse, level, patch, tuple(offsets), extrude


class RedefineOffsetPatchTest(TestCase):
    assert_stationary = weighted.RedefineWeightedSectionsTest.assert_stationary

    def test_signed_native_offsets_keep_opening_ownership_and_move_the_local_extrusion(self):
        graph, receiver, spline, ellipse, _, patch, offsets, extrude = with_offsets()
        choices = compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=(patch.id, *(item.id for item in offsets)), allow_reorient=True)
        self.assertEqual(tuple(choice.source_id for choice in choices), (patch.id, *(item.id for item in offsets)))
        original = graph.results[receiver.id]
        data = graph.to_data()
        old_stock = graph.results[extrude.id]
        for offset, distance in zip(offsets, (3.25, 1.75, 3.75), strict=True):
            with self.subTest(offset=offset.name):
                host = graph.results[patch.id].face
                normal = host.normal_at()
                target = graph.results[offset.id].face
                self.assertTrue(host.wrapped.IsPartner(target.wrapped))
                self.assertAlmostEqual((target.center() - host.center()).dot(normal), distance, places=8)
                plan = redefine_sketch_plane_from_surface(graph, receiver.id, offset.id, allow_reorient=True)
                altered = plan.graph
                actual = altered.results[receiver.id]
                self.assert_stationary(original, actual)
                self.assertEqual(plan.support_surface.source_id, offset.id)
                self.assertEqual(plan.surface_extrusion_ids, (extrude.id,))
                self.assertEqual(altered.feature_step(receiver.id).parameters['links'],
                                 graph.feature_step(receiver.id).parameters['links'])
                self.assertEqual(altered.body_names[extrude.id], graph.body_names[extrude.id])
                self.assertAlmostEqual(altered.results[extrude.id].volume, old_stock.volume, places=8)
                self.assertGreater((altered.results[extrude.id].center() - old_stock.center()).length, 1.)
                for source in (spline, ellipse, patch, *offsets):
                    self.assertEqual(altered.feature_step(source.id), graph.feature_step(source.id))
                    self.assertIs(altered.results[source.id], graph.results[source.id])
        self.assertEqual(graph.to_data(), data)

    def test_offset_is_associative_after_reopen_and_containing_rim_keeps_both_arcs(self):
        graph, receiver, _, _, _, patch, offsets, extrude = with_offsets(inside_rim_scene, distances=(2.0, -0.5))
        end = offsets[-1]
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, end.id, allow_reorient=True)
        self.assertEqual(len(plan.fixed_live_curves), 2)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Смещённая опора.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assert_stationary(graph.results[receiver.id], reopened.results[receiver.id])
        anchor = reopened.feature_step(reopened.feature_step(receiver.id).input_id)
        self.assertEqual(anchor.input_id, end.id)
        self.assertEqual(anchor.parameters['references'][0]['reference']['feature_id'], end.id)
        source_bytes = _brep(reopened.results[patch.id].face)
        initial = reopened.results[receiver.id]
        old_extrude = reopened.results[extrude.id]
        reopened.edit(offsets[0].id, parameters={'distance': 3.25})
        moved = reopened.results[receiver.id]
        self.assert_stationary(initial, moved)
        self.assertAlmostEqual((moved.plane.origin - initial.plane.origin).dot(initial.plane.z_dir), 1.25, places=8)
        self.assertAlmostEqual((reopened.results[extrude.id].center() - old_extrude.center()).dot(
            initial.plane.z_dir), 1.25, places=8)
        self.assertEqual(_brep(reopened.results[patch.id].face), source_bytes)
        self.assertFalse(reopened.link_issues)

    def test_disallows_late_deep_expression_and_misplaced_native_results(self):
        graph, receiver, _, _, _, patch, offsets, _ = with_offsets(distances=(2., .5, 1.0, 3.0))
        first, second, _third, deep = offsets
        after = Feature.create('Позднее смещение', 'offset_surface', {'distance': 6.}, patch.id)
        graph = graph.inserting(len(graph.features), [after])
        with self.assertRaisesRegex(ValueError, 'before this sketch'):
            redefine_sketch_plane_from_surface(graph, receiver.id, after.id, allow_reorient=True)
        for source in (deep,):
            with self.assertRaisesRegex(ValueError, 'reviewed exact offset'):
                redefine_sketch_plane_from_surface(graph, receiver.id, source.id, allow_reorient=True)
        good = graph.results[first.id]
        graph.results[first.id] = SurfaceBody(good.face.moved(cad.Pos(0., .125, 0.)), good.operation)
        self.assertFalse(compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=(first.id, second.id), allow_reorient=True))
        graph.results[first.id] = good
        graph.edit(first.id, parameters={'distance': '2 + 0.25'})
        self.assertIn(first.id, graph.results)
        self.assertFalse(compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=(first.id, second.id, deep.id), allow_reorient=True))

    def test_lost_opening_blocks_offset_redefinition_without_promoting_cached_edges(self):
        graph, receiver, _, _, _, _, offsets, _ = with_offsets(inside_rim_scene)
        graph.set_parameters({'bore': .2})
        self.assertTrue(graph.link_issues.get(receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 2)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane_from_surface(graph, receiver.id, offsets[-1].id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)


class NativeRedefineOffsetPatchTest(TestCase):
    exercise_patch_review = weighted.NativeRedefineWeightedSectionsTest.exercise_patch_review

    def test_russian_actual_preview_cancel_apply_and_undo_on_offset_surface(self):
        graph, receiver, _, _, _, _, offsets, solid = with_offsets(inside_rim_scene, distances=(2., -0.75))
        self.exercise_patch_review(graph, receiver, offsets[-1], solid)
