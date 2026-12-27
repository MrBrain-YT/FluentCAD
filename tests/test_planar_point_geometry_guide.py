"""Directed finite planar points retain independent, typed geometry guides."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

import test_cylindrical_point_projection_panel as controls
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection, named_surface_projection_lines,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_point_projection import PLANAR_POINT_GEOMETRY_VECTOR, PLANAR_POINT_GEOMETRY_VECTOR_ARCHIVE
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide
from UI.model.sketch_projection_direction import (
    make_projection_direction, make_projection_line_direction, make_projection_model_direction, resolve_projection_direction,
)
from UI.model.sketch_projection_model_direction import make_model_direction
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_planar_datum_projection import datum_design, point_params


def design():
    graph, support, source, receiver, datum, _, _ = datum_design()
    guide_seed = Feature.create('Заготовка направляющей', 'frozen_body', {'brep': encode_body(cad.Box(2., 3., 4.))})
    guide = Feature.create('Положение направляющей', 'move', {'translation': [14., 6., 0.]}, guide_seed.id)
    receiver_index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(receiver_index, [guide_seed, guide])
    return graph, support, source, receiver, datum, guide


def guide_ref(graph, guide, kind):
    shape = graph.results[guide.id]
    if kind == 'model_face':
        slot, face = min(enumerate(shape.faces()), key=lambda item: item[1].normal_at().Z)
        if face.normal_at().Z >= -.9:
            raise AssertionError('Expected a guide face normal toward the receiver.')
    else:
        slot = next(i for i, edge in enumerate(shape.edges())
                    if abs((edge.position_at(1.) - edge.position_at(0.)).normalized().Z) > .99)
    witness = make_model_direction(guide.id, shape, graph.body_names[guide.id], (kind, slot))
    normal = make_projection_model_direction(guide.id, witness)
    unit = resolve_projection_direction(normal, graph.results, graph.body_names)
    return make_projection_model_direction(guide.id, witness, reverse=unit[2] > 0.), slot


def project(graph, source, support, reference):
    body = support.id, graph.results[support.id], 0, graph.body_names.get(support.id)
    guide = PointRayGeometryGuide(reference, graph.results, graph.body_names)
    if source.kind == 'datum_point':
        return make_planar_datum_projection(source.id, graph.results[source.id], *body, vector=guide)
    return make_planar_point_projection(source.id, graph.results[source.id], 'alternate', *body, vector=guide)


class PlanarPointGeometryGuideTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 2.e-8)

    def test_edge_and_face_keep_points_distinct_and_the_hole_is_not_clamped(self):
        graph, support, source, receiver, datum, guide = design()
        graph.edit(datum.id, parameters=point_params(2., 5.))
        normal, _ = guide_ref(graph, guide, 'model_face')
        edge, _ = guide_ref(graph, guide, 'model_edge')
        a, datum_preview = project(graph, datum, support, normal)
        b, sketch_preview = project(graph, source, support, edge)
        self.assertEqual(a['direction_mode'], PLANAR_POINT_GEOMETRY_VECTOR)
        self.assertEqual(b['point_name'], 'alternate')
        self.assert_point(datum_preview.points[0], (2., 5., 0.))
        self.assert_point(sketch_preview.points[0], (10., 3., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [a, b]})
        self.assertTrue({datum.id, source.id, support.id, guide.id} <= set(
            feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(datum.id, parameters=point_params(6., 5.))
        lost, = lost_projections(graph, receiver.id)
        self.assertEqual(lost.identifier, a['id'])
        self.assertIn('misses the material', lost.issue)
        self.assertTrue(lost.can_break)
        self.assertFalse(lost.can_relink)
        self.assertEqual(lost.missing_direction[0], guide.id)
        self.assert_point(graph.results[receiver.id].linked_points[0], (2., 5., 0.))
        graph.edit(datum.id, parameters=point_params(9., 5.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (9., 5., 0.))
        graph.edit(guide.id, parameters={'translation': [14., 6., 0.], 'rotation': [180., 0., 0.]})
        self.assertEqual({a['id'], b['id']}, {row.identifier for row in lost_projections(graph, receiver.id)})
        detached = detach_sketch_links(graph, receiver.id, (a['id'],))
        self.assert_point(detached.results[receiver.id].detached_points[0], (9., 5., 0.))
        graph.edit(guide.id, parameters={'translation': [6., 0., 2.]})
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assertEqual([link['direction_reference'] for link in graph.feature_step(receiver.id).parameters['links']],
                         [normal, edge])

    def test_archive_rejects_v811_and_preserves_a_missing_model_direction(self):
        graph, support, source, receiver, _, guide = design()
        edge, _ = guide_ref(graph, guide, 'model_edge')
        link, _ = project(graph, source, support, edge)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        data = graph.to_data()
        data['features'] = [step for step in data['features'] if step['id'] != guide.id]
        absent = FeatureGraph.from_data(data)
        issue, = lost_projections(absent, receiver.id)
        self.assertIn('owning body', issue.issue)
        self.assert_point(absent.results[receiver.id].linked_points[0], (10., 3., 0.))
        with TemporaryDirectory() as folder:
            path, old = (Path(folder) / name for name in ('Направляющая.fcad', 'Старая версия.fcad'))
            save_snapshot(path, absent.latest_solid, [], [], feature_graph=absent)
            self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), absent.to_data())
            with ZipFile(path) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    payload = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(payload)
                        self.assertEqual(manifest['version'], PLANAR_POINT_GEOMETRY_VECTOR_ARCHIVE)
                        manifest['version'] = 811
                        payload = json.dumps(manifest)
                    writer.writestr(name, payload)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_reversed_or_tampered_recipe_cannot_become_a_world_vector(self):
        graph, support, source, _, _, guide = design()
        reference, _ = guide_ref(graph, guide, 'model_face')
        link, _ = project(graph, source, support, reference)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'forward projection ray'):
            project(graph, source, support, {**reference, 'sense': -reference['sense']})
        cases = (
            {'direction_reference': None},
            {'direction_reference': make_projection_direction(guide.id, 'z')},
            {'source_id': guide.id},
            {'direction_mode': 'vector_planar_typed_point'},
        )
        for change in cases:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_sketch_links([{**link, **change}])

    def test_named_straight_guide_changes_only_the_point_and_recovers_on_the_same_span(self):
        graph, support, _, receiver, datum, _ = design()
        graph.edit(datum.id, parameters=point_params(2., 5.))
        plane = Feature.create('Вертикальная плоскость', 'datum_plane', {
            'normal': [0., -1., 0.], 'x_dir': [1., 0., 0.],
        })

        def guide_parameters(tilt):
            return {'points': {'from': [0., 0.], 'to': [tilt, -3.8]},
                    'entities': [{'type': 'line', 'points': ['from', 'to']}]}

        guide = Feature.create('Прямой отрезок', 'planar_sketch', guide_parameters(1.), plane.id)
        index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
        graph = graph.inserting(index, [plane, guide])
        (key, span), = named_surface_projection_lines(graph.results[guide.id])
        reference = make_projection_line_direction(guide.id, key, reverse=span.position_at(1.).Z > span.position_at(0.).Z)
        link, preview = project(graph, datum, support, reference)
        self.assert_point(preview.points[0], (3., 5., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(guide.id, parameters=guide_parameters(4.))
        self.assertTrue(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (3., 5., 0.))
        graph.edit(guide.id, parameters=guide_parameters(7.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (9., 5., 0.))
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['direction_reference'], reference)

    def test_russian_panel_keeps_preview_read_only_and_commits_once(self):
        graph, support, _, receiver, datum, guide = design()
        graph.edit(datum.id, parameters=point_params(2., 5.))
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        baseline = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, support.id, 0)
        direction = panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('guide'))
        selector = direction.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        reference, slot = guide_ref(graph, guide, 'model_face')
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i)) == ('model_face', slot)))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Точка по геометрии модели', panel.message.text())
        self.assert_point(panel.session.review[3], (2., 5., 0.))
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        link, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_reference'], reference)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
