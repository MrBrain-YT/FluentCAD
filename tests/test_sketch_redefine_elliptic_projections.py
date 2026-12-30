"""An earlier receiver datum may change without moving certified elliptical paths."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.sketch_redefine_plane import (
    compatible_redefine_planes, compatible_redefine_surface_supports, redefine_sketch_plane,
    redefine_sketch_plane_from_surface,
)
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_elliptic_spline_circular_rim_links import rim_scene
from test_elliptic_spline_inside_rim_links import inside_rim_scene
from test_elliptic_spline_knot_rim_links import knot_rim_scene
from test_elliptic_spline_multi_rim_links import multi_rim_scene
from test_elliptic_spline_projection_links import scene
from test_elliptic_spline_shared_endpoint_rim import shared_rim_scene
from test_sketch_independent_surface_projection import projection
import test_sketch_redefine_weighted_sections as weighted


def design(factory=multi_rim_scene):
    graph, original, spline, ellipse = factory()
    level = Feature.create('Новая высота эскиза', 'datum_plane', {'origin': [0., 0., 7.]})
    tilt = Feature.create('Плоскость опорной поверхности', 'datum_plane', {
        'origin': [3., -1., 7.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
    })
    outline = Feature.create('Контур опорной поверхности', 'planar_sketch', {
        'points': {'a': [-4., -4.], 'b': [4., -4.], 'c': [4., 4.], 'd': [-4., 4.]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
    }, tilt.id)
    graph = graph.inserting(len(graph.features), [level, tilt, outline])
    patch = Feature.create('Опорная поверхность эскиза', PATCH_KIND,
                          {'profile_key': graph.results[outline.id].profile_keys[0]}, outline.id)
    graph = graph.inserting(len(graph.features), [patch])
    link, _ = projection(graph, spline, ellipse, closest=True)
    receiving = Feature.create('Эскиз с проекцией на эллипс', 'planar_sketch', {
        'points': {'c': [2., 1.]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': .8}],
        'links': [link],
    }, original.id)
    graph = graph.inserting(len(graph.features), [receiving])
    sketch = graph.results[receiving.id]
    extrude = Feature.create('Местное выдавливание', 'extrude', {
        'distance': 2.8, 'profile_index': 0, 'profile_count': 1, 'profile_key': sketch.profile_keys[0],
        'profile_witness': sketch_profile_witness(sketch, 0),
    }, receiving.id)
    graph = graph.inserting(len(graph.features), [extrude])
    return graph, receiving, spline, ellipse, level, tilt, patch, extrude


class RedefineEllipticProjectionsTest(TestCase):
    assert_stationary = weighted.RedefineWeightedSectionsTest.assert_stationary

    def test_all_reviewed_projectors_keep_independent_world_curve_on_redefined_frame(self):
        for factory in (scene, rim_scene, knot_rim_scene, multi_rim_scene, inside_rim_scene):
            graph, receiver, spline, ellipse, level, tilt, _, extrude = design(factory)
            initial = graph.results[receiver.id]
            before = graph.to_data()
            choices = compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
            self.assertTrue({level.id, tilt.id} <= {choice.identifier for choice in choices})
            for target in (level, tilt):
                with self.subTest(factory=factory.__name__, target=target.name):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    altered = plan.graph
                    result = altered.results[receiver.id]
                    self.assert_stationary(initial, result)
                    self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in initial.linked_edges))
                    self.assertEqual(altered.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                    self.assertEqual(result.profile_keys, initial.profile_keys)
                    self.assertEqual(altered.body_names[extrude.id], graph.body_names[extrude.id])
                    self.assertAlmostEqual(altered.results[extrude.id].volume, graph.results[extrude.id].volume, places=8)
                    self.assertGreater((altered.results[extrude.id].center() - graph.results[extrude.id].center()).length, 1.)
                    for step in (ellipse, spline):
                        self.assertEqual(altered.feature_step(step.id), graph.feature_step(step.id))
            self.assertEqual(graph.to_data(), before)

    def test_earlier_patch_roundtrip_preserves_both_existing_hole_owners_and_rebuild(self):
        graph, receiver, _, _, _, _, patch, extrude = design()
        choice, = compatible_redefine_surface_supports(graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True)
        self.assertEqual(choice.source_id, patch.id)
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertEqual(plan.surface_extrusion_ids, (extrude.id,))
        self.assert_stationary(graph.results[receiver.id], plan.graph.results[receiver.id])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'elliptic-projection-redefined.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        original = reopened.results[receiver.id].linked_edges
        reopened.set_parameters({'bore': 1.7})
        updated = reopened.results[receiver.id].linked_edges
        self.assertFalse(reopened.link_issues)
        self.assertEqual([key for key, _ in updated], [key for key, _ in original])
        self.assertAlmostEqual(updated[1][1].length, original[1][1].length, places=8)
        self.assertNotAlmostEqual(updated[3][1].length, original[3][1].length, places=6)
        link, = reopened.feature_step(receiver.id).parameters['links']
        self.assertEqual(link[ELLIPTIC_SPLINE_WITNESS]['visits'], [[1, 1, 1], [3, 1, 1]])

    def test_containing_hole_after_patch_move_stays_linked_and_lost_link_blocks_new_move(self):
        graph, receiver, _, _, level, _, patch, extrude = design(inside_rim_scene)
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertEqual(plan.surface_extrusion_ids, (extrude.id,))
        self.assertEqual(len(plan.fixed_live_curves), 2)
        self.assert_stationary(graph.results[receiver.id], plan.graph.results[receiver.id])
        graph = plan.graph
        approved, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(approved['section_roles'], ['opening:3', 'opening:3'])
        initial = graph.results[receiver.id]
        local_volume = graph.results[extrude.id].volume
        local_center = tuple(graph.results[extrude.id].center())
        graph.set_parameters({'bore': 1.65})
        moved = graph.results[receiver.id]
        self.assertFalse(graph.link_issues)
        self.assertNotAlmostEqual(initial.linked_edges[0][1].radius, moved.linked_edges[0][1].radius)
        self.assertEqual(tuple(key for key, _ in moved.linked_edges), plan.fixed_live_curves)
        self.assertAlmostEqual(graph.results[extrude.id].volume, local_volume, places=8)
        self.assertEqual(tuple(graph.results[extrude.id].center()), local_center)
        graph.set_parameters({'bore': .2})
        self.assertIn(approved['id'], graph.link_issues[receiver.id])
        self.assert_stationary(moved, graph.results[receiver.id])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, level.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_same_rim_ends_remain_pinned_after_patch_then_datum_and_restore(self):
        graph, receiver, spline, ellipse, level, _, patch, extrude = design(shared_rim_scene)
        initial = graph.results[receiver.id]
        link, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['section_roles'], ['opening:1', 'projected', 'projected', 'opening:1'])
        snapshot = graph.to_data()
        self.assertEqual([choice.source_id for choice in compatible_redefine_surface_supports(
            graph, receiver.id, visible_ids=(patch.id,), allow_reorient=True)], [patch.id])
        first = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        changed = first.graph
        self.assert_stationary(initial, changed.results[receiver.id])
        self.assertEqual(first.surface_extrusion_ids, (extrude.id,))
        self.assertEqual(first.fixed_live_curves, tuple(name for name, _ in initial.linked_edges))
        self.assertEqual(changed.results[receiver.id].profile_keys, initial.profile_keys)
        self.assertEqual(changed.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertGreater((changed.results[extrude.id].center() - graph.results[extrude.id].center()).length, 1.)
        for donor in (spline, ellipse):
            self.assertEqual(changed.feature_step(donor.id), graph.feature_step(donor.id))
        self.assertEqual(graph.to_data(), snapshot)
        with TemporaryDirectory() as work:
            path = Path(work, 'same-rim-plane-change.fcad')
            save_snapshot(path, changed.latest_solid, [], [], feature_graph=changed)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), changed.to_data())
        self.assert_stationary(initial, loaded.results[receiver.id])
        center = tuple(loaded.results[extrude.id].center())
        loaded.set_parameters({'bore': 1.9})
        refreshed = loaded.results[receiver.id]
        self.assertFalse(loaded.link_issues)
        self.assertEqual(tuple(name for name, _ in refreshed.linked_edges), first.fixed_live_curves)
        for i in (0, 3):
            self.assertAlmostEqual(refreshed.linked_edges[i][1].radius, 1.9)
        self.assertEqual(tuple(loaded.results[extrude.id].center()), center)
        loaded.set_parameters({'bore': 1.1})
        self.assertIn(link['id'], loaded.link_issues[receiver.id])
        self.assert_stationary(refreshed, loaded.results[receiver.id])
        before_failed = loaded.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(loaded, receiver.id, level.id, allow_reorient=True)
        self.assertEqual(loaded.to_data(), before_failed)
        loaded.set_parameters({'bore': 1.9})
        second = redefine_sketch_plane(loaded, receiver.id, level.id, allow_reorient=True)
        self.assert_stationary(refreshed, second.graph.results[receiver.id])
        self.assertAlmostEqual(second.graph.results[extrude.id].volume, graph.results[extrude.id].volume, places=8)
        self.assertEqual(second.graph.body_names[extrude.id], graph.body_names[extrude.id])

    def test_broken_hole_owner_and_cached_world_curves_do_not_permit_redefinition(self):
        graph, receiver, _, _, _, tilt, _, _ = design()
        graph.set_parameters({'bore': .5})
        self.assertTrue(graph.link_issues.get(receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges), 5)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, tilt.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)



class NativeRedefineEllipticProjectionsTest(TestCase):
    exercise_patch_review = weighted.NativeRedefineWeightedSectionsTest.exercise_patch_review

    def test_application_preview_keeps_both_elliptical_patch_rims_on_redefine(self):
        graph, receiving, _, _, _, _, patch, solid = design()
        self.exercise_patch_review(graph, receiving, patch, solid)

    def test_application_preview_keeps_the_two_arcs_of_one_containing_opening(self):
        graph, receiving, _, _, _, _, patch, solid = design(inside_rim_scene)
        self.exercise_patch_review(graph, receiving, patch, solid)
