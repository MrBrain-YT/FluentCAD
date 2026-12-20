"""Checked planar prism recovery and native cylindrical bore coverage."""

import math
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_cap import _directed_boundary
from UI.model.document_mesh_contours import triangulate_cut_loops
from UI.model.document_mesh_prism_fit import fit_prism_mesh


def prism_fixture(*, bores=(((-3., 0.), 1.4), ((3., 1.), 1.25)), count=18, variation=.17,
                  outline=((-7., -4.), (0., -4.), (7., -4.), (7., 4.), (-7., 4.)),
                  rotated=True, top_shift=0., height=7.):
    angles = np.arange(count) * math.tau / count
    angles += variation * np.sin(angles)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    loops = [np.asarray(outline)] + [np.asarray(center) + radius * directions[::-1] for center, radius in bores]
    positions = np.vstack(loops)
    n = len(positions)
    base = np.column_stack((positions, np.zeros(n)))
    top = np.column_stack((positions + (top_shift, 0.), np.full(n, height)))
    points = np.vstack((base, top))
    faces = []
    first = 0
    for ring in loops:
        slots = np.arange(first, first + len(ring))
        for a, b in zip(slots, np.roll(slots, -1), strict=True):
            faces.extend(((a, b, b+n), (a, b+n, a+n)))
        first += len(ring)
    walls = np.asarray(faces)
    boundary = _directed_boundary(walls, len(points))
    for mask in (boundary[:, 0] < n, boundary[:, 0] >= n):
        cap = triangulate_cut_loops(points, boundary[mask], 2)
        faces.extend(cap)
    if rotated:
        cosine, sine = math.cos(.48), math.sin(.48)
        rotation = np.array(((cosine, 0., -sine), (0., 1., 0.), (sine, 0., cosine)))
        points = points @ rotation.T + (4., 7., -3.)
    return MeshBody(uuid4().hex, 'Prism mesh',
                    TriangleGeometry(points.astype('<f8').tobytes(),
                                     np.asarray(faces, dtype='<u4').tobytes()))


class PrismMeshTest(unittest.TestCase):
    def test_exact_rectangular_stock_and_two_bores_with_an_extra_collinear_vertex(self):
        source = prism_fixture()
        before = source.geometry.pack()
        result = fit_prism_mesh(source, .1)
        self.assertEqual(result.sides, 4)
        self.assertAlmostEqual(result.height, 7.)
        self.assertEqual(sorted(round(row.diameter, 8) for row in result.bores), [2.5, 2.8])
        types = [face.geom_type for face in result.solid.faces()]
        self.assertEqual(types.count(cad.GeomType.CYLINDER), 2)
        self.assertEqual(types.count(cad.GeomType.PLANE), 6)
        self.assertAlmostEqual(result.solid.volume, 7. * (14.*8. - math.pi * (1.4**2 + 1.25**2)), places=6)
        self.assertLess(result.solid_volume, result.mesh_volume)
        self.assertEqual(source.geometry.pack(), before)
        self.assertGreater(result.surface_bound, 0.)
        with self.assertRaisesRegex(ValueError, 'bound .* exceeds'):
            fit_prism_mesh(source, .001)

    def test_convex_nonrectangular_outline_needs_no_guessed_round_sections(self):
        s = 1.
        points = tuple((5. * math.cos(k * math.tau / 5.), 5. * math.sin(k * math.tau / 5.))
                       for k in range(5))
        source = prism_fixture(outline=points, bores=(), height=s)
        result = fit_prism_mesh(source, 1.e-6)
        self.assertEqual(result.sides, 5)
        self.assertEqual(result.bores, ())
        self.assertAlmostEqual(result.height, s)
        self.assertAlmostEqual(result.solid_volume, 5 / 2. * 25. * math.sin(math.tau / 5.))
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in result.solid.faces()))

    def test_leaning_bores_and_concave_stock_do_not_turn_into_valid_prisms(self):
        with self.assertRaisesRegex(ValueError, 'exact convex outline'):
            fit_prism_mesh(prism_fixture(top_shift=.08), 1.)
        with self.assertRaisesRegex(ValueError, 'exact convex outline'):
            fit_prism_mesh(prism_fixture(bores=(), outline=((-5., -4.), (5., -4.), (1., 0.),
                                                           (5., 4.), (-5., 4.))), 1.)
        with self.assertRaisesRegex(ValueError, 'exact convex outline'):
            fit_prism_mesh(prism_fixture(count=6), 1.)

    def test_cancellation_and_limits_require_no_mesh_edits(self):
        source = prism_fixture()
        self.assertIsNone(fit_prism_mesh(source, .1, cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'allowed surface deviation'):
            fit_prism_mesh(source, -1.)
