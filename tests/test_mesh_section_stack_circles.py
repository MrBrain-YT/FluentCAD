"""Stack circle fits are optional, topology-aware, and remain analytic in DXF."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import build123d as cad
import ezdxf
import numpy as np

from UI.model.document_mesh import MeshBody
from UI.model.document_mesh_cut import DatumCutFrame
from UI.model.document_mesh_sections import (
    SectionStackPlan, build_mesh_section_stack, create_section_stack_features, write_mesh_section_dxf,
)
from UI.model.document_mesh_tessellate import tessellate_solid_groups
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_section_stack_circles import contour_clearance, reviewed_station_circles


def polygon_circle(radius, center=(0., 0.), segments=24, phase=.13):
    angles = np.arange(segments, dtype=float) * (2. * np.pi / segments) + phase
    curve = np.column_stack((np.cos(angles), np.sin(angles))) * radius + np.asarray(center)
    return np.vstack((curve, curve[0]))


def cylinder_mesh(*, placed=False):
    body = cad.Cylinder(4., 7.)
    if placed:
        body = body.moved(cad.Pos(18., 3., 11.) * cad.Rot(20., -15., 22.))
    geometry, groups = tessellate_solid_groups(body, 0, 'standard')
    return MeshBody(uuid4().hex, 'Round section', geometry, face_groups=groups)


class SectionCircleKernelTest(unittest.TestCase):
    def test_exact_segment_clearance_not_just_vertex_separation(self):
        left = np.asarray(((0., 0.), (4., 0.)))
        diagonal = np.asarray(((1., -1.), (3., 1.)))
        self.assertEqual(contour_clearance(left, diagonal), 0.)
        parallel = np.asarray(((1., 2.), (3., 2.)))
        self.assertAlmostEqual(contour_clearance(left, parallel), 2.)
        separate = np.asarray(((5., 0.), (6., 0.)))
        self.assertAlmostEqual(contour_clearance(left, separate), 1.)
        self.assertIsNone(contour_clearance(left, parallel, cancelled=lambda: True))

    def test_circle_fit_accepts_polygon_only_with_explicit_tolerance_and_no_nearby_geometry(self):
        candidate = polygon_circle(4.)
        rectangle = np.asarray(((10., 0.), (14., 0.), (14., 4.), (10., 4.), (10., 0.)))
        self.assertEqual(reviewed_station_circles((candidate, rectangle), 0.), ((), 0))
        self.assertEqual(reviewed_station_circles((candidate, rectangle), .004), ((), 0))
        circle, conflicts = reviewed_station_circles((candidate, rectangle), .03)
        self.assertEqual(conflicts, 0)
        self.assertEqual(len(circle), 1)
        self.assertEqual(circle[0].contour, 0)
        self.assertGreater(circle[0].deviation, .01)
        self.assertLess(circle[0].deviation, .03)
        self.assertLess(circle[0].radius, 4.)
        np.testing.assert_array_equal(circle[0].preview()[0], circle[0].preview()[-1])

    def test_nearby_concentric_boundaries_remain_original_when_fit_bands_overlap(self):
        first = polygon_circle(4., phase=0.)
        second = polygon_circle(3.964, phase=0.)
        self.assertGreater(contour_clearance(first, second), 0.)
        ready, conflicts = reviewed_station_circles((first, second), .05)
        self.assertEqual(conflicts, 0)
        self.assertEqual(len(ready), 2)
        second = polygon_circle(3.995, phase=0.)
        self.assertLess(contour_clearance(first, second), .01)
        ready, conflicts = reviewed_station_circles((first, second), .05)
        self.assertEqual(ready, ())
        self.assertEqual(conflicts, 2)

    def test_open_nearby_contour_is_kept_and_can_block_a_circle(self):
        convex = polygon_circle(5., phase=0.)
        just_outside = np.asarray(((5.002, -.1), (5.002, .1)))
        ready, skipped = reviewed_station_circles((convex, just_outside), .06)
        self.assertFalse(ready)
        self.assertEqual(skipped, 1)

    def test_cancellation_and_invalid_fit_settings_fail_closed(self):
        self.assertIsNone(reviewed_station_circles((polygon_circle(5.),), .08, cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'tolerance'):
            reviewed_station_circles((polygon_circle(5.),), float('nan'))
        with self.assertRaisesRegex(ValueError, 'tolerance'):
            SectionStackPlan('XY', 0., 1., 3, 1001.)


class SectionCirclePersistenceTest(unittest.TestCase):
    def test_circle_profiles_are_editable_and_nonconstruction_when_requested(self):
        mesh = cylinder_mesh()
        report = build_mesh_section_stack(mesh, SectionStackPlan('XY', -2., 2., 3, .035))
        self.assertTrue(all(len(item.circles) == 1 for item in report.stations))
        datum, sketch = create_section_stack_features(report, (1,), mesh)
        entity, = sketch.parameters['entities']
        self.assertEqual(entity['type'], 'circle')
        self.assertFalse(entity['construction'])
        rebuilt = FeatureGraph([datum, sketch])
        profile, = rebuilt.results[sketch.id].profiles
        self.assertAlmostEqual(profile.area, np.pi * entity['radius'] ** 2)
        _, scaffold = create_section_stack_features(report, (1,), mesh, construction=True)
        self.assertTrue(scaffold.parameters['entities'][0]['construction'])

    def test_rotated_plane_dxf_keeps_true_circle_and_world_plane_center(self):
        mesh = cylinder_mesh(placed=True)
        orientation = cad.Pos(18., 3., 11.) * cad.Rot(20., -15., 22.)
        tangent = tuple(orientation.x_axis.direction)
        normal = tuple(orientation.z_axis.direction)
        frame = DatumCutFrame((18., 3., 11.), tangent, normal)
        report = build_mesh_section_stack(mesh, SectionStackPlan(frame, 0., 1., 2, .035))
        with TemporaryDirectory() as folder:
            out = Path(folder) / 'round.dxf'
            write_mesh_section_dxf(out, report, (0, 1))
            doc = ezdxf.readfile(out)
            circles = list(doc.modelspace().query('CIRCLE'))
            self.assertEqual(len(circles), 2)
            for i, circle in enumerate(circles):
                np.testing.assert_allclose(tuple(circle.dxf.extrusion), normal, atol=1e-10)
                fitted = report.stations[i].circles[0]
                origin = np.asarray((18., 3., 11.)) + np.asarray(normal) * i
                expected = origin + np.asarray(fitted.center) @ np.asarray((tangent, np.cross(normal, tangent)))
                center = circle.ocs().to_wcs(circle.dxf.center)
                np.testing.assert_allclose(tuple(center), expected, atol=1e-9)
                self.assertLess(float(np.linalg.norm(expected - origin)), fitted.deviation)
                self.assertAlmostEqual(circle.dxf.radius, report.stations[i].circles[0].radius)
