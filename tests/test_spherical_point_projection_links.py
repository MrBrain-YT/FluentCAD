"""Typed spherical feet retain the original point/face identities on graph replay."""
import json
from math import atan2, degrees
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_spherical_point_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.sketch_spherical_point_projection import (
    SPHERICAL_DATUM_POINT_CLOSEST, SPHERICAL_NAMED_POINT_CLOSEST, SPHERICAL_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_conical_point_projection_links import design as conical_design, project as conical
from test_cylindrical_point_projection_links import face_index, project as cylindrical
from test_form_plane_cross_refinement import base_case, insert, set_pair
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_zz_sweep_native_guides import frozen


def design():
    graph, cone, _, cylinder, _, sketch, datum, spare, receiver = conical_design()
    sphere = frozen('Whole sphere', cad.Solid.make_sphere(9.))
    band = frozen('Limited sphere band', cad.Solid.make_sphere(10., cad.Plane.XY, -10., 25.))
    sector = frozen('Unsupported sphere wedge', cad.Solid.make_sphere(10., cad.Plane.XY, -35., 60., 170.))
    graph = graph.inserting(len(graph.features) - 1, [sphere, band, sector])
    return graph, sphere, band, sector, cone, cylinder, sketch, datum, spare, receiver


def project(graph, source, target, **kwargs):
    body = graph.results[target.id]
    index = face_index(graph, target, cad.GeomType.SPHERE)
    return make_spherical_point_projection(source.id, graph.results[source.id], target.id, body, index,
                                           graph.body_names[target.id], **kwargs)


class SphericalPointLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - cad.Vector(expected)).length, 2.e-8)

    def test_typed_points_rebuild_from_source_and_mixed_recipes_survive_native_archive(self):
        graph, sphere, band, _, cone, cylinder, sketch, datum, _, receiver = design()
        named, named_preview = project(graph, sketch, sphere, point_name='mark')
        typed, typed_preview = project(graph, datum, band)
        for link, preview, kind, mode in (
                (named, named_preview, 'sketch_point', SPHERICAL_NAMED_POINT_CLOSEST),
                (typed, typed_preview, 'datum_point', SPHERICAL_DATUM_POINT_CLOSEST)):
            self.assertEqual((link['kind'], link['direction_mode']), (kind, mode))
            target = link['target_face']
            self.assertEqual((target['version'], target['body_frame'], target['track_survivors']), (3, True, False))
            self.assertEqual((preview.spatial, preview.live, preview.edges), (True, True, ()))
        self.assert_point(named_preview.points[0], cad.Vector(7., 4., 7.).normalized()*9.)
        self.assert_point(typed_preview.points[0], geographic(cad.Plane.XY, 10., degrees(atan2(-3., 8.)), -10.))
        links = [named, typed, conical(graph, datum, cone, face_index(graph, cone, cad.GeomType.CONE))[0],
                 cylindrical(graph, datum, cylinder, face_index(graph, cylinder, cad.GeomType.CYLINDER))[0]]
        graph.edit(receiver.id, parameters={'entities': [], 'links': links})
        self.assertTrue({sphere.id, band.id, sketch.id, datum.id} <= set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.set_parameters({'offset': -4.})
        graph.edit(datum.id, parameters=point_params(0., 8., 10.))
        self.assertFalse(graph.link_issues)
        self.assert_point(graph.results[receiver.id].linked_points[0], cad.Vector(7., -4., 7.).normalized()*9.)
        self.assert_point(graph.results[receiver.id].linked_points[1], geographic(cad.Plane.XY, 10., 90., 25.))
        sheet = Feature.create('Form crossing', 'form_plane', set_pair(insert(base_case())))
        graph = graph.inserting(len(graph.features), [sheet])
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Spherical points.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            for actual, expected in zip(opened.results[receiver.id].linked_points,
                                        graph.results[receiver.id].linked_points, strict=True):
                self.assert_point(actual, expected)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], SPHERICAL_POINT_ARCHIVE)
                        manifest['version'] -= 1
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)

    def test_axis_loss_retains_world_point_then_repairs_only_compatible_type(self):
        graph, sphere, band, _, cone, _, sketch, datum, spare, receiver = design()
        old, geometry = project(graph, datum, band)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [old]})
        graph.edit(datum.id, parameters=point_params(0., 0., 13.))
        problem, = lost_projections(graph, receiver.id)
        self.assertIn('axis', problem.issue)
        self.assertTrue(problem.can_relink)
        self.assert_point(graph.results[receiver.id].linked_points[0], geometry.points[0])
        with TemporaryDirectory() as work:
            snapshot = Path(work)/'Axis tie.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, old['id'])
        self.assert_point(opened.results[receiver.id].linked_points[0], geometry.points[0])
        graph = opened
        wrong, preview = conical(graph, spare, cone, face_index(graph, cone, cad.GeomType.CONE), link_id=old['id'])
        with self.assertRaisesRegex(ValueError, 'projection direction and mode'):
            relink_lost_projection(graph, receiver.id, old['id'], wrong, preview)
        wrong, preview = project(graph, sketch, sphere, point_name='mark', link_id=old['id'])
        with self.assertRaisesRegex(ValueError, 'projection type and identity'):
            relink_lost_projection(graph, receiver.id, old['id'], wrong, preview)
        new, preview = project(graph, spare, band, link_id=old['id'])
        restored = relink_lost_projection(graph, receiver.id, old['id'], new, preview)
        self.assertFalse(lost_projections(restored, receiver.id))
        self.assertTrue(lost_projections(graph, receiver.id))
        stored, = restored.feature_step(receiver.id).parameters['links']
        self.assertEqual({key: value for key, value in stored.items() if key != 'fallback'}, new)
        self.assertEqual(stored['fallback']['space'], 'model')
        self.assert_point(cad.Vector(stored['fallback']['points'][0]), preview.points[0])
        self.assert_point(restored.results[receiver.id].linked_points[0], geographic(cad.Plane.XY, 10., 90., 25.))

    def test_cap_link_moves_from_pole_to_rim_and_keeps_last_exact_point_on_axis_tie(self):
        graph, _, _, _, _, _, _, datum, _, receiver = design()
        north = frozen('North cap', cad.Solid.make_sphere(13., cad.Plane.XY, 20., 90.))
        graph = graph.inserting(len(graph.features) - 1, [north])
        graph.edit(datum.id, parameters=point_params(0., 0., 3.))
        link, geometry = project(graph, datum, north)
        self.assert_point(geometry.points[0], (0., 0., 13.))
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        graph.edit(datum.id, parameters=point_params(0., 4., -12.))
        rim = geographic(cad.Plane.XY, 13., 90., 20.)
        self.assert_point(graph.results[receiver.id].linked_points[0], rim)
        graph.edit(datum.id, parameters=point_params(0., 0., -12.))
        self.assertIn('axis', lost_projections(graph, receiver.id)[0].issue)
        self.assert_point(graph.results[receiver.id].linked_points[0], rim)
        graph.edit(datum.id, parameters=point_params(0., 0., 18.))
        self.assertFalse(lost_projections(graph, receiver.id))
        self.assert_point(graph.results[receiver.id].linked_points[0], (0., 0., 13.))
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['id'], link['id'])

    def test_recipe_rejects_vector_wrong_point_shape_and_unproven_face(self):
        graph, sphere, band, sector, _, _, sketch, datum, _, _ = design()
        link, _ = project(graph, datum, sphere)
        for fields in ({'vector': [0., 0., -1.]}, {'kind': 'sketch_point', 'point_name': 'mark'},
                       {'target_face': {**link['target_face'], 'track_survivors': True}}):
            with self.assertRaises(ValueError):
                validate_surface_projection({**link, **fields})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'latitude|spherical face'):
            project(graph, datum, sector)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'standalone'):
            project(graph, sketch, band, point_name='line_start')
