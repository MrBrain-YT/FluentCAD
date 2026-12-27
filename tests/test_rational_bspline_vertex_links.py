"""An exact solid vertex retains the selected weighted B-spline boundary family."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_round_vertex_projection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_round_vertex_projection import (
    RATIONAL_BEZIER_VERTEX_CLOSEST, RATIONAL_BSPLINE_VERTEX_CLOSEST, RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    ROUND_VERTEX_FAMILY,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_rational_bspline_point_links import design as point_design, top
from test_sketch_bezier_vertex_projection_links import vertex_index, vertex_source
from test_sketch_rational_bspline_point_projection import normal_query


def design():
    graph, surface, _, _, _, _, receiver, full, cut, plain, _, _ = point_design()
    _, position = normal_query(surface, (2.07, .5), .43)
    raw = vertex_source('Тело с исходной вершиной', position)
    source = Feature.create('Перемещение вершины', 'move', {'translation': [0., 0., 0.]}, raw.id)
    target = Feature.create('Перемещение обрезанной грани B-сплайна', 'move',
                            {'translation': [0., 0., 0.]}, cut.id)
    graph = graph.inserting(len(graph.features)-1, [raw, source, target])
    return graph, surface, source, target, receiver, full, cut, plain, position


def project(graph, source, target, position, family):
    return make_round_vertex_projection(
        source.id, graph.results[source.id], graph.body_names[source.id], vertex_index(graph, source, position),
        target.id, graph.results[target.id], top(graph, target), graph.body_names[target.id], family=family)


class RationalBSplineVertexLinksTest(TestCase):
    def assert_world(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 2.e-8)

    def test_one_vertex_replays_two_distinct_regions_and_rejects_wrong_recipe(self):
        graph, surface, source, target, receiver, full, _, plain, position = design()
        whole, a = project(graph, source, full, position, 'rational-bspline-whole')
        trimmed, b = project(graph, source, target, position, 'rational-bspline-subtrim')
        self.assertEqual(whole['source_vertex'], trimmed['source_vertex'])
        self.assertEqual(whole['direction_mode'], RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(trimmed['direction_mode'], RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertNotEqual(whole[ROUND_VERTEX_FAMILY], trimmed[ROUND_VERTEX_FAMILY])
        self.assertGreater((a.points[0]-b.points[0]).length, .15)
        with self.assertRaisesRegex(ValueError, 'saved surface family'):
            validate_surface_projection({**trimmed, 'direction_mode': RATIONAL_BEZIER_VERTEX_CLOSEST})
        with self.assertRaisesRegex(ValueError, 'complete clamped'):
            project(graph, source, plain, position, 'rational-bspline-whole')
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'proper weighted B-spline subtrim'):
            rebuild_surface_projection({**trimmed, 'target_face': whole['target_face']}, graph.results[source.id],
                                       graph.results[full.id], graph.body_names[full.id],
                                       source_names=graph.body_names[source.id])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [trimmed, whole]})
        foot, query = normal_query(surface, (4.4, 1.2), .43)
        graph.edit(source.id, parameters={'translation': list(query-position)})
        self.assertFalse(lost_projections(graph, receiver.id))
        for result in graph.results[receiver.id].linked_points:
            self.assert_world(result, foot)
        for saved, earlier in zip(graph.feature_step(receiver.id).parameters['links'], (trimmed, whole), strict=True):
            self.assertEqual(saved['source_vertex'], earlier['source_vertex'])
            self.assertEqual(saved['target_face'], earlier['target_face'])

    def test_mixed_archive_keeps_both_explicit_families_and_requires_v786(self):
        graph, _, source, target, receiver, full, _, _, position = design()
        links = [project(graph, source, target, position, 'rational-bspline-subtrim')[0],
                 project(graph, source, full, position, 'rational-bspline-whole')[0]]
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        with TemporaryDirectory() as directory:
            path, wrong = (Path(directory)/name for name in ('Вершина и две грани.fcad', 'Не v785.fcad'))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(), graph.to_data())
            self.assertFalse(lost_projections(restored, receiver.id))
            with ZipFile(path) as src, ZipFile(wrong, 'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version'] = 785
                        data = json.dumps(manifest)
                    dst.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(wrong)

    def test_russian_lost_face_repair_locks_vertex_and_refuses_whole_spline(self):
        graph, _, source, target, receiver, full, cut, plain, position = design()
        original, previous = project(graph, source, target, position, 'rational-bspline-subtrim')
        graph.edit(receiver.id, parameters={'entities': [], 'links': [original]})
        graph.edit(target.id, input_id=full.id)
        self.assertTrue(lost_projections(graph, receiver.id))
        baseline = graph.to_data()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertIsNone(panel.direction)
        for wrong in (full, plain, target):
            self.assertEqual(panel.target.findData(wrong.id), -1)
        panel.target.setCurrentIndex(panel.target.findData(cut.id))
        panel.face.setCurrentIndex(panel.face.findData(top(graph, cut)))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Обрезанная рациональная грань B-сплайна', panel.face.currentText())
        self.assertIn('Новая точка:', panel.message.text())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        fixed = manager.history_edit_graph
        (saved,) = fixed.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['source_vertex'], original['source_vertex'])
        self.assertEqual(saved['direction_mode'], RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(saved['id'], original['id'])
        self.assertEqual(saved['target_face']['feature_id'], cut.id)
        self.assertFalse(lost_projections(fixed, receiver.id))
        self.assert_world(fixed.results[receiver.id].linked_points[0], previous.points[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
