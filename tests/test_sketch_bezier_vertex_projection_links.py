"""A stable solid vertex can project to either certified native Bézier family."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_round_vertex_projection, rebuild_surface_projection,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_round_vertex_projection import (
    BEZIER_VERTEX_CLOSEST, BEZIER_VERTEX_CLOSEST_ARCHIVE, ROUND_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY,
    round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_bezier_point_projection_links import native_point
from test_rectangular_bezier_point_links import design as point_design, edge_source, top_cap


def vertex_source(name, position):
    block = cad.Solid.make_box(.72, .69, .63, cad.Plane(origin=position))
    return Feature.create(name, 'frozen_body', {'brep': encode_body(block)})


def design():
    graph, whole, _, _, _, receiver, trim, alternate = point_design()
    location = edge_source(.19, .53)
    original = vertex_source('Вершина у края грани', location)
    duplicate = vertex_source('Другая вершина в той же точке', location)
    placed = Feature.create('Подвижная вершина', 'move', {'translation': [0., 0., 0.]}, original.id)
    target = Feature.create('Подвижная обрезанная грань', 'move', {'translation': [0., 0., 0.]}, trim.id)
    target_copy = Feature.create('Подвижная цель для смены детали', 'move', {'translation': [0., 0., 0.]}, trim.id)
    graph = graph.inserting(len(graph.features)-1, [original, duplicate, placed, target, target_copy])
    return graph, whole, trim, alternate, original, duplicate, placed, target, target_copy, receiver, location


def vertex_index(graph, feature, position):
    index, = [i for i, vertex in enumerate(graph.results[feature.id].vertices())
              if (vertex.center()-position).length < 1.e-7]
    return index


def project(graph, source, target, position, family, *, link_id=None):
    idx = 0 if family == 'bezier-whole' else top_cap(graph, target)
    return make_round_vertex_projection(
        source.id, graph.results[source.id], graph.body_names[source.id], vertex_index(graph, source, position),
        target.id, graph.results[target.id], idx, graph.body_names.get(target.id), family=family, link_id=link_id)


class BezierVertexLinksTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length, 2.e-8)

    def test_move_rebuilds_stable_native_trim_and_keeps_distinct_whole_face_projection(self):
        graph, whole, _, _, _, _, source, target, _, receiver, position = design()
        partial, on_trim = project(graph, source, target, position, 'bezier-subtrim')
        full, on_full = project(graph, source, whole, position, 'bezier-whole')
        self.assertEqual(partial['direction_mode'], BEZIER_VERTEX_CLOSEST)
        self.assertEqual(full['direction_mode'], BEZIER_VERTEX_CLOSEST)
        self.assertNotEqual(partial[ROUND_VERTEX_FAMILY], full[ROUND_VERTEX_FAMILY])
        self.assertEqual(partial['source_vertex'], full['source_vertex'])
        self.assertTrue(partial['source_vertex']['body_frame'])
        self.assertTrue(partial['target_face']['body_frame'])
        self.assert_point(on_trim.points[0], native_point(.19, .53)[0])
        self.assertGreater((on_trim.points[0]-on_full.points[0]).length, .5)
        self.assertEqual(round_vertex_family_for_face(graph.results[whole.id].face), 'bezier-whole')
        self.assertEqual(round_vertex_family_for_face(graph.results[target.id].faces()[top_cap(graph, target)]),
                         'bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [partial, full]})
        self.assertTrue({whole.id, source.id, target.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        next_v = .65
        graph.edit(source.id, parameters={'translation': list(edge_source(.19, next_v)-position)})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.19, next_v)[0])
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['source_vertex'], partial['source_vertex'])

    def test_old_mode_wrong_face_and_vector_are_refused_instead_of_silent_fallback(self):
        graph, whole, _, _, _, _, source, target, _, _, position = design()
        trimmed, _ = project(graph, source, target, position, 'bezier-subtrim')
        full, _ = project(graph, source, whole, position, 'bezier-whole')
        with self.assertRaisesRegex(ValueError, 'does not match the saved surface family'):
            validate_surface_projection({**trimmed, 'direction_mode': ROUND_VERTEX_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'does not match the saved surface family'):
            validate_surface_projection({**trimmed, ROUND_VERTEX_FAMILY: 'cylinder'})
        with self.assertRaisesRegex(ValueError, 'Unexpected fields'):
            validate_surface_projection({**trimmed, 'vector': [0, 0, -1]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'proper nonrational Bézier subtrim'):
            rebuild_surface_projection({**trimmed, 'target_face': full['target_face']}, graph.results[source.id],
                                       graph.results[whole.id], graph.body_names.get(whole.id),
                                       source_names=graph.body_names[source.id])

    def test_source_repair_keeps_original_trimmed_face_even_with_an_identical_candidate(self):
        graph, _, _, alternate, _, duplicate, source, target, _, receiver, position = design()
        link, _ = project(graph, source, target, position, 'bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, input_id=duplicate.id)
        self.assertNotEqual(graph.body_names[source.id][0], link['source_vertex']['body_id'])
        role, old = lost_vertex_projection_repair(graph, receiver.id, link['id'])
        self.assertEqual(role, 'source_vertex')
        self.assertEqual(old['target_face'], link['target_face'])
        self.assert_point(graph.results[receiver.id].linked_points[0], native_point(.19, .53)[0])
        wrong, geom = project(graph, source, alternate, position, 'bezier-subtrim', link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'only the lost vertex'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geom)
        new, geom = project(graph, source, target, position, 'bezier-subtrim', link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], new, geom)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.19, .53)[0])

    def test_target_repair_rejects_whole_face_with_same_geometry_enum(self):
        graph, whole, _, alternate, _, _, source, target, target_copy, receiver, position = design()
        link, _ = project(graph, source, target_copy, position, 'bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(target_copy.id, input_id=alternate.id)
        role, old = lost_vertex_projection_repair(graph, receiver.id, link['id'])
        self.assertEqual(role, 'target_face')
        self.assertEqual(old['source_vertex'], link['source_vertex'])
        full, geom = project(graph, source, whole, position, 'bezier-whole', link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'original round vertex face family'):
            relink_lost_projection(graph, receiver.id, link['id'], full, geom)
        replacement, preview = project(graph, source, target, position, 'bezier-subtrim', link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], native_point(.19, .53)[0])

    def test_v778_reopens_both_explicit_families_and_old_archive_cannot_silently_load(self):
        graph, whole, _, _, _, _, source, target, _, receiver, position = design()
        trimmed, on_trim = project(graph, source, target, position, 'bezier-subtrim')
        full, on_full = project(graph, source, whole, position, 'bezier-whole')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [trimmed, full]})
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Exact vertex.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            for found, preview in zip(opened.results[receiver.id].linked_points, (on_trim, on_full), strict=True):
                self.assert_point(found, preview.points[0])
            self.assertFalse(lost_projections(opened, receiver.id))
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    content = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(content)
                        self.assertEqual(manifest['version'], BEZIER_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version'] -= 1
                        content = json.dumps(manifest)
                    writer.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)
