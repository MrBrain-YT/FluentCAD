import unittest

import build123d as cad
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES, convert_faceted_mesh
from UI.model.document_mesh_tessellate import tessellate_solid_groups

_POINTS = np.asarray(((0., 0., 0.), (2., 0., 0.), (0., 3., 0.), (0., 0., 4.)))
_FACES = np.asarray(((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)))


def mesh(points=_POINTS, faces=_FACES):
    return TriangleGeometry(np.asarray(points, dtype='<f8').tobytes(), np.asarray(faces, dtype='<u4').tobytes())


class FacetedMeshTest(unittest.TestCase):
    def test_exact_volume_winding_and_translated_coordinates(self):
        translation = np.asarray((1e6, -2e6, 414.0))
        geometry = mesh(_POINTS + translation, _FACES[:, ::-1])
        original = geometry.pack()
        solid = convert_faceted_mesh(geometry)
        self.assertTrue(solid.is_valid)
        self.assertAlmostEqual(solid.volume, 4.)
        self.assertEqual((len(solid.faces()), len(solid.edges()), len(solid.vertices())), (4, 6, 4))
        self.assertTrue(all(face.geom_type == cad.GeomType.PLANE for face in solid.faces()))
        self.assertTrue(np.allclose(tuple(solid.center()), translation + (.5, .75, 1.), rtol=0., atol=1.e-8))
        self.assertEqual(geometry.pack(), original)

    def test_split_input_vertices_are_welded_only_at_identical_points(self):
        geometry = mesh(_POINTS[_FACES].reshape(-1, 3), np.arange(12).reshape(-1, 3))
        solid = convert_faceted_mesh(geometry)
        self.assertEqual(len(solid.vertices()), 4)

    def test_cad_box_round_trip_preserves_facets_not_analytic_patches(self):
        geometry, _ = tessellate_solid_groups(cad.Box(2., 3., 4.), 0, 'standard')
        solid = convert_faceted_mesh(geometry)
        self.assertEqual(len(solid.faces()), 12)
        self.assertAlmostEqual(solid.volume, 24.)

    def test_open_inconsistent_duplicate_and_disjoint_shells_are_rejected(self):
        changed = _FACES.copy()
        changed[0] = changed[0, ::-1]
        near = _POINTS.copy()
        near[0, 0] += 1.e-8
        split = _POINTS[_FACES].reshape(-1, 3)
        split[0, 0] += near[0, 0]
        cases = (
            mesh(_POINTS, _FACES[:-1]),
            mesh(_POINTS, changed),
            mesh(_POINTS, np.vstack((_FACES, _FACES[0]))),
            mesh(np.vstack((_POINTS, _POINTS + 10.)), np.vstack((_FACES, _FACES + 4))),
            mesh(split, np.arange(12).reshape(-1, 3)),
        )
        for value in cases:
            with self.subTest(triangles=value.triangle_count), self.assertRaises(ValueError):
                convert_faceted_mesh(value)

    def test_bounded_work_and_cancellation(self):
        with self.assertRaisesRegex(ValueError, '1200'):
            convert_faceted_mesh(mesh(_POINTS, np.repeat(_FACES[:1], MAX_FACETED_TRIANGLES + 1, axis=0)))
        self.assertIsNone(convert_faceted_mesh(mesh(), cancelled=lambda: True))
        calls = iter((False, False, True))
        self.assertIsNone(convert_faceted_mesh(mesh(), cancelled=lambda: next(calls)))
