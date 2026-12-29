"""Preserve exact spline projections to a stable elliptical cap of a solid."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_redefine_plane import (
    _elliptic_fixed_projection, compatible_redefine_planes, redefine_sketch_plane,
    redefine_sketch_plane_from_surface,
)
from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS, is_elliptic_spline_support
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptic_spline_inside_rim_links import inside_rim_scene
from test_elliptic_spline_multi_rim_links import multi_rim_scene
import test_sketch_redefine_elliptic_projections as prior
import test_sketch_redefine_weighted_sections as weighted


def design(*, top=True, factory=multi_rim_scene):
    graph, receiver, spline, ellipse, level, tilt, patch, consumer = prior.design(factory)
    profile = graph.feature_step(ellipse.id).input_id
    outline = graph.results[profile]
    index = next(i for i, face in enumerate(outline.profiles) if len(face.inner_wires()) == 3)
    support = Feature.create('Экструзия с двумя эллиптическими торцами', 'extrude', {
        'operation': 'new_body', 'distance': 1.4, 'profile_index': index,
        'profile_count': len(outline.profiles), 'profile_key': outline.profile_keys[index],
        'profile_witness': sketch_profile_witness(outline, index),
    }, profile)
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [support])
    solid = graph.results[support.id]
    caps = [(i, face) for i, face in enumerate(projection_support_faces(solid)) if is_elliptic_spline_support(face)]
    caps.sort(key=lambda row: row[1].center().Z)
    assert len(caps) == 2
    face_index, _ = caps[-1 if top else 0]
    sketch = graph.results[spline.id]
    (key, _), = named_surface_projection_curves(sketch)
    link, _ = make_surface_projection(spline.id, sketch, key, support.id, solid,
                                      face_index, graph.body_names[support.id], closest=True)
    params = graph.feature_step(receiver.id).parameters
    graph.edit(receiver.id, parameters={**params, 'links': [link]})
    return graph, receiver, support, level, tilt, patch, consumer, link


class RedefineEllipticSolidFacesTest(TestCase):
    assert_stationary = weighted.RedefineWeightedSectionsTest.assert_stationary

    def test_exact_body_local_cap_is_kept_for_both_elevations(self):
        for top in (False, True):
            graph, receiver, support, datum, tilt, _, consumer, link = design(top=top)
            ref = link['target_face']
            self.assertEqual((ref['version'], ref['body_frame'], ref['track_survivors']), (3, True, False))
            self.assertEqual(ref['body_id'], f'body:{support.id}')
            self.assertEqual(len(graph.results[support.id].solids()), 1)
            self.assertTrue(_elliptic_fixed_projection(link))
            original = graph.results[receiver.id]
            self.assertTrue(all(abs(edge.position_at(.5).Z - (1.4 if top else 0.)) < 2.e-7
                                for _, edge in original.linked_edges))
            choices = compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
            self.assertTrue({datum.id, tilt.id} <= {option.identifier for option in choices})
            before = graph.to_data()
            for target in (datum, tilt):
                with self.subTest(top=top, target=target.name):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    self.assert_stationary(original, plan.graph.results[receiver.id])
                    self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                    self.assertEqual(plan.graph.body_names[consumer.id], graph.body_names[consumer.id])
                    self.assertAlmostEqual(plan.graph.results[consumer.id].volume, graph.results[consumer.id].volume, places=8)
                    self.assertTrue(graph.results[support.id].is_same(plan.graph.results[support.id]))
            self.assertEqual(graph.to_data(), before)

    def test_patch_roundtrip_preserves_selected_solid_cap_and_original_hole_witnesses(self):
        graph, receiver, support, _, _, patch, consumer, link = design()
        plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
        self.assertEqual(plan.surface_extrusion_ids, (consumer.id,))
        with TemporaryDirectory() as folder:
            path = Path(folder, 'preserved-solid-cap.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), plan.graph.to_data())
        saved, = loaded.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face'], link['target_face'])
        self.assertEqual(saved[ELLIPTIC_SPLINE_WITNESS]['visits'], [[1, 1, 1], [3, 1, 1]])
        self.assertEqual(loaded.body_names[support.id], (link['target_face']['body_id'],))

    def test_both_containing_rim_caps_stay_at_native_elevation_through_patch_redefine(self):
        for top in (False, True):
            with self.subTest(top=top):
                graph, receiver, support, _, _, patch, consumer, link = design(top=top, factory=inside_rim_scene)
                initial = graph.results[receiver.id]
                plan = redefine_sketch_plane_from_surface(graph, receiver.id, patch.id, allow_reorient=True)
                modified = plan.graph
                self.assert_stationary(initial, modified.results[receiver.id])
                self.assertAlmostEqual(modified.results[consumer.id].volume, graph.results[consumer.id].volume, places=8)
                self.assertTrue(graph.results[support.id].is_same(modified.results[support.id]))
                self.assertEqual(tuple(key for key, _ in initial.linked_edges), plan.fixed_live_curves)
                for _, edge in initial.linked_edges:
                    self.assertAlmostEqual(edge.position_at(.5).Z, 1.4 if top else 0., places=8)
                    self.assertEqual(edge.geom_type.name, 'CIRCLE')
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'containing-rim-solid-cap.fcad')
                    save_snapshot(path, modified.latest_solid, [], [], feature_graph=modified)
                    loaded = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(loaded.to_data(), modified.to_data())
                saved, = loaded.feature_step(receiver.id).parameters['links']
                self.assertEqual(saved['target_face'], link['target_face'])
                self.assertEqual(saved['section_roles'], ['opening:3', 'opening:3'])
                self.assertEqual(saved[ELLIPTIC_SPLINE_WITNESS], link[ELLIPTIC_SPLINE_WITNESS])

    def test_weak_face_records_and_missing_live_body_are_not_allowed(self):
        graph, receiver, _, _, tilt, _, _, link = design()
        for key, value in [('track_survivors', True), ('version', 2), ('body_frame', False), ('body_id', None)]:
            with self.subTest(key=key):
                weakened = deepcopy(link)
                weakened['target_face'][key] = value
                self.assertFalse(_elliptic_fixed_projection(weakened))
        graph.set_parameters({'bore': .45})
        self.assertIn(link['id'], graph.link_issues[receiver.id])
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference|Resolve the lost projections'):
            redefine_sketch_plane(graph, receiver.id, tilt.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), original)


class NativeRedefineEllipticSolidFacesTest(TestCase):
    exercise_patch_review = weighted.NativeRedefineWeightedSectionsTest.exercise_patch_review

    def test_native_application_review_keeps_the_selected_cap(self):
        graph, receiver, _, _, _, patch, consumer, _ = design()
        self.exercise_patch_review(graph, receiver, patch, consumer)
