"""Exact world-affine Loft geometry, feature history and editor verification."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad

from UI.main.loft_dialog import LoftDialog
from UI.model.closed_elliptical_polygon_loft import (
    ELLIPTICAL_POLYGON_RING, ELLIPTICAL_POLYGON_RING_ARCHIVE, EllipticalRingChart,
    closed_elliptical_polygon_loft,
)
from UI.model.closed_polygon_ring import CLOSED_POLYGON_RING
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from test_closed_polygon_ring_recovered import expected
from test_parallel_sweep_native import volume
from test_planar_patch_surface import _brep
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def station(plane, angle, xr, yr):
    radial = plane.x_dir * (xr * math.cos(angle)) + plane.y_dir * (yr * math.sin(angle))
    return plane.origin + radial, radial.normalized(), radial.length / max(xr, yr)


def polygon(plane, angle, xr, yr, width=1., height=1.):
    origin, ray, factor = station(plane, angle, xr, yr)
    vertices = [origin + ray * (x * width * factor) + plane.z_dir * (y * height)
                for x, y in ((-2., -1.), (2., -1.), (2., 1.), (-2., 1.))]
    return cad.Face(cad.Wire.make_polygon(vertices, close=True))


def fixture():
    plane = cad.Plane.XY
    xr, yr = 17., 11.
    datum = Feature.create('Ellipse datum', 'datum_plane', {
        'origin': list(plane.origin), 'normal': list(plane.z_dir), 'x_dir': list(plane.x_dir)})
    steps, sections = [datum], []
    for i, angle in enumerate((0., .83, 2.4, 3.8, 5.2)):
        origin, ray, factor = station(plane, angle, xr, yr)
        frame = Feature.create(f'Station {i}', 'datum_plane', {
            'origin': list(origin), 'normal': list(plane.z_dir.cross(ray)), 'x_dir': list(ray)})
        w = 2. * factor * (1. + .1 * i)
        sketch = Feature.create(f'Polygon {i}', 'planar_sketch', {'points': {
            'a': [-w, -1.], 'b': [w, -1.], 'c': [w, 1.], 'd': [-w, 1.]},
            'entities': [{'type': 'line', 'points': list('abcda')}]}, frame.id)
        steps.extend((frame, sketch))
        sections.append({'sketch_id': sketch.id, 'profile_index': 0})
    graph = FeatureGraph(steps, {'radius_a': '17 mm'})
    operation = Feature.create('Closed ellipse', 'loft', {
        'closed': True, 'sections': sections,
        ELLIPTICAL_POLYGON_RING: {'plane': datum.id, 'x_radius': 'radius_a', 'y_radius': '1.1 cm'}})
    return graph, operation, datum


class EllipticalPolygonGeometryTest(unittest.TestCase):
    def test_exact_native_ellipse_in_rotated_translated_datum_and_reverse_order(self):
        plane = cad.Plane((11, -5, 23), (0, 1, 0), (1, 0, 1))
        xr, yr = 11., 27.
        angles = (0., .8, 2.1, 3.8, 5.19)
        scales = ((1., .6), (.77, 1.1), (1.2, .8), (.85, 1.3), (1., 1.))
        rows = [polygon(plane, a, xr, yr, *factor) for a, factor in zip(angles, scales, strict=True)]
        original = [_brep(row) for row in rows]
        chart = EllipticalRingChart.from_radii(plane, xr, yr)
        gaps = [b - a for a, b in zip(angles, (*angles[1:], math.tau), strict=True)]
        for order in (rows, tuple(reversed(rows))):
            solid = closed_elliptical_polygon_loft(order, chart)
            self.assertTrue(solid.is_valid)
            self.assertEqual(len(solid.faces()), 20)
            self.assertAlmostEqual(volume(solid), expected(scales, gaps, major=xr), delta=7.e-5)
            for row in rows:
                for edge in row.outer_wire().edges():
                    point = cad.Vertex(*edge.position_at(.31))
                    self.assertLess(min(skin.distance_to(point) for skin in solid.faces()), 1.e-6)
        self.assertEqual([_brep(row) for row in rows], original)

    def test_refuses_ellipse_normal_planes_misaligned_centers_and_bad_lap(self):
        plane = cad.Plane.XY
        xr, yr = 19., 11.
        angles = (0., .9, 2.1, 3.8, 5.19)
        rows = [polygon(plane, t, xr, yr) for t in angles]
        chart = EllipticalRingChart.from_radii(plane, xr, yr)
        center, ray, _ = station(plane, angles[1], xr, yr)
        ellipse_normal = cad.Vector(math.cos(angles[1])/xr, math.sin(angles[1])/yr, 0.).normalized()
        self.assertLess(ray.dot(ellipse_normal), .95)
        wrong_plane = cad.Plane(center, ellipse_normal, ellipse_normal.cross(plane.z_dir))
        wrong = cad.Face(cad.Wire.make_polygon([wrong_plane.from_local_coords(p) for p in
                    ((-2., -1.), (2., -1.), (2., 1.), (-2., 1.))], close=True))
        with self.assertRaisesRegex(ValueError, 'axial plane'):
            closed_elliptical_polygon_loft([rows[0], wrong, *rows[2:]], chart)
        with self.assertRaisesRegex(ValueError, 'centroid'):
            closed_elliptical_polygon_loft([rows[0], rows[1].moved(cad.Location((0,0,.1))), *rows[2:]], chart)
        with self.assertRaisesRegex(ValueError, 'one lap'):
            closed_elliptical_polygon_loft([rows[0], rows[2], rows[1], *rows[3:]], chart)

    def test_rejects_negative_or_ill_conditioned_radii_and_openings(self):
        for radii in ((-1., 1.), (1., 0.), (float('nan'), 2.), (True, 1.), (.1, 80.)):
            with self.subTest(radii=radii), self.assertRaisesRegex(ValueError, 'positive finite'):
                EllipticalRingChart.from_radii(cad.Plane.XY, *radii)
        rows = [polygon(cad.Plane.XY, a, 17., 11.) for a in (0.,1.4,2.8,4.2)]
        hole_plane = cad.Plane((17,0,0), (1,0,0), (0,1,0))
        hole = cad.Wire.make_circle(.2, hole_plane)
        pierced = cad.Face(rows[0].outer_wire(), [hole])
        with self.assertRaisesRegex(ValueError, 'unperforated planar'):
            closed_elliptical_polygon_loft(
                [pierced,*rows[1:]], EllipticalRingChart.from_radii(cad.Plane.XY, 17., 11.))


class EllipticalPolygonHistoryTest(unittest.TestCase):
    def test_declared_datum_dependency_suppression_and_archive_gate(self):
        graph, operation, datum = fixture()
        self.assertIn(datum.id, feature_dependencies(operation))
        built = graph.inserting(len(graph.features), [operation])
        self.assertGreater(volume(built.latest_solid), 100.)
        dead = built.with_suppression([datum.id], True)
        self.assertIn(operation.id, dead.blocked)
        self.assertNotIn(operation.id, dead.results)
        self.assertAlmostEqual(volume(dead.with_suppression([datum.id], False).latest_solid),
                               volume(built.latest_solid), delta=1.e-7)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'ellipse.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(operation.id), operation)
            self.assertAlmostEqual(volume(loaded.latest_solid), volume(built.latest_solid), delta=1.e-7)
            with ZipFile(file) as original:
                files = {name: original.read(name) for name in original.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], ELLIPTICAL_POLYGON_RING_ARCHIVE)
            meta['version'] -= 1
            files['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as destination:
                for name, data in files.items():
                    destination.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Elliptical Closed Polygon Loft archive'):
                load_snapshot(file)

    def test_bad_numeric_dimension_datum_kind_and_mixed_modes_are_rejected(self):
        graph, operation, datum = fixture()
        opts = operation.parameters[ELLIPTICAL_POLYGON_RING]
        for data, message in (({'x_radius': '17 deg'}, 'length'), ({'plane': graph.features[-1].id},
                              'earlier construction plane'), ({'plane': 'missing'}, 'cannot refer to a later step')):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, message):
                graph.inserting(len(graph.features), [replace(operation, parameters={
                    **operation.parameters, ELLIPTICAL_POLYGON_RING: {**opts, **data}})])
        with self.assertRaisesRegex(ValueError, 'separate closed polygon'):
            graph.inserting(len(graph.features), [replace(operation, parameters={
                **operation.parameters, CLOSED_POLYGON_RING: True})])


class EllipticalPolygonViewportTest(unittest.TestCase):
    setUpClass = classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture = viewport.NativeGuideViewportTest.fixture

    def test_preview_requires_named_datum_preserves_typed_radii_and_reopens(self):
        graph, operation, datum = fixture()
        manager = self.fixture(graph)
        keys = [(row['sketch_id'], row['profile_index']) for row in operation.parameters['sections']]
        with patch.object(manager, 'selected_sketch_operation_inputs', return_value=(keys, [])):
            dialog = LoftDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.closed.setChecked(True)
        dialog.ring_sections.setCurrentIndex(dialog.ring_sections.findData('elliptical_polygon'))
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIn('construction plane', dialog.message.text())
        dialog.ellipse_datum.setCurrentIndex(dialog.ellipse_datum.findData(datum.id))
        self.assertTrue(dialog.ellipse_radius_inputs['x_radius'].apply_input('radius_a'))
        self.assertTrue(dialog.ellipse_radius_inputs['y_radius'].apply_input('1.1 cm'))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.candidate.features[-1].parameters[ELLIPTICAL_POLYGON_RING],
                         operation.parameters[ELLIPTICAL_POLYGON_RING])
        self.assertIs(manager.parametric_graph, graph)
        new, feature_id = dialog.candidate, dialog.candidate.features[-1].id
        dialog.reject()
        manager.install_parametric_graph(new, record=True)
        edit = LoftDialog(manager, feature_id=feature_id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        self.assertEqual(edit.ellipse_datum.currentData(), datum.id)
        self.assertEqual(edit.ellipse_radius_inputs['y_radius'].stored_expression(), '1.1 cm')
        edit.reject()
        self.assertTrue(manager.undo_solid())
