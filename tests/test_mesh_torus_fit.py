"""A toroidal reconstruction verifies both periodic seams and triangle interiors."""
from dataclasses import replace
from math import pi
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_torus import fit_toroidal_mesh


def torus_fixture(major=5., minor=1., u_count=24, v_count=12, *, placed=False, split=False,
                  meridian_phase=.21, twist=False, elliptical=1., irregular=False, displaced=False):
    u = np.arange(u_count, dtype=float) * (2. * pi / u_count) + .13
    v = np.arange(v_count, dtype=float) * (2. * pi / v_count) + meridian_phase
    if irregular:
        u[0] += .04
    chart = []
    for phi in v:
        for theta in u:
            r = major + minor * np.cos(phi)
            chart.append((r * np.cos(theta), r * np.sin(theta), minor * elliptical * np.sin(phi)))
    points = np.asarray(chart)
    if displaced:
        points[12, 0] += .015
    if placed:
        matrix = (cad.Pos(48., -8., 26.) * cad.Rot(23., -31., 17.)).wrapped.Transformation()
        rows = np.array([[matrix.Value(i, j) for j in (1, 2, 3, 4)] for i in (1, 2, 3)])
        points = points @ rows[:, :3].T + rows[:, 3]
    facets = []
    for j in range(v_count):
        for i in range(u_count):
            nxt = (i + 1) % u_count
            skip = 1 if twist and j == v_count - 1 else 0
            above = ((j + 1) % v_count) * u_count
            a, b = j * u_count + i, j * u_count + nxt
            c, d = above + (nxt + skip) % u_count, above + (i + skip) % u_count
            if (i + j) % 2:
                facets.extend(((a, b, d), (b, c, d)))
            else:
                facets.extend(((a, b, c), (a, c, d)))
    faces = np.asarray(facets, dtype='<u4')
    if split:
        points = points[faces.ravel()]
        faces = np.arange(len(points), dtype='<u4').reshape(-1, 3)
    geometry = TriangleGeometry(points.astype('<f8').tobytes(), faces.tobytes())
    return MeshBody(uuid4().hex, 'Toroidal scan', geometry)


def refaced(asset, faces):
    return replace(asset, geometry=TriangleGeometry(asset.geometry.coordinates, np.asarray(faces, dtype='<u4').tobytes()))


class ToroidalMeshFitTest(unittest.TestCase):
    def test_native_torus_from_rotated_translated_regular_grid_and_duplicate_vertices(self):
        source = torus_fixture(placed=True, split=True)
        packed = source.geometry.pack()
        result = fit_toroidal_mesh(source, .2)
        np.testing.assert_allclose(result.center, (48., -8., 26.), atol=1e-10)
        self.assertAlmostEqual(result.major_radius, 5.)
        self.assertAlmostEqual(result.minor_radius, 1.)
        self.assertAlmostEqual(result.solid_volume, 10. * pi ** 2)
        self.assertEqual((result.major_stations, result.minor_stations), (24, 12))
        self.assertEqual([face.geom_type for face in result.solid.faces()], [cad.GeomType.TORUS])
        self.assertEqual(source.geometry.pack(), packed)

    def test_bound_charges_interpolation_over_the_largest_cells_and_both_periods(self):
        coarse = torus_fixture(u_count=12, v_count=8)
        fine = torus_fixture(u_count=28, v_count=18)
        large = fit_toroidal_mesh(coarse, 1.)
        small = fit_toroidal_mesh(fine, .2)
        self.assertLess(small.surface_bound, large.surface_bound * .33)
        du, dv = pi / 6., pi / 4.
        nominal = (6. * du ** 2 + 2. * du * dv + dv ** 2) / 8.
        self.assertAlmostEqual(large.surface_bound, nominal, places=7)
        with self.assertRaises(MeshFitDeviationError) as error:
            fit_toroidal_mesh(coarse, nominal * .75)
        self.assertAlmostEqual(error.exception.bound, large.surface_bound)
        self.assertAlmostEqual(small.solid_volume, large.solid_volume)

    def test_tilted_or_irregular_geometry_and_twisted_seam_are_refused(self):
        for mesh in (torus_fixture(elliptical=.95), torus_fixture(irregular=True),
                     torus_fixture(twist=True), torus_fixture(displaced=True)):
            with self.subTest(asset=mesh.identity), self.assertRaisesRegex(ValueError, 'regular|periodic'):
                fit_toroidal_mesh(mesh, 20.)

    def test_open_duplicate_reversed_and_cancel_have_explicit_results(self):
        mesh = torus_fixture(u_count=12, v_count=8)
        with self.assertRaisesRegex(ValueError, 'watertight'):
            fit_toroidal_mesh(refaced(mesh, mesh.geometry.faces[1:]), 1.)
        repeated = refaced(mesh, np.vstack((mesh.geometry.faces, mesh.geometry.faces[[0]])))
        with self.assertRaisesRegex(ValueError, 'distinct'):
            fit_toroidal_mesh(repeated, 1.)
        reverse = refaced(mesh, mesh.geometry.faces[:, [0, 2, 1]])
        self.assertAlmostEqual(fit_toroidal_mesh(reverse, 1.).solid_volume, 10. * pi ** 2)
        self.assertIsNone(fit_toroidal_mesh(mesh, 1., cancelled=lambda: True))
