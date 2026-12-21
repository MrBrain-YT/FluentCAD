"""A polygonal prism preserves its exact concavity and every through-opening."""
from dataclasses import replace
import unittest
from uuid import uuid4

import build123d as cad
import numpy as np

from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.document_mesh_polygonal_prism import fit_polygonal_prism
from UI.model.document_mesh_tessellate import tessellate_solid_groups


_OUTER = [(0., 0.), (12., 0.), (12., 4.), (5., 4.), (5., 11.), (0., 11.)]
_HOLES = [[(1., 1.), (1., 3.), (3., 3.), (3., 1.)],
          [(7., 1.), (7., 2.), (10., 2.), (10., 1.)]]


def polygon_fixture(*, placed=False, area_holes=True, name='L-section', height=5.):
    def polygon(path):
        return cad.Wire.make_polygon([(x, y, 0.) for x, y in path], close=True)
    profile = cad.Face(polygon(_OUTER), [polygon(loop) for loop in _HOLES] if area_holes else [])
    solid = cad.Solid.extrude(profile, (0., 0., height))
    if placed:
        solid = solid.moved(cad.Pos(31., -7., 13.) * cad.Rot(20., -15., 22.))
    geometry, groups = tessellate_solid_groups(solid, 0, 'standard')
    return MeshBody(uuid4().hex, name, geometry, face_groups=groups)


def refit_geometry(source, *, points=None, faces=None, preserve_groups=False):
    points = source.geometry.points if points is None else points
    faces = source.geometry.faces if faces is None else faces
    geo = TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(), np.asarray(faces, dtype='<u4').tobytes())
    return replace(source, geometry=geo, face_groups=source.face_groups if preserve_groups else b'')


class PolygonPrismMeshTest(unittest.TestCase):
    def test_exact_concavity_and_two_rectangular_voids_under_world_transform(self):
        mesh = polygon_fixture(placed=True)
        immutable = mesh.geometry.pack()
        result = fit_polygonal_prism(mesh, .04)
        self.assertAlmostEqual(result.height, 5., places=6)
        self.assertAlmostEqual(result.solid_volume, 380., places=5)
        self.assertAlmostEqual(result.mesh_volume, 380., places=5)
        self.assertEqual(result.outer_sides, 6)
        self.assertEqual(result.openings, (4, 4))
        self.assertEqual(len(result.solid.faces()), 16)
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in result.solid.faces()))
        self.assertLess(result.surface_bound, 1.e-6)
        self.assertEqual(mesh.geometry.pack(), immutable)

    def test_reversed_winding_and_no_through_openings_are_supported(self):
        mesh = polygon_fixture(area_holes=False)
        source = refit_geometry(mesh, faces=mesh.geometry.faces[:, [0, 2, 1]], preserve_groups=True)
        result = fit_polygonal_prism(source, .01)
        self.assertEqual(result.openings, ())
        self.assertEqual(result.outer_sides, 6)
        self.assertAlmostEqual(result.solid_volume, 415.)
        self.assertEqual(len(result.solid.faces()), 8)

    def test_sheared_and_open_profiles_are_not_rebuilt_as_straight_solid(self):
        mesh = polygon_fixture()
        points = mesh.geometry.points.copy()
        points[points[:, 2] > 4., 0] += .4
        with self.assertRaisesRegex(ValueError, 'matching planar end profiles'):
            fit_polygonal_prism(refit_geometry(mesh, points=points), 10.)
        with self.assertRaisesRegex(ValueError, 'watertight'):
            fit_polygonal_prism(refit_geometry(mesh, faces=mesh.geometry.faces[2:]), 10.)

    def test_exact_native_holes_are_empty_in_the_middle_not_just_top_face_marks(self):
        result = fit_polygonal_prism(polygon_fixture(), .05)
        for hole in ((2., 2., 2.5), (8., 1.5, 2.5), (10., 8., 2.5)):
            probe = cad.Box(.2, .2, .2).translate(hole)
            volume = sum(solid.volume for solid in (result.solid & probe).solids())
            self.assertAlmostEqual(volume, 0.)
        probe = cad.Box(.2, .2, .2).translate((4., 5., 2.5))
        self.assertAlmostEqual((result.solid & probe).volume, .008)

    def test_cancel_and_invalid_tolerances_have_no_result(self):
        mesh = polygon_fixture()
        self.assertIsNone(fit_polygonal_prism(mesh, .03, cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'allowed surface deviation'):
            fit_polygonal_prism(mesh, float('nan'))
