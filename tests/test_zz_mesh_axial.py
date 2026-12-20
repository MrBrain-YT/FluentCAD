"""Analytic axial mesh reconstruction with verified ring topology and deviation."""

import math
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_axial import fit_axial_mesh


def axial_fixture(*, z=(0., 4., 9., 12.), outer=(4., 4., 6., 5.), inner=(2., 2., 3., 3.),
                  count=18, variation=.2, defect=None, rotate=True, soup=False):
    angles = np.arange(count) * math.tau / count
    angles += variation * np.sin(angles)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    points, faces = [], []

    def add_ring(r, h, k, is_inner):
        chart = r * directions
        if defect == 'skew' and k == 1 and not is_inner:
            chart = chart + (.19, -.04)
        if defect == 'twist' and k == 1 and not is_inner:
            theta = .09
            chart = chart @ np.array(((math.cos(theta), math.sin(theta)),
                                      (-math.sin(theta), math.cos(theta))))
        ids = np.arange(len(points), len(points) + count)
        points.extend(np.column_stack((chart, np.full(count, h))))
        return ids

    def strip(first, other, *, flip=False, diagonal=False):
        for slot, (p, q, r, s) in enumerate(zip(first, np.roll(first, -1), np.roll(other, -1), other)):
            if diagonal and slot % 2:
                pair = ((p, q, s), (q, r, s))
            else:
                pair = ((p, q, r), (p, r, s))
            faces.extend(f[::-1] if flip else f for f in pair)

    outer_rows = [add_ring(r, h, k, False) for k, (h, r) in enumerate(zip(z, outer, strict=True))]
    for first, other in zip(outer_rows, outer_rows[1:]):
        strip(first, other, diagonal=True)
    if inner is None:
        for index, flip in ((0, True), (-1, False)):
            center = len(points)
            points.append((0., 0., z[index]))
            cap = outer_rows[index]
            for a, b in zip(cap, np.roll(cap, -1)):
                tri = (a, b, center)
                faces.append(tri[::-1] if flip else tri)
    else:
        inner_rows = [add_ring(r, h, k, True) for k, (h, r) in enumerate(zip(z, inner, strict=True))]
        for first, other in zip(inner_rows, inner_rows[1:]):
            strip(first, other, flip=True, diagonal=True)
        strip(outer_rows[0], inner_rows[0], flip=True)
        strip(outer_rows[-1], inner_rows[-1])
    points, faces = np.array(points), np.array(faces)
    if rotate:
        rotation = np.array(((1., 0., 0.), (0., math.cos(.63), -math.sin(.63)),
                             (0., math.sin(.63), math.cos(.63))))
        points = points @ rotation.T + (13., -7., 26.)
    if defect == 'open':
        faces = faces[:-1]
    if defect == 'reversed_one':
        faces[1] = faces[1, ::-1]
    if defect == 'entire_reverse':
        faces = faces[:, ::-1]
    if soup:
        points = points[faces.ravel()]
        faces = np.arange(len(points)).reshape(-1, 3)
    return MeshBody(uuid4().hex, 'Axial mesh',
                    TriangleGeometry(points.astype('<f8').tobytes(), faces.astype('<u4').tobytes()))


class AxialMeshTest(unittest.TestCase):
    def assert_geometry(self, fit, outer, inner, heights, *, cylinders, cones):
        types = [face.geom_type for face in fit.solid.faces()]
        self.assertTrue(fit.solid.is_valid)
        self.assertEqual(types.count(cad.GeomType.PLANE), 2)
        self.assertEqual(types.count(cad.GeomType.CYLINDER), cylinders)
        self.assertEqual(types.count(cad.GeomType.CONE), cones)
        self.assertEqual(sorted(round(row.outer_mm, 7) for row in fit.stations), sorted(outer))
        expect = 0.
        for i, span in enumerate(np.diff(heights)):
            term = lambda radii: radii[i]**2 + radii[i]*radii[i+1] + radii[i+1]**2
            expect += math.pi / 3. * span * (term(outer) - (term(inner) if inner else 0.))
        self.assertAlmostEqual(fit.solid_volume, expect, places=6)
        self.assertAlmostEqual(fit.height, heights[-1] - heights[0])
        self.assertEqual(fit.hollow, inner is not None)

    def test_exact_native_conical_and_cylindrical_walls_share_a_through_bore(self):
        source = axial_fixture()
        before = source.geometry.pack()
        fit = fit_axial_mesh(source, .18)
        self.assert_geometry(fit, (4.,4.,6.,5.), (2.,2.,3.,3.), (0.,4.,9.,12.), cylinders=3, cones=3)
        axis = np.array((0., -math.sin(.63), math.cos(.63)))
        origin = np.array((13., -7., 26.))
        self.assertFalse(fit.solid.is_inside(tuple(origin + axis * 5.)))
        self.assertTrue(fit.solid.is_inside(tuple(origin + axis * 5. + (3., 0., 0.))))
        self.assertEqual(source.geometry.pack(), before)
        self.assertGreater(fit.mesh_volume, 0)
        self.assertGreater(fit.surface_bound, 0)
        self.assertLess(fit.surface_bound, .18)

    def test_solid_disc_caps_and_exact_duplicate_vertices_weld_without_changing_source(self):
        source = axial_fixture(outer=(4.,4.,6.,5.), inner=None, soup=True, defect='entire_reverse')
        fit = fit_axial_mesh(source, .16)
        self.assert_geometry(fit, (4.,4.,6.,5.), None, (0.,4.,9.,12.), cylinders=1, cones=2)
        self.assertTrue(fit.solid.is_inside((13., -7. - 5.*math.sin(.63), 26. + 5.*math.cos(.63))))

    def test_redundant_same_surface_rings_do_not_add_seams_to_the_result(self):
        source = axial_fixture(z=(0., 3., 6., 9.), outer=(4., 4., 4., 4.),
                               inner=(1., 1.5, 2., 2.5), rotate=False)
        fit = fit_axial_mesh(source, .15)
        self.assert_geometry(fit, (4.,4.,4.,4.), (1.,1.5,2.,2.5), (0.,3.,6.,9.), cylinders=1, cones=1)

    def test_rejects_bad_topology_or_unmatched_geometry_even_with_loose_tolerance(self):
        for defect, label in (('open', 'watertight'), ('reversed_one', 'orientation'),
                              ('twist', 'matching coaxial'), ('skew', 'matching coaxial')):
            with self.subTest(defect=defect), self.assertRaisesRegex(ValueError, label):
                fit_axial_mesh(axial_fixture(defect=defect), 100.)

    def test_bound_is_based_on_largest_angular_gap_and_cancellation_does_not_publish(self):
        source = axial_fixture(count=12, variation=.37)
        with self.assertRaisesRegex(ValueError, 'bound .* exceeds'):
            fit_axial_mesh(source, .1)
        result = fit_axial_mesh(source, .5)
        angles = np.arange(12) * math.tau / 12
        angles += .37 * np.sin(angles)
        exact_bound = 2. * 6. * math.sin(np.diff(np.r_[angles, math.tau]).max() / 4.)**2
        self.assertAlmostEqual(result.surface_bound, exact_bound, places=8)
        self.assertIsNone(fit_axial_mesh(source, .5, cancelled=lambda: True))
        for value in (True, float('nan'), 0., 1.e8, '0.5'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'allowed surface deviation'):
                fit_axial_mesh(source, value)
