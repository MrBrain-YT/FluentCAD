import math
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_tube import fit_mesh_tube


def tube_mesh(n=24, skew=0., uneven=0., bottom=(2., 4.)):
    angles = np.arange(n) * math.tau / n
    angles += uneven * np.sin(angles)
    layers = []
    for radius, height, shift in ((2., 6., 0.), (4., 6., 0.), (bottom[0], 0., skew), (bottom[1], 0., 0.)):
        layers.append(np.column_stack((radius * np.cos(angles) + shift, radius * np.sin(angles),
                                       np.full(n, height))))
    points = np.concatenate(layers)
    angle = .67
    rotation = np.array([[1., 0., 0.], [0., math.cos(angle), -math.sin(angle)],
                         [0., math.sin(angle), math.cos(angle)]])
    points = points @ rotation.T + [3., -11., 13.]
    faces = []
    for a, b in ((0, 1), (1, 3), (3, 2), (2, 0)):
        for i in range(n):
            j = (i + 1) % n
            faces.extend(((n*a+i, n*b+i, n*b+j), (n*a+i, n*b+j, n*a+j)))
    return MeshBody(uuid4().hex, 'Tube', TriangleGeometry(points.astype('<f8').tobytes(),
                                                        np.asarray(faces, dtype='<u4').tobytes()))


class MeshTubeTest(unittest.TestCase):
    def test_rotated_tube_recovers_open_bore_and_tolerance_is_whole_surface(self):
        source = tube_mesh()
        before = source.geometry.pack()
        fit = fit_mesh_tube(source, .04)
        self.assertAlmostEqual(fit.inner, 2.)
        self.assertAlmostEqual(fit.outer, 4.)
        self.assertAlmostEqual(fit.height, 6.)
        self.assertAlmostEqual(fit.solid_volume, math.pi * (16. - 4.) * 6.)
        self.assertEqual(sum(face.geom_type == cad.GeomType.CYLINDER for face in fit.solid.faces()), 2)
        self.assertAlmostEqual(fit.surface_bound, 4. * (1. - math.cos(math.pi / 24.)), places=8)
        with self.assertRaisesRegex(ValueError, 'deviation bound'):
            fit_mesh_tube(source, .03)
        self.assertEqual(source.geometry.pack(), before)

    def test_tapered_tube_proves_coaxial_inner_and_outer_wall_at_both_ends(self):
        for bottom in ((2.5, 6.), (2., 6.)):
            with self.subTest(bottom=bottom):
                source = tube_mesh(bottom=bottom, uneven=.25)
                original = source.geometry.pack()
                fit = fit_mesh_tube(source, .09, tapered=True)
                end_radii = sorted([(fit.inner, fit.outer), (fit.inner_other_mm, fit.outer_other_mm)])
                np.testing.assert_allclose(end_radii, sorted([(2., 4.), bottom]), atol=1.e-7)
                types = [face.geom_type for face in fit.solid.faces()]
                self.assertEqual(types.count(cad.GeomType.CONE), 2 if bottom[0] != 2. else 1)
                self.assertEqual(types.count(cad.GeomType.CYLINDER), 0 if bottom[0] != 2. else 1)
                self.assertEqual(types.count(cad.GeomType.PLANE), 2)
                self.assertAlmostEqual(fit.height, 6.)
                inside, outside = bottom
                self.assertAlmostEqual(fit.solid_volume, 2. * math.pi * (
                    16. + 4. * outside + outside ** 2 - 4. - 2. * inside - inside ** 2))
                angles = np.arange(25) * math.tau / 24
                gap = np.diff(angles + .25 * np.sin(angles)).max()
                self.assertAlmostEqual(fit.surface_bound, outside * (1. - math.cos(gap / 2.)), places=8)
                with self.assertRaisesRegex(ValueError, 'deviation bound'):
                    fit_mesh_tube(source, .04, tapered=True)
                with self.assertRaisesRegex(ValueError, 'coaxial'):
                    fit_mesh_tube(source, .09)
                self.assertEqual(source.geometry.pack(), original)
        with self.assertRaisesRegex(ValueError, 'coaxial'):
            fit_mesh_tube(tube_mesh(bottom=(2.5, 6.), skew=.1), .5, tapered=True)

    def test_eccentric_bore_is_not_silently_rebuilt_as_coaxial(self):
        with self.assertRaisesRegex(ValueError, 'coaxial'):
            fit_mesh_tube(tube_mesh(skew=.1), .5)

    def test_nonuniform_matched_rings_use_the_largest_actual_gap(self):
        source = tube_mesh(uneven=.35)
        fit = fit_mesh_tube(source, .1)
        angles = np.arange(25) * math.tau / 24
        gap = np.diff(angles + .35 * np.sin(angles)).max()
        self.assertAlmostEqual(fit.surface_bound, 4. * (1. - math.cos(gap / 2)), places=8)
        self.assertAlmostEqual(fit.solid_volume, 72. * math.pi)
        with self.assertRaisesRegex(ValueError, 'deviation bound'):
            fit_mesh_tube(source, .045)
