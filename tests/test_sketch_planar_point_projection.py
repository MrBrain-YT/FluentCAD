"""Finite nearest-point projection retains one exact model-space vertex."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from test_sketch_polygon_closest import HOLE, OUTER, polygon
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_point_projection, same_surface_projection,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_point_projection import (
    PLANAR_POINT_CLOSEST_ARCHIVE, closest_planar_point, named_planar_source_point,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND


def design():
    plane = Feature.create('Support', 'datum_plane', {})
    contour = {f'p{i}': list(point) for i, point in enumerate((*OUTER, *HOLE))}
    boundary = Feature.create('Profile with opening', 'planar_sketch', {
        'points': contour,
        'entities': [{'type': 'line', 'points': [f'p{i}' for i in loop]}
                     for loop in ((0, 1, 2, 3, 0), (4, 5, 6, 7, 4))],
    }, plane.id)
    base = FeatureGraph([plane, boundary])
    surface = Feature.create('Patch', PATCH_KIND, {
        'profile_key': base.results[boundary.id].profile_keys[0],
    }, boundary.id)
    raised = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 3.8]})
    sketch = Feature.create('Named points', 'planar_sketch', {
        'points': {'mark': [4.3, 5.], 'alternate': [10., 3.], 'a': [9., 7.], 'b': [10., 9.]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, raised.id)
    receiver = Feature.create('Receiver', 'planar_sketch', {'entities': []}, raised.id)
    graph = base.inserting(2, [surface, raised, sketch, receiver])
    return graph, surface, sketch, receiver


def project(graph, surface, sketch, key='mark'):
    return make_planar_point_projection(sketch.id, graph.results[sketch.id], key, surface.id,
                                        graph.results[surface.id], 0, graph.body_names.get(surface.id))


class NamedPlanarClosestPointTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual-cad.Vector(expected)).length, 2.e-8)

    def test_native_minimum_for_interior_rim_corner_and_boundary_in_rigid_pose(self):
        face = polygon(OUTER, (HOLE,))
        pose = cad.Pos(7., -18., 2.) * cad.Rot(-13., 41., 12.)
        local = cad.Plane(pose)
        moved = face.moved(pose)
        cases = (((1., 1., 3.8), (1., 1., 0.)), ((4.3, 5., 3.8), (4., 5., 0.)),
                 ((16., 15., -3.8), (12., 10., 0.)), ((4., 5., 0.), (4., 5., 0.)))
        for raw, expected in cases:
            for current, frame in ((face, cad.Plane.XY), (moved, local)):
                with self.subTest(raw=raw, frame=frame):
                    source = frame.from_local_coords(raw)
                    point = closest_planar_point(source, current)
                    self.assert_point(point, frame.from_local_coords(expected))
                    self.assertAlmostEqual(current.distance_to(cad.Vertex(*source)), (point-source).length, places=7)
                    self.assertLess(current.distance_to(cad.Vertex(*point)), 1.e-8)

    def test_two_different_feet_and_curved_trim_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'more than one nearest point'):
            closest_planar_point(cad.Vector(6., 5., 3.8), polygon(OUTER, (HOLE,)))
        with self.assertRaisesRegex(ValueError, 'straight-edged planar region'):
            closest_planar_point(cad.Vector(3., 0., 3.), cad.Face(cad.Wire.make_circle(2.)))

    def test_only_standalone_named_source_references_and_different_points_are_distinct(self):
        graph, surface, source, _ = design()
        for key in ('a', 'b', 'missing', '@virtual', ' ', 'x'*129):
            self.assertIsNone(named_planar_source_point(graph.results[source.id], key))
            with self.assertRaises(ValueError):
                project(graph, surface, source, key)
        link, geometry = project(graph, surface, source)
        self.assertTrue(geometry.spatial)
        self.assertFalse(geometry.edges)
        self.assert_point(geometry.points[0], (4., 5., 0.))
        other, _ = project(graph, surface, source, 'alternate')
        self.assertFalse(same_surface_projection(link, other))
        self.assertTrue(same_surface_projection(link, project(graph, surface, source)[0]))
        for edited in ({'vector': [0., 0., 1.]}, {'curve': 'mark'}, {'operation': 'project'},
                       {'kind': 'sketch_curve'}, {'source_id': surface.id}):
            with self.subTest(edited=edited), self.assertRaises(ValueError):
                validate_sketch_links([{**link, **edited}])

    def test_dependency_replay_recovers_from_tie_and_can_freeze_last_world_point(self):
        graph, surface, source, receiver = design()
        link, _ = project(graph, surface, source)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({source.id, surface.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        self.assertFalse(graph.results[receiver.id].linked_edges)
        self.assertFalse(graph.results[receiver.id].profiles)
        points = source.parameters['points']
        graph.edit(source.id, parameters={**source.parameters, 'points': {**points, 'mark': [10., 4.]}})
        self.assert_point(graph.results[receiver.id].linked_points[0], (10., 4., 0.))
        graph.edit(source.id, parameters={**source.parameters, 'points': {**points, 'mark': [6., 5.]}})
        self.assert_point(graph.results[receiver.id].linked_points[0], (10., 4., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertTrue(row.can_break)
        self.assertTrue(row.can_relink)
        self.assertFalse(row.can_group_relink)
        detached = detach_sketch_links(graph, receiver.id, (link['id'],))
        self.assertFalse(detached.results[receiver.id].linked_points)
        self.assert_point(detached.results[receiver.id].detached_points[0], (10., 4., 0.))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'more than one nearest point'):
            project(graph, surface, source)
        for altered in ({k: v for k, v in points.items() if k != 'mark'}, points):
            graph.edit(source.id, parameters={**source.parameters, 'points': altered})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 5., 0.))

    def test_archive_version_refuses_downgrade_and_replays_true_model_point(self):
        graph, surface, source, receiver = design()
        link, _ = project(graph, surface, source)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work, name) for name in ('point.fcad', 'old.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_point(opened.results[receiver.id].linked_points[0], (4., 5., 0.))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_POINT_CLOSEST_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
