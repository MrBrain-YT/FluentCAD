"""Redefining the receiving plane must not move projected world-space points."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_native_closest import PLANAR_NATIVE_CLOSEST_REGION
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_native_vertex_geometry_direction import project as vertex_project, scene
from test_planar_native_ray_links import project as point_project
from test_planar_point_geometry_guide import guide_ref


def mixed_scene():
    graph, receiver, support, vertex, guide, _ = scene()
    datum = next(item for item in graph.features if item.name == 'Опорная точка')
    named = next(item for item in graph.features if item.name == 'Named points')
    parallel = Feature.create('Плоскость приёмника выше', 'datum_plane', {'origin': [0., 0., 7.]})
    angled = Feature.create('Наклонная плоскость приёмника', 'datum_plane', {
        'origin': [1., -2., 5.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    later = Feature.create('После приёмника', 'datum_plane', {'origin': [0., 0., -5.]})
    where = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(where, [parallel, angled])
    graph = graph.inserting(len(graph.features), [later])
    ref, _ = guide_ref(graph, guide, 'model_face')
    records = [point_project(graph, datum, support, None),
               point_project(graph, named, support, (0., .25, -1.)),
               vertex_project(graph, vertex, support, ref)]
    graph.edit(receiver.id, parameters={'points': {'center': [1., 2.]},
                                       'entities': [{'type': 'circle', 'center': 'center', 'radius': .6}],
                                       'links': [item for item, _ in records]})
    points = tuple(geometry.points[0] for _, geometry in records)
    return graph, receiver, support, vertex, guide, parallel, angled, later, points


class RedefineMixedPlanarProjectionTest(TestCase):
    def assert_points(self, actual, expected):
        for point, witness in zip(actual, expected, strict=True):
            self.assertLess((cad.Vector(point)-cad.Vector(witness)).length, 2.e-8)

    def test_mixed_trim_points_stay_world_fixed_across_two_redefinitions_and_reopen(self):
        graph, receiver, support, vertex, guide, parallel, angled, later, points = mixed_scene()
        authored = graph.results[receiver.id]
        feature = graph.feature_step(receiver.id)
        records = feature.parameters['links']
        self.assertIn(PLANAR_NATIVE_CLOSEST_REGION, records[0])
        self.assertTrue(all(PLANAR_NATIVE_RAY_REGION in record for record in records[1:]))
        self.assert_points(authored.linked_points, points)
        identifiers = tuple(link['id'] for link in records)
        dependencies = set(feature_dependencies(feature)) - {feature.input_id}
        self.assertTrue({support.id, vertex.id, guide.id} <= dependencies)
        before = graph.to_data()
        eligible = {choice.identifier for choice in compatible_redefine_planes(graph, receiver.id, allow_reorient=True)}
        self.assertTrue({parallel.id, angled.id} <= eligible)
        self.assertNotIn(later.id, eligible)
        first = redefine_sketch_plane(graph, receiver.id, parallel.id, allow_reorient=True)
        second = redefine_sketch_plane(first.graph, receiver.id, angled.id, allow_reorient=True)
        for plan, plane in ((first, parallel), (second, angled)):
            result = plan.graph.results[receiver.id]
            self.assert_points(result.linked_points, points)
            self.assertEqual(plan.fixed_planar_projection_points, identifiers)
            self.assertFalse(plan.reprojected_links)
            self.assertEqual(result.profile_keys, authored.profile_keys)
            self.assertAlmostEqual(result.profiles[0].area, pi*.36, places=8)
            self.assertGreater((result.profiles[0].center()-authored.profiles[0].center()).length, 1.)
            final = plan.graph.feature_step(receiver.id)
            self.assertEqual(set(feature_dependencies(final)), dependencies | {plane.id})
            self.assertEqual(final.parameters['links'], records)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Мировые точки на обрезанных гранях.fcad'
            save_snapshot(path, second.graph.latest_solid, [], [], feature_graph=second.graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(second.graph.to_data(), restored.to_data())
            self.assert_points(restored.results[receiver.id].linked_points, points)
        self.assertEqual(graph.to_data(), before)

    def test_lost_guide_is_not_frozen_by_redefine_and_reappearing_guide_rebuilds(self):
        graph, receiver, _, _, guide, parallel, angled, _, points = mixed_scene()
        first = redefine_sketch_plane(graph, receiver.id, parallel.id, allow_reorient=True).graph
        first.edit(guide.id, parameters={'translation': [14., 6., 0.], 'rotation': [180., 0., 0.]})
        row, = lost_projections(first, receiver.id)
        self.assertEqual(row.missing_direction[0], guide.id)
        self.assert_points(first.results[receiver.id].linked_points, points)
        before_failure = first.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live planar-face point projection'):
            redefine_sketch_plane(first, receiver.id, angled.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(first.to_data(), before_failure)
        first.edit(guide.id, parameters=guide.parameters)
        self.assertFalse(lost_projections(first, receiver.id))
        restored = redefine_sketch_plane(first, receiver.id, angled.id, allow_reorient=True)
        self.assert_points(restored.graph.results[receiver.id].linked_points, points)
