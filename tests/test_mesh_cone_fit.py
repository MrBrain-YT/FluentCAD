"""A native cone must prove the cap, straight strips and explicit centered apex."""
from dataclasses import replace
from math import cos, pi
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_axial import MeshFitDeviationError
from UI.model.document_mesh_cone import fit_conical_mesh


def cone_fixture(radius=3., height=7., rings=(0., .4, .75), *, segments=24, placed=False,
                 misalign=0., bend=0., leaning=0., rim_angles=None, alternative=False, split=False):
    if rim_angles is None:
        angles = np.arange(segments, dtype=float) * (2. * pi / segments)
    else:
        angles = np.asarray(rim_angles)
        segments = len(angles)
    points, faces = [], []

    for k, fraction in enumerate(rings):
        phi = angles + (misalign if k == 1 else 0.)
        local_radius = radius * (1. - fraction) + (bend if k == 1 else 0.)
        points.extend((local_radius * np.cos(t), local_radius * np.sin(t), height * fraction) for t in phi)
    bottom = len(points)
    apex = bottom + 1
    points.extend(((0., 0., 0.), (leaning, 0., height)))
    for i in range(segments):
        j = (i + 1) % segments
        faces.append((bottom, j, i))
        for layer in range(len(rings) - 1):
            a, b = segments * layer + i, segments * layer + j
            c, d = a + segments, b + segments
            if alternative and (i + layer) % 2:
                faces.extend(((a, b, c), (b, d, c)))
            else:
                faces.extend(((a, b, d), (a, d, c)))
        a, b = (len(rings) - 1) * segments + i, (len(rings) - 1) * segments + j
        faces.append((a, b, apex))
    frame = cad.Pos(31., -7., 13.) * cad.Rot(24., 37., -12.) if placed else cad.Location()
    transform = frame.wrapped.Transformation()
    matrix = np.array([[transform.Value(i, j) for j in (1, 2, 3, 4)] for i in (1, 2, 3)])
    points = np.asarray(points) @ matrix[:, :3].T + matrix[:, 3]
    facets = np.asarray(faces, dtype='<u4')
    if split:
        points = points[facets.ravel()]
        facets = np.arange(len(points), dtype='<u4').reshape(-1, 3)
    geometry = TriangleGeometry(points.astype('<f8').tobytes(), facets.tobytes())
    return MeshBody(uuid4().hex, 'Conical scan', geometry)


def changed(source, points=None, faces=None):
    points = source.geometry.points if points is None else points
    faces = source.geometry.faces if faces is None else faces
    return replace(source, geometry=TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(),
                                                     np.asarray(faces, dtype='<u4').tobytes()))


class ConeMeshFitTest(unittest.TestCase):
    def test_exact_native_cone_uses_real_cap_and_apex_under_world_rotation(self):
        source = cone_fixture(placed=True, alternative=True, split=True)
        immutable = source.geometry.pack()
        fit = fit_conical_mesh(source, .03)
        self.assertAlmostEqual(fit.radius, 3.)
        self.assertAlmostEqual(fit.height, 7.)
        self.assertAlmostEqual(fit.solid_volume, 21. * pi)
        np.testing.assert_allclose(fit.apex, source.geometry.points[-1], atol=1e-10)
        np.testing.assert_allclose(fit.base_center, (31., -7., 13.), atol=1e-10)
        self.assertCountEqual([face.geom_type for face in fit.solid.faces()], [cad.GeomType.CONE, cad.GeomType.PLANE])
        self.assertEqual(fit.rings, 3)
        self.assertGreater(fit.solid_volume, fit.mesh_volume)
        self.assertEqual(source.geometry.pack(), immutable)

    def test_one_ring_fan_and_reversed_winding_do_not_need_a_truncated_tip(self):
        source = cone_fixture(rings=(0.,), segments=16)
        flipped = changed(source, faces=source.geometry.faces[:, [0, 2, 1]])
        fit = fit_conical_mesh(flipped, .06)
        self.assertEqual(fit.rings, 1)
        self.assertAlmostEqual(fit.radius, 3.)
        self.assertAlmostEqual(fit.height, 7.)

    def test_bound_counts_largest_missing_angle_and_not_only_vertex_residual(self):
        steps = np.arange(24, dtype=float) * (2. * pi / 24)
        angles = np.delete(steps, [1, 2])
        source = cone_fixture(rim_angles=angles)
        sag = 3. * (1. - cos(pi / 8.))
        with self.assertRaises(MeshFitDeviationError) as error:
            fit_conical_mesh(source, sag - .01)
        self.assertGreater(error.exception.bound, sag)
        self.assertAlmostEqual(error.exception.bound, sag, places=5)
        fit = fit_conical_mesh(source, sag + .01)
        self.assertAlmostEqual(fit.solid_volume, 21. * pi)

    def test_off_center_apex_twisted_rim_nonlinear_profile_and_hole_are_not_cones(self):
        good = cone_fixture()
        for mesh, reason in ((cone_fixture(leaning=.02), 'centered apex'),
                             (cone_fixture(misalign=.04), 'centered apex'),
                             (cone_fixture(bend=.08), 'centered apex'),
                             (changed(good, faces=good.geometry.faces[1:]), 'watertight')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                fit_conical_mesh(mesh, 100.)

    def test_bad_tolerance_and_cancel_never_publish_native_geometry(self):
        source = cone_fixture()
        self.assertIsNone(fit_conical_mesh(source, 1., cancelled=lambda: True))
        for value in (True, -1., float('inf')):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'allowed surface deviation'):
                fit_conical_mesh(source, value)
