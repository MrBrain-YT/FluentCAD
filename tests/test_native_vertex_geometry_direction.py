"""Guide-driven native solid vertices store both real independent witnesses."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_sketch_directed_point_panel as controls
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_planar_vertex_projection
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import can_repair_projection_directions, lost_projections, repair_projection_directions
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_planar_point_projection import (
    PLANAR_POINT_VECTOR, PLANAR_VERTEX_GEOMETRY_VECTOR, PLANAR_VERTEX_GEOMETRY_VECTOR_ARCHIVE,
)
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide
from UI.model.snapshot import load_snapshot, save_snapshot
from test_native_planar_closest_vertex import fixture
from test_planar_native_ray_links import support_args
from test_planar_point_geometry_guide import guide_ref


def scene():
    graph, receiver, target, _, _, source = fixture()
    guide = next(item for item in graph.features if item.name == 'Положение направляющей')
    candidate = Feature.create('Запасное направляющее тело', 'move', {'translation': [13., 8., 0.]}, guide.input_id)
    position = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(position, [candidate])
    return graph, receiver, target, source, guide, candidate


def pick_vertex(graph, source, point=(-.6, 0., 6.)):
    return next(i for i, vertex in enumerate(graph.results[source.id].vertices())
                if (vertex.center()-cad.Vector(point)).length < 1.e-8)


def project(graph, source, target, reference):
    vector = PointRayGeometryGuide(reference, graph.results, graph.body_names)
    return make_planar_vertex_projection(source.id, graph.results[source.id], graph.body_names[source.id],
                                         pick_vertex(graph, source), *support_args(graph, target), vector=vector)


class NativeVertexGeometryDirectionTest(TestCase):
    def assert_hit(self, point, expected):
        self.assertLess((cad.Vector(point)-cad.Vector(expected)).length, 3.e-8)

    def test_projected_vertex_and_face_normal_follow_separate_body_poses(self):
        graph, receiver, target, source, guide, _ = scene()
        reference, _ = guide_ref(graph, guide, 'model_face')
        link, preview = project(graph, source, target, reference)
        self.assertEqual(link['direction_mode'], PLANAR_VERTEX_GEOMETRY_VECTOR)
        self.assertTrue(link['source_vertex']['body_frame'])
        self.assertTrue(link['direction_reference']['model']['reference']['body_frame'])
        self.assertIn(PLANAR_NATIVE_RAY_REGION, link)
        self.assert_hit(preview.points[0], (-.6, 0., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        self.assertTrue({source.id, target.id, guide.id}.issubset(
            feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(source.id, parameters={'translation': [1.6, 0., 0.]})
        row, = lost_projections(graph, receiver.id)
        self.assertIn('misses the material', row.issue)
        self.assertFalse(row.can_relink)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (-.6, 0., 0.))
        graph.edit(source.id, parameters={'translation': [0., 0., 0.]})
        graph.edit(guide.id, parameters={'translation': [14., 6., 0.], 'rotation': [0., 15., 0.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        expected_x = -.6 - 6.*(2.-3.**.5)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (expected_x, 0., 0.))
        current, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(current['source_vertex'], link['source_vertex'])
        self.assertEqual(current['direction_reference'], reference)
        self.assertNotEqual(current['vector'], link['vector'])

    def test_repair_can_freeze_or_replace_guide_without_reauthoring_vertex_or_cap(self):
        graph, receiver, target, source, guide, candidate = scene()
        original_reference, _ = guide_ref(graph, guide, 'model_face')
        link, _ = project(graph, source, target, original_reference)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(guide.id, parameters={'translation': [14., 6., 0.], 'rotation': [180., 0., 0.]})
        before = graph.to_data()
        rows = lost_projections(graph, receiver.id)
        self.assertTrue(can_repair_projection_directions(rows))
        replacement, _ = guide_ref(graph, candidate, 'model_face')
        for choice in (None, replacement):
            with self.subTest(choice=choice is not None):
                repaired, geometry = repair_projection_directions(graph, receiver.id, (link['id'],), choice)
                final, = repaired.feature_step(receiver.id).parameters['links']
                self.assertEqual(final['direction_mode'], PLANAR_POINT_VECTOR if choice is None
                                 else PLANAR_VERTEX_GEOMETRY_VECTOR)
                self.assertEqual(final.get('direction_reference'), choice)
                for key in ('source_vertex', 'source_id', 'target_face', PLANAR_NATIVE_RAY_REGION):
                    self.assertEqual(final[key], link[key])
                self.assert_hit(geometry[0][1].points[0], (-.6, 0., 0.))
                self.assertEqual(graph.to_data(), before)
        absent = deepcopy(before)
        absent['features'] = [step for step in absent['features'] if step['id'] != source.id]
        simultaneous = FeatureGraph.from_data(absent)
        self.assertFalse(can_repair_projection_directions(lost_projections(simultaneous, receiver.id)))

    def test_independent_guide_required_and_archive_never_accepts_815_as_older_recipe(self):
        graph, receiver, target, source, guide, _ = scene()
        aliased_reference, _ = guide_ref(graph, source, 'model_face')
        with self.assertRaisesRegex(ValueError, 'separate'):
            project(graph, source, target, aliased_reference)
        reference, _ = guide_ref(graph, guide, 'model_face')
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'forward projection ray'):
            project(graph, source, target, {**reference, 'sense': -reference['sense']})
        link, _ = project(graph, source, target, reference)
        with self.assertRaisesRegex(ValueError, 'separate'):
            validate_sketch_links([{**link, 'direction_mode': 'vector_planar_point_geometry'}])
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as directory:
            current, old = (Path(directory) / part for part in ('Вершина и ребро.fcad', 'Версия 814.fcad'))
            save_snapshot(current, graph.latest_solid, [], [], feature_graph=graph)
            model = load_snapshot(current, include_feature_graph=True)[-1]
            self.assertEqual(model.to_data(), graph.to_data())
            with ZipFile(current) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_VERTEX_GEOMETRY_VECTOR_ARCHIVE)
                        manifest['version'] = 814
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_vertex_panel_switches_live_geometry_without_mutating_preview(self):
        graph, receiver, target, source, guide, _ = scene()
        panel, manager = controls.DirectedPointPanelTest.open(self, graph, receiver, vertex=True)
        before = manager.history_edit_graph.to_data()
        controls.DirectedPointPanelTest.choose(self, panel, source, pick_vertex(graph, source), target,
                                               support_args(graph, target)[2])
        widget = panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('guide'))
        self.assertFalse(panel.apply_button.isEnabled())
        selector = widget.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        reference, slot = guide_ref(graph, guide, 'model_face')
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i)) == ('model_face', slot)))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assert_hit(panel.session.review[3], (-.6, 0., 0.))
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        result, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(result['direction_reference'], reference)
        self.assertEqual(result['direction_mode'], PLANAR_VERTEX_GEOMETRY_VECTOR)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
