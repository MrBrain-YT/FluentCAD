"""A native sphere fit must certify tessellation, not just fit its vertices."""
from dataclasses import replace
import math
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np
from scipy.spatial import ConvexHull

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_sphere import _min_triangle_radius, _radial_coverage, fit_spherical_mesh


def sphere_fixture(center=(45., -27., 18.), radius=1., *, subdivide=False, axes=(1., 1., 1.)):
    phi = (1. + math.sqrt(5.)) / 2.
    points = []
    for i in (-1., 1.):
        for j in (-phi, phi):
            points.extend(((0., i, j), (j, 0., i), (i, j, 0.)))
    unit = np.asarray(points, dtype=np.float64)
    unit /= np.linalg.norm(unit, axis=1)[:, None]
    if subdivide:
        faces = ConvexHull(unit).simplices
        edges = np.unique(np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]),
                                   axis=1), axis=0)
        midpoints = unit[edges].sum(axis=1)
        midpoints /= np.linalg.norm(midpoints, axis=1)[:, None]
        unit = np.vstack((unit, midpoints))
    points = unit * radius * np.asarray(axes) + np.asarray(center)
    hull = ConvexHull(points)
    faces = hull.simplices.copy()
    inv = np.einsum('ij,ij->i', np.cross(points[faces[:, 1]] - points[faces[:, 0]],
                                         points[faces[:, 2]] - points[faces[:, 0]]), hull.equations[:, :3]) < 0.
    faces[inv] = faces[inv][:, [0, 2, 1]]
    return MeshBody(uuid4().hex, 'Spherical scan', TriangleGeometry(
        points.astype('<f8').tobytes(), faces.astype('<u4').tobytes()))


def refaced(source, faces):
    return replace(source, geometry=TriangleGeometry(source.geometry.coordinates,
                                                     np.asarray(faces, dtype='<u4').tobytes()))


class SphereMeshFitTest(unittest.TestCase):
    def test_exact_native_sphere_and_certified_coarse_interior_triangle_deviation(self):
        source = sphere_fixture(radius=3.)
        packed = source.geometry.pack()
        fit = fit_spherical_mesh(source, .65)
        np.testing.assert_allclose(fit.center, (45., -27., 18.), atol=1e-10, rtol=0.)
        self.assertAlmostEqual(fit.radius, 3.)
        self.assertAlmostEqual(fit.solid_volume, 36. * math.pi)
        self.assertEqual([face.geom_type for face in fit.solid.faces()], [cad.GeomType.SPHERE])
        self.assertLess(fit.mesh_volume, fit.solid_volume)
        triangle = source.geometry.points[source.geometry.faces[0]]
        centroid = triangle.mean(axis=0)
        sag = 3. - np.linalg.norm(centroid - np.asarray(fit.center))
        self.assertGreater(fit.surface_bound, sag)
        self.assertAlmostEqual(fit.surface_bound, sag, places=7)
        with self.assertRaises(MeshFitDeviationError) as error:
            fit_spherical_mesh(source, .5)
        self.assertAlmostEqual(error.exception.limit, .5)
        self.assertAlmostEqual(error.exception.bound, fit.surface_bound, places=8)
        self.assertEqual(source.geometry.pack(), packed)

    def test_subdivision_improves_bound_without_resizing_and_reversed_winding_is_safe(self):
        coarse = fit_spherical_mesh(sphere_fixture(), .25)
        source = sphere_fixture(subdivide=True)
        reversed_shell = refaced(source, source.geometry.faces[:, [0, 2, 1]])
        fine = fit_spherical_mesh(reversed_shell, .08)
        self.assertAlmostEqual(fine.radius, coarse.radius)
        self.assertLess(fine.surface_bound, coarse.surface_bound * .4)

    def test_open_duplicate_ellipsoid_and_surfacelike_sampling_are_not_accepted(self):
        source = sphere_fixture(subdivide=True)
        faces = source.geometry.faces
        for mesh, reason in ((refaced(source, faces[:-1]), 'watertight'),
                             (refaced(source, np.vstack((faces, faces[[0]]))), 'distinct'),
                             (sphere_fixture(axes=(1., .98, 1.)), 'common sphere')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                fit_spherical_mesh(mesh, 500.)

    def test_negative_or_missing_angular_coverage_is_rejected(self):
        source = sphere_fixture()
        points = source.geometry.points - np.array((45., -27., 18.))
        faces = source.geometry.faces
        with self.assertRaisesRegex(ValueError, 'common sphere'):
            _radial_coverage(points, faces[:-1])
        folded = faces.copy()
        folded[0] = folded[0, [0, 2, 1]]
        with self.assertRaisesRegex(ValueError, 'common sphere'):
            _radial_coverage(points, folded)
        with self.assertRaisesRegex(ValueError, 'common sphere'):
            _radial_coverage(points, np.vstack((faces, faces)))

    def test_radial_min_checks_triangle_interior_and_a_separate_edge_case(self):
        triangles = np.asarray(((1., 0., 1.), (-1., 0., 1.), (0., 2., 1.),
                                (2., .1, 0.), (0., .1, 1.), (0., .1, -1.)))
        self.assertAlmostEqual(_min_triangle_radius(triangles, [[0, 1, 2]], 2.), 1.)
        self.assertAlmostEqual(_min_triangle_radius(triangles, [[3, 4, 5]], 2.), .1)

    def test_cancel_before_or_during_validation_and_bad_tolerance_never_build(self):
        source = sphere_fixture()
        self.assertIsNone(fit_spherical_mesh(source, .3, cancelled=lambda: True))
        calls = iter((False, True))
        self.assertIsNone(fit_spherical_mesh(source, .3, cancelled=lambda: next(calls)))
        for limit in (None, float('nan'), 0., True):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, 'allowed surface deviation'):
                fit_spherical_mesh(source, limit)
