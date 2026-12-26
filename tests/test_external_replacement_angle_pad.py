"""Preserve an off-center exact pad on a proved tilted construction plane."""
from math import sqrt
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from test_external_replacement_angle_plane import inclined_plane
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh, independent_suffix, verify_suffix,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


NORMAL = cad.Vector(0, -.5, sqrt(3.) / 2)
WORLD_X = cad.Vector(1, 0, 0)


def tilted_pad(parts, *, extra_angle=0., stale_base=False):
    graph, inserted = prepare_external_insert(FeatureGraph([parts.neighbor]), parts.old,
                                              (10, 30, -4), (30, 0, 0))
    stock_id, _, retained = graph.body_names[inserted]
    move = Feature.create('Shift only unrelated stock', 'move',
                          {'translation': [4., 3., 1.], 'body_targets': [stock_id]}, inserted)
    graph = graph.inserting(len(graph.features), [move])
    shape, names = graph.latest_solid, graph.body_names[move.id]
    body = shape.solids()[names.index(retained)]
    x_edges = [edge for edge in body.edges() if abs(edge.tangent_at(.5).dot(WORLD_X)) > .9999]
    hinge = min(x_edges, key=lambda edge: (edge.center().dot(NORMAL), edge.center().Y, edge.center().Z))
    face = next(face for face in body.faces() if face.normal_at().dot(NORMAL) > .9999)
    edge_index = next(i for i, edge in enumerate(shape.edges()) if edge.is_same(hinge))
    face_index = next(i for i, item in enumerate(shape.faces()) if item.is_same(face))
    edge_ref = make_reference(move.id, shape, 'edge', edge_index, names, body_frame=True)
    axis = Feature.create('Axis along lower member edge', 'datum_axis', {'method': 'axis_from_geometry',
                          'references': [{'kind': 'edge', 'reference': edge_ref}]})
    sign = 1. if hinge.tangent_at(.5).dot(WORLD_X) > 0 else -1.
    plane = inclined_plane(axis, sign * (30. + extra_angle), 13.)
    graph = graph.inserting(len(graph.features), [axis, plane])
    link, _ = make_sketch_link('project', 'face', move.id, shape, face_index, names, graph.results[plane.id])
    sketch = Feature.create('Projected retained 4-by-3 rectangle', 'planar_sketch',
                            {'links': [link], 'entities': []}, plane.id)
    graph = graph.inserting(len(graph.features), [sketch])
    profile, = graph.results[sketch.id].profile_keys
    pad = Feature.create('Separate negative-depth pad', 'extrude', {
        'profile_index': 0, 'profile_key': profile, 'distance': -2.,
        'base_id': inserted if stale_base else move.id, 'operation': 'new_body',
    }, sketch.id)
    graph = graph.inserting(len(graph.features), [pad])
    return graph, inserted, retained, move, axis, plane, sketch, pad, face, hinge


class RetainedAnglePadTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_signed_cap_stations_centroid_and_stock_pose_survive_exact_replacement_and_reload(self):
        before, key, member, move, axis, plane, sketch, pad, face, hinge = tilted_pad(self.parts)
        self.assertAlmostEqual(face.area, 12.)
        self.assertGreater((face.center() - hinge.center()).length, 2.)
        origin = hinge.position_at(0) + NORMAL * 13.
        expected_center = face.center() + NORMAL * ((origin - face.center()).dot(NORMAL) - 1.)
        saved = before.feature_step(key)
        plan = independent_suffix(before, saved, {member})
        self.assertIsNotNone(plan)
        self.assertEqual(plan.angle_planes[0].axis_id, axis.id)
        self.assertEqual(plan.face_pads[0].carrier, plane.id)
        self.assertEqual(plan.face_pads[0].base_id, move.id)
        self.assertEqual(feature_dependencies(pad), {move.id, sketch.id})
        revision = stock.changed_source(self.parts)
        after = prepare_external_replacement(before, key, revision)
        self.assertTrue(verify_suffix(before, after, saved, plan, {member}))
        self.assertEqual(after.features[-5:], before.features[-5:])
        self.assertEqual(len(after.results[sketch.id].linked_edges), 4)
        self.assertEqual(after.body_names[pad.id][-1], before.body_names[pad.id][-1])
        self.assertFalse(after.link_issues)
        self.assertLess((after.results[plane.id].origin - origin).length, 1.e-8)
        solids = after.results[pad.id].solids()
        self.assertEqual(tuple(round(n, 8) for n in solids[0].center()), (54., 3., 1.))
        for earlier, later in zip(after.results[move.id].solids(), solids[:-1], strict=True):
            self.assertTrue(earlier.is_same(later))
        self.assertEqual(_exact_shape_without_display_mesh(solids[-1]),
                         _exact_shape_without_display_mesh(before.results[pad.id].solids()[-1]))
        self.assertAlmostEqual(solids[-1].volume, 24., places=8)
        stations = {(round((f.center() - origin).dot(NORMAL), 8))
                    for f in solids[-1].faces() if abs(f.normal_at().dot(NORMAL)) > .99999}
        self.assertEqual(stations, {0., -2.})
        self.assertLess((solids[-1].center() - expected_center).length, 1.e-8)
        archive = self.parts.directory / 'angle-plane-negative-separate-body.fcad'
        save(archive, after)
        (self.parts.directory / revision.basename).unlink()
        reopened = load_snapshot(archive, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), after.to_data())
        self.assertLess((reopened.results[pad.id].solids()[-1].center() - expected_center).length, 1.e-8)

    def test_skew_datum_and_stale_stock_base_cannot_pass_even_with_closed_profile(self):
        good, _, _, _, _, _, _, expected_pad, _, _ = tilted_pad(self.parts)
        revision = stock.changed_source(self.parts)
        for label, kwargs in (('skew datum', {'extra_angle': 19.}), ('stale base', {'stale_base': True})):
            with self.subTest(label=label):
                graph, key, member, _, _, plane, sketch, pad, face, _ = tilted_pad(self.parts, **kwargs)
                self.assertFalse(graph.link_issues)
                self.assertEqual(len(graph.results[sketch.id].profile_keys), 1)
                self.assertEqual(len(graph.results[pad.id].solids()), 4)
                if label == 'stale base':
                    self.assertLess((good.results[expected_pad.id].solids()[-1].center()
                                     - graph.results[pad.id].solids()[-1].center()).length, 1.e-8)
                    self.assertEqual(tuple(round(n, 8) for n in graph.results[pad.id].solids()[0].center()),
                                     (50., 0., 0.))
                else:
                    self.assertLess(abs(face.normal_at().dot(graph.results[plane.id].z_dir)), .99)
                initial = graph.to_data()
                self.assertIsNone(independent_suffix(graph, graph.feature_step(key), {member}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(graph, key, revision)
                self.assertEqual(graph.to_data(), initial)

    def test_russian_replacement_review_applies_tilted_pad_and_can_undo(self):
        before, key, _, _, _, plane, sketch, pad, _, _ = tilted_pad(self.parts)
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        after = review._check_russian_replacement_review(before, 5, key=key)
        self.assertEqual(after.features[-3:], before.features[-3:])
        self.assertEqual(after.body_names[pad.id][-1], before.body_names[pad.id][-1])
        self.assertAlmostEqual(after.results[pad.id].solids()[-1].volume, 24., places=8)
