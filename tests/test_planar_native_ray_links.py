"""Associative native mixed-trim caps keep exact hits and their snapshot contract."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylindrical_point_projection_panel as controls
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_planar_datum_projection, make_planar_point_projection,
    same_surface_projection,
)
from UI.model.sketch_links import validate_sketch_links
from UI.model.sketch_lost_projections import lost_projections, repair_projection_directions
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_ARCHIVE, PLANAR_NATIVE_RAY_REGION
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_native_ray import capsule
from test_planar_point_geometry_guide import design as planar_design, guide_ref
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition


def design():
    graph, _, source, receiver, datum, guide = planar_design()
    blank = cad.Solid.extrude(capsule((1., 0.)), (0., 0., -2.))
    seed = Feature.create('Обрезанный капсульный профиль', 'frozen_body', {'brep': encode_body(blank)})
    target = Feature.create('Положение плоской опоры', 'move', {'translation': [0., 0., 0.]}, seed.id)
    axis = Feature.create('Ось луча вниз', 'datum_axis', axis_definition(0., 0., -1.))
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [seed, target, axis])
    graph.edit(datum.id, parameters=point_params(4., 0.))
    params = deepcopy(graph.feature_step(source.id).parameters)
    params['points']['alternate'] = [-4., 0.]
    graph.edit(source.id, parameters=params)
    return graph, source, receiver, datum, guide, target, axis


def support_args(graph, target):
    shape = graph.results[target.id]
    top, = (i for i, face in enumerate(projection_support_faces(shape)) if face.normal_at().Z > .99)
    return target.id, shape, top, graph.body_names[target.id]


def project(graph, source, target, vector):
    if source.kind == 'datum_point':
        return make_planar_datum_projection(source.id, graph.results[source.id], *support_args(graph, target),
                                            vector=vector)
    return make_planar_point_projection(source.id, graph.results[source.id], 'alternate', *support_args(graph, target),
                                        vector=vector)


class NativePlanarRayLinksTest(TestCase):
    def assert_hit(self, actual, expected):
        self.assertLess((cad.Vector(actual) - cad.Vector(expected)).length, 2.e-8)

    def test_native_links_both_rebuild_and_hold_last_good_hit_when_point_crosses_hole(self):
        graph, source, receiver, datum, guide, target, axis = design()
        construction = PlanarPointConstructionDirection(make_projection_direction(axis.id, 'axis'), graph.results)
        model_reference, _ = guide_ref(graph, guide, 'model_face')
        geometry = PointRayGeometryGuide(model_reference, graph.results, graph.body_names)
        a, datum_preview = project(graph, datum, target, construction)
        b, named_preview = project(graph, source, target, geometry)
        self.assertEqual(a[PLANAR_NATIVE_RAY_REGION], b[PLANAR_NATIVE_RAY_REGION])
        self.assertEqual(a[PLANAR_NATIVE_RAY_REGION]['openings'], [[['CIRCLE', True]]])
        self.assert_hit(datum_preview.points[0], (4., 0., 0.))
        self.assert_hit(named_preview.points[0], (-4., 0., 0.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [a, b]})
        self.assertTrue({guide.id, target.id, axis.id, datum.id, source.id}.issubset(
            feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(target.id, parameters={'translation': [0., 0., 1.2]})
        self.assert_hit(graph.results[receiver.id].linked_points[0], (4., 0., 1.2))
        graph.edit(datum.id, parameters=point_params(1., 0.))
        row, = lost_projections(graph, receiver.id)
        self.assertEqual(row.identifier, a['id'])
        self.assertIn('misses the material', row.issue)
        self.assert_hit(graph.results[receiver.id].linked_points[0], (4., 0., 1.2))
        self.assert_hit(graph.results[receiver.id].linked_points[1], (-4., 0., 1.2))
        graph.edit(datum.id, parameters=point_params(2.5, 0.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_hit(graph.results[receiver.id].linked_points[0], (2.5, 0., 1.2))

    def test_v813_archive_rejects_downgrade_and_invalid_native_trim_records(self):
        graph, _, receiver, datum, _, target, _ = design()
        link, _ = project(graph, datum, target, (0., 0., -1.))
        for replacement in (
            {'outer': [['LINE', True]], 'openings': []},
            {'outer': [['LINE', False]], 'openings': [[]]},
            {'outer': [['HELIX', False]], 'openings': []},
            {'outer': [['LINE', 0]], 'openings': []},
            {'outer': [['LINE', False]], 'openings': [[['CIRCLE', True]]] * 5},
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, 'native planar ray trim'):
                validate_sketch_links([{**link, PLANAR_NATIVE_RAY_REGION: replacement}])
        with self.assertRaisesRegex(ValueError, 'directed point'):
            validate_sketch_links([{**link, 'direction_mode': 'closest_planar_datum_point'}])
        with self.assertRaisesRegex(ValueError, 'directed point'):
            validate_sketch_links([{**link, 'planar_round_region': 'annulus'}])
        self.assertFalse(same_surface_projection(link, {k: v for k, v in link.items() if k != PLANAR_NATIVE_RAY_REGION}))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            path, older = (Path(folder) / name for name in ('Обрезка.fcad', 'Старый формат.fcad'))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), graph.to_data())
            with ZipFile(path) as reader, ZipFile(older, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], PLANAR_NATIVE_RAY_ARCHIVE)
                        manifest['version'] = 812
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(older)

    def test_lost_model_direction_can_use_last_ray_without_relaxing_native_trim(self):
        graph, _, receiver, datum, guide, target, _ = design()
        reference, _ = guide_ref(graph, guide, 'model_face')
        vector = PointRayGeometryGuide(reference, graph.results, graph.body_names)
        link, _ = project(graph, datum, target, vector)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(guide.id, parameters={'translation': [14., 6., 0.], 'rotation': [180., 0., 0.]})
        old_data = graph.to_data()
        repaired, _ = repair_projection_directions(graph, receiver.id, (link['id'],), None)
        record, = repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(record[PLANAR_NATIVE_RAY_REGION], link[PLANAR_NATIVE_RAY_REGION])
        self.assertEqual(record['target_face'], link['target_face'])
        self.assertNotIn('direction_reference', record)
        self.assertEqual(graph.to_data(), old_data)
        self.assertFalse(lost_projections(repaired, receiver.id))
        repaired.edit(datum.id, parameters=point_params(1., 0.))
        self.assertTrue(lost_projections(repaired, receiver.id))
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'misses the material'):
            project(repaired, datum, target, (0., 0., -1.))

    def test_russian_panel_does_not_turn_closest_into_directed_projection(self):
        graph, _, receiver, datum, _, target, _ = design()
        owner, manager = controls.CylindricalPointPanelTest.shell(self, graph, receiver)
        before = manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self, panel, datum.id, DATUM_PICK_ITEM, target.id,
                                                  support_args(graph, target)[2])
        self.assertIn('Обрезанная плоская грань', panel.face.currentText())
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Ближайшая точка на обрезанной', panel.message.text())
        self.assertNotIn(PLANAR_NATIVE_RAY_REGION, panel.session.review[1])
        widget = panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('vector'))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Проекция по направлению на обрезанную', panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        link, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertIn(PLANAR_NATIVE_RAY_REGION, link)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
