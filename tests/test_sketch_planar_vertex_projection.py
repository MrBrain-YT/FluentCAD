"""Body-local references turn a genuine BREP vertex into an exact projected point."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from test_sketch_planar_point_projection import design
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_vertex_projection, rebuild_surface_projection, same_surface_projection,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST, PLANAR_VERTEX_CLOSEST_ARCHIVE
from UI.model.snapshot import load_snapshot, save_snapshot


def vertex_design():
    graph, surface, _, receiver = design()
    body_params = {'type': 'box', 'dimensions': [2., 2., 2.], 'position': [3.3, 4., 5.]}
    body = Feature.create('Original box', 'primitive', body_params)
    duplicate = Feature.create('Unrelated identical box', 'primitive', body_params)
    moved = Feature.create('Move selected source solid', 'move', {'translation': [0., 0., 0.]}, body.id)
    graph = graph.inserting(len(graph.features) - 1, [body, duplicate, moved])
    return graph, surface, receiver, body, duplicate, moved


def project(graph, source, target, point=(4.3, 5., 6.), face_index=0):
    shape = graph.results[source.id]
    index, = [i for i, v in enumerate(shape.vertices()) if (v.center()-cad.Vector(point)).length < 1.e-7]
    return make_planar_vertex_projection(source.id, shape, graph.body_names[source.id], index,
                                         target.id, graph.results[target.id], face_index, graph.body_names.get(target.id))


class PlanarVertexProjectionTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual-cad.Vector(expected)).length, 2.e-8)

    def test_exact_native_vertex_follows_body_pose_and_keeps_last_point_on_a_tie(self):
        graph, surface, receiver, _, _, source = vertex_design()
        link, geometry = project(graph, source, surface)
        self.assertEqual(link['direction_mode'], PLANAR_VERTEX_CLOSEST)
        self.assertEqual(link['source_vertex']['body_id'], graph.body_names[source.id][0])
        self.assertTrue(link['source_vertex']['body_frame'])
        self.assertFalse(link['source_vertex']['track_survivors'])
        self.assertFalse(geometry.edges)
        self.assertTrue(geometry.spatial)
        self.assert_point(geometry.points[0], (4., 5., 0.))
        other, _ = project(graph, source, surface, (2.3, 3., 6.))
        self.assertFalse(same_surface_projection(link, other))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({source.id, surface.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(source.id, parameters={'translation': [1.7, 0., 0.]})
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertIn('more than one nearest point', row.issue)
        self.assertTrue(row.can_break)
        self.assertFalse(row.can_relink)
        detached = detach_sketch_links(graph, receiver.id, (link['id'],))
        self.assert_point(detached.results[receiver.id].detached_points[0], (4., 5., 0.))
        self.assertFalse(detached.results[receiver.id].linked_points)
        graph.edit(source.id, parameters={'translation': [1., 0., 0.], 'pivot': [3.3, 4., 5.], 'rotation': [0., 0., 90.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (3.3, 5., 0.))
        native = graph.results[surface.id].face
        self.assertAlmostEqual(native.distance_to(cad.Vertex(3.3, 5., 6.)), 6., places=8)

    def test_identical_replacement_body_is_not_a_valid_substitute_and_recovers_original(self):
        graph, surface, receiver, original, duplicate, source = vertex_design()
        link, _ = project(graph, source, surface)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, input_id=duplicate.id)
        self.assertNotEqual(graph.body_names[source.id][0], link['source_vertex']['body_id'])
        row, = lost_projections(graph, receiver.id)
        self.assertIn('missing or ambiguous', row.issue)
        self.assertTrue(row.can_relink)  # Only the surviving face is locked.
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 5., 0.))
        graph.edit(source.id, input_id=original.id)
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (4., 5., 0.))

    def test_same_solid_face_keeps_one_dependency_and_retains_native_body_frame_after_rotation(self):
        graph, _, receiver, _, _, source = vertex_design()
        solid = graph.results[source.id]
        face_index, = [i for i, face in enumerate(solid.faces()) if face.normal_at().Z < -.99]
        link, geometry = project(graph, source, source, face_index=face_index)
        self.assert_point(geometry.points[0], (4.3, 5., 4.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertEqual(set(feature_dependencies(graph.feature_step(receiver.id))), {receiver.input_id, source.id})
        graph.edit(source.id, parameters={'translation': [1., 1., 2.], 'rotation': [0., 0., 90.], 'pivot': [3.3, 4., 5.]})
        self.assertFalse(graph.link_issues)
        self.assert_point(graph.results[receiver.id].linked_points[0], (3.3, 6., 6.))

    def test_archive_version_and_wrong_vertex_references_are_refused(self):
        graph, surface, receiver, _, _, source = vertex_design()
        link, _ = project(graph, source, surface)
        for changes in ({'body_frame': False}, {'track_survivors': True}, {'feature_id': surface.id}, {'local': {}}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'stable solid vertex'):
                validate_sketch_links([{**link, 'source_vertex': {**link['source_vertex'], **changes}}])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'solid vertex'):
            rebuild_surface_projection(link, graph.results[source.id], graph.results[surface.id], None, source_names=None)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work, name) for name in ('Native vertex.fcad', 'old.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(old)
