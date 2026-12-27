"""Exact solid vertex to full/trimmed weighted Bézier, with sealed replay modes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_round_vertex_projection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_round_vertex_projection import (
    BEZIER_VERTEX_CLOSEST, RATIONAL_BEZIER_VERTEX_CLOSEST, RATIONAL_BEZIER_VERTEX_CLOSEST_ARCHIVE,
    ROUND_VERTEX_FAMILY, round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rational_bezier_point_links import design as point_design, normal_source
from test_rectangular_bezier_point_links import top_cap
from test_sketch_bezier_vertex_projection_links import vertex_index, vertex_source


def design():
    graph, old, _, _, _, receiver, full, trim, alternate, _ = point_design()
    expected, position = normal_source((.19, .53), exterior=True)
    stock = vertex_source('Точная вершина у обрезки', position)
    duplicate = vertex_source('Другая деталь с такой же вершиной', position)
    source = Feature.create('Перемещение вершины', 'move', {'translation': [0., 0., 0.]}, stock.id)
    target = Feature.create('Перемещение обрезки', 'move', {'translation': [0., 0., 0.]}, trim.id)
    graph = graph.inserting(len(graph.features)-1, [stock, duplicate, source, target])
    return graph, old, source, duplicate, target, full, alternate, receiver, position, expected


def vertex_project(graph, source, target, position, family, **settings):
    shape = graph.results[target.id]
    face = 0 if family == 'bezier-whole' else top_cap(graph, target)
    return make_round_vertex_projection(
        source.id, graph.results[source.id], graph.body_names[source.id], vertex_index(graph, source, position),
        target.id, shape, face, graph.body_names.get(target.id), family=family, **settings)


class RationalBezierVertexLinksTest(TestCase):
    def assert_point(self, first, second):
        self.assertLess((cad.Vector(first)-cad.Vector(second)).length, 2.e-8)

    def test_same_vertex_keeps_two_distinct_weighted_recipes_after_source_motion(self):
        graph, _, source, _, target, full, _, receiver, position, expected = design()
        trim, boundary = vertex_project(graph, source, target, position, 'rational-bezier-subtrim')
        whole, full_position = vertex_project(graph, source, full, position, 'rational-bezier-whole')
        self.assertEqual(trim['direction_mode'], RATIONAL_BEZIER_VERTEX_CLOSEST)
        self.assertEqual(whole['direction_mode'], RATIONAL_BEZIER_VERTEX_CLOSEST)
        self.assertEqual(trim['source_vertex'], whole['source_vertex'])
        self.assertTrue(trim['source_vertex']['body_frame'])
        self.assertNotEqual(trim[ROUND_VERTEX_FAMILY], whole[ROUND_VERTEX_FAMILY])
        self.assert_point(boundary.points[0], expected)
        self.assertGreater((boundary.points[0]-full_position.points[0]).length, .5)
        for body, family in ((target, 'rational-bezier-subtrim'), (full, 'rational-bezier-whole')):
            face = graph.results[body.id].faces()[top_cap(graph, body)]
            self.assertEqual(round_vertex_family_for_face(face), family)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [trim, whole]})
        self.assertTrue({source.id, target.id, full.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        updated, query = normal_source((.19, .65), exterior=True)
        graph.edit(source.id, parameters={'translation': list(query-position)})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], updated)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['source_vertex'], trim['source_vertex'])

    def test_weighted_vertex_link_refuses_legacy_mode_and_an_exact_polynomial_face(self):
        graph, old, source, _, target, _, _, _, position, _ = design()
        weighted, _ = vertex_project(graph, source, target, position, 'rational-bezier-subtrim')
        polynomial, _ = vertex_project(graph, source, old, position, 'bezier-whole')
        with self.assertRaisesRegex(ValueError, 'saved surface family'):
            validate_surface_projection({**weighted, 'direction_mode': BEZIER_VERTEX_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'Unexpected fields'):
            validate_surface_projection({**weighted, 'vector': [0, 0, -1]})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'proper positive-weight'):
            rebuild_surface_projection({**weighted, 'target_face': polynomial['target_face']},
                                       graph.results[source.id], graph.results[old.id], graph.body_names.get(old.id),
                                       source_names=graph.body_names[source.id])

    def test_source_only_repair_revalidates_same_weighted_target_and_leaves_old_graph_unchanged(self):
        graph, _, source, duplicate, target, _, alternate, receiver, position, expected = design()
        link, _ = vertex_project(graph, source, target, position, 'rational-bezier-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(source.id, input_id=duplicate.id)
        role, saved = lost_vertex_projection_repair(graph, receiver.id, link['id'])
        self.assertEqual(role, 'source_vertex')
        self.assertEqual(saved['target_face'], link['target_face'])
        self.assert_point(graph.results[receiver.id].linked_points[0], expected)
        baseline = graph.to_data()
        wrong, geometry = vertex_project(graph, source, alternate, position, 'rational-bezier-subtrim', link_id=link['id'])
        with self.assertRaisesRegex(ValueError, 'only the lost vertex'):
            relink_lost_projection(graph, receiver.id, link['id'], wrong, geometry)
        replacement, preview = vertex_project(graph, source, target, position, 'rational-bezier-subtrim', link_id=link['id'])
        fixed = relink_lost_projection(graph, receiver.id, link['id'], replacement, preview)
        self.assertEqual(graph.to_data(), baseline)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_point(fixed.results[receiver.id].linked_points[0], expected)

    def test_v783_mixed_vertex_archive_keeps_exact_families_and_rejects_downgrade(self):
        graph, old, source, _, target, full, _, receiver, position, _ = design()
        links = [vertex_project(graph, source, body, position, family)[0] for body, family in (
            (old, 'bezier-whole'), (target, 'rational-bezier-subtrim'), (full, 'rational-bezier-whole'))]
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        with TemporaryDirectory() as directory:
            saved, old_version = (Path(directory)/name for name in ('Смешанные вершины.fcad', 'Не v782.fcad'))
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(saved, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
            self.assertFalse(lost_projections(restored, receiver.id))
            self.assertEqual(len(restored.results[receiver.id].linked_points), 3)
            with ZipFile(saved) as reader, ZipFile(old_version, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], RATIONAL_BEZIER_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version'] = 782
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old_version)
