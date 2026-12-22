"""Directed elliptical images are exact nearest circular curves, not samples."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import make_surface_projection, named_surface_projection_curves
from UI.model.sketch_ellipse_cylinder_closest import (ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, ELLIPTICAL_CYLINDER_CLOSEST,
                                                      closest_ellipse_on_cylinder, monotonic_azimuth)
from UI.model.snapshot import load_snapshot, save_snapshot


def side(*, angle=360., plane=cad.Plane.XY):
    body = cad.Solid.make_cylinder(5., 8., plane=plane, angle=angle)
    return next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)


def ellipse(center=(0., 0., 3.), start=360., stop=360., *, x_dir=(1., 0., 0.), z_dir=(0., 0., 1.)):
    return cad.Edge.make_ellipse(8., 3., plane=cad.Plane(center, x_dir=x_dir, z_dir=z_dir),
                                 start_angle=start, end_angle=stop)


class ClosestEllipseProjectionTest(unittest.TestCase):
    def assert_exact_nearest_locus(self, source, result, face):
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        for t in (0., .027, .11, .26, .38, .5, .61, .83, .94, 1.):
            p = cad.Vertex(*source.position_at(t))
            with self.subTest(t=t):
                self.assertAlmostEqual(result.distance_to(p), face.distance_to(p), places=6)
        for t in (0., .15, .29, .41, .5, .67, .78, .96, 1.):
            self.assertLess(face.distance_to(cad.Vertex(*result.position_at(t))), 1.e-7)

    def test_complete_offset_ellipse_projects_to_exact_rim_and_keeps_a_single_turn(self):
        face = side()
        source = ellipse((1.5, -.8, 12.), x_dir=(.6, .8, 0.))
        result = closest_ellipse_on_cylinder(source, face)
        self.assertTrue(result.is_closed)
        self.assertAlmostEqual(result.length, 10. * math.pi)
        self.assertAlmostEqual(result.position_at(.2).Z, 8.)
        self.assert_exact_nearest_locus(source, result, face)
        radial = source.position_at(0.) - cad.Vector(0, 0, 12)
        expected = radial.normalized() * 5 + cad.Vector(0, 0, 8)
        np.testing.assert_allclose(tuple(result.position_at(0.)), tuple(expected), atol=1.e-7)

    def test_nonuniform_arc_parameters_and_major_arc_survive_rigidly_placed_axis(self):
        face = side()
        source = ellipse((1., -.2, 4.), 18., 304.)
        directed = closest_ellipse_on_cylinder(source, face)
        self.assertGreater(directed.length, 5. * math.pi)
        self.assertFalse(directed.is_closed)
        reverse = closest_ellipse_on_cylinder(source.reversed(), face)
        np.testing.assert_allclose(tuple(reverse.position_at(0.)), tuple(directed.position_at(1.)), atol=1.e-7)
        np.testing.assert_allclose(tuple(reverse.position_at(1.)), tuple(directed.position_at(0.)), atol=1.e-7)
        rigid = cad.Pos(9., 7., -4.) * cad.Rot(23., -19., 54.)
        moved_source, moved_face = source.moved(rigid), face.moved(rigid)
        moved = closest_ellipse_on_cylinder(moved_source, moved_face)
        self.assertAlmostEqual(moved.length, directed.length, places=7)
        self.assert_exact_nearest_locus(moved_source, moved, moved_face)
        for at in (0., .25, .6, 1.):
            expected = directed.moved(rigid).position_at(at)
            np.testing.assert_allclose(tuple(moved.position_at(at)), tuple(expected), atol=1.e-7)

    def test_sector_clamps_the_angular_endpoint_but_rejects_crossing_the_ambiguous_gap(self):
        face = side(angle=110.)
        source = ellipse(start=-25., stop=62.)
        result = closest_ellipse_on_cylinder(source, face)
        np.testing.assert_allclose(tuple(result.position_at(0.)), (5., 0., 3.), atol=1.e-7)
        self.assert_exact_nearest_locus(source, result, face)
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_ellipse_on_cylinder(ellipse(start=198., stop=271.), face)
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_ellipse_on_cylinder(ellipse(), face)
        with self.assertRaisesRegex(ValueError, 'projects to a point'):
            closest_ellipse_on_cylinder(ellipse(start=126., stop=152.), face)

    def test_missing_axis_clearance_fails_without_silently_returning_a_retraced_curve(self):
        face = side()
        for center in ((8., 0., 3.), (9., 0., 3.), (0., 3., 3.)):
            with self.subTest(center=center), self.assertRaisesRegex(ValueError, 'reaches the cylinder axis or reverses'):
                closest_ellipse_on_cylinder(ellipse(center), face)
        short = ellipse((9., 0., 3.), 18., 75.)
        self.assert_exact_nearest_locus(short, closest_ellipse_on_cylinder(short, face), face)
        tilt = ellipse(z_dir=(0., 1., 1.))
        with self.assertRaisesRegex(ValueError, 'perpendicular'):
            closest_ellipse_on_cylinder(tilt, face)
        with self.assertRaisesRegex(ValueError, 'elliptic arc'):
            closest_ellipse_on_cylinder(cad.Edge.make_circle(3.), face)

    def test_analytic_unwrap_handles_the_negative_direction_and_parameter_seam(self):
        trace = monotonic_azimuth((.45, .2), (7., 0.), (0., -3.), math.tau, closed=True)
        self.assertAlmostEqual(trace.sweep, -math.tau)
        exact = monotonic_azimuth((0., 0.), (-8., -.2), (-.2, 3.), 4.5)
        self.assertLess(exact.sweep, -math.pi)
        with self.assertRaisesRegex(ValueError, 'invalid directed'):
            monotonic_azimuth((0., 0.), (8., 0.), (0., 3.), 0.)

    def test_app_selects_new_circle_mode_only_when_required_or_explicitly_relinked(self):
        solid = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [5., 8.]})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0., 0., 1.]})
        source = Feature.create('Two circles', 'planar_sketch', {
            'points': {'a': [2., 0.], 'b': [0., 0.]},
            'entities': [{'type': 'circle', 'center': 'a', 'radius': 8.},
                         {'type': 'circle', 'center': 'b', 'radius': 6.}],
        }, datum.id)
        graph = FeatureGraph([solid, datum, source])
        sketch = graph.results[source.id]
        choices = dict(named_surface_projection_curves(sketch))
        target = graph.latest_solid
        index = next(i for i, face in enumerate(target.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        keys = sorted(choices, key=lambda key: choices[key].radius, reverse=True)
        for key, mode, preserve in ((keys[0], ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, False),
                                    (keys[1], 'closest_circle_cylinder', False),
                                    (keys[1], ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, True)):
            with self.subTest(key=key, preserve=preserve):
                link, geometry = make_surface_projection(source.id, sketch, key, solid.id, target, index,
                                                         graph.body_names[solid.id], closest=True,
                                                         preserve_eccentric=preserve)
                self.assertEqual(link['direction_mode'], mode)
                self.assert_exact_nearest_locus(choices[key], geometry.edges[0][1], target.faces()[index])

    def test_named_curve_archive_and_source_parameter_replay(self):
        solid = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [5., 8.]})
        datum = Feature.create('Elliptic source plane', 'datum_plane', {'origin': [0., 0., 2.]})
        source = Feature.create('Elliptic arc', 'planar_sketch', {
            'points': {'c': [1., 0.]},
            'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 'width', 'radius_y': 3.,
                          'rotation': 0., 'is_closed': False, 'start_angle': 30., 'end_angle': 305.}],
        }, datum.id)
        model = FeatureGraph([solid, datum, source], {'width': 8.})
        (key, _), = named_surface_projection_curves(model.results[source.id])
        index = next(i for i, face in enumerate(model.latest_solid.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        link, geometry = make_surface_projection(source.id, model.results[source.id], key, solid.id,
                                                 model.latest_solid, index, model.body_names[solid.id], closest=True)
        self.assertEqual(link['direction_mode'], ELLIPTICAL_CYLINDER_CLOSEST)
        self.assertTrue(geometry.spatial)
        destination = Feature.create('Projected ellipse', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = model.inserting(len(model.features), [destination])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 320)
                fallback = Path(folder) / 'downgraded.fcad'
                with ZipFile(fallback, 'w') as downgrade:
                    for name in archive.namelist():
                        data = json.dumps({**manifest, 'version': 319}) if name == 'manifest.json' else archive.read(name)
                        downgrade.writestr(name, data)
            with self.assertRaises(ValueError):
                load_snapshot(fallback, include_feature_graph=True)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        stored = loaded.feature_step(destination.id).parameters['links'][0]
        self.assertEqual(stored['id'], link['id'])
        original = geometry.edges[0][1].length
        loaded.set_parameters({'width': 12.})
        rebuilt = loaded.results[destination.id]
        (_, projection), = rebuilt.linked_edges
        self.assertFalse(loaded.link_issues)
        self.assertGreater(abs(projection.length - original), .02)
        self.assert_exact_nearest_locus(dict(named_surface_projection_curves(loaded.results[source.id]))[key],
                                        projection, loaded.latest_solid.faces()[index])
