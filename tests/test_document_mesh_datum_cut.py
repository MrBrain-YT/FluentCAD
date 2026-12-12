import unittest

import build123d as cad
import numpy as np

from UI.model.document_mesh import TriangleGeometry
from UI.model.document_mesh_cut import DatumCutFrame, cut_mesh_copy
from UI.model.document_mesh_tessellate import tessellate_solid_mesh
from UI.model.mesh_diagnostics import diagnose_mesh


class DatumMeshCutTest(unittest.TestCase):
    def setUp(self):
        angle = .58
        x = (np.cos(angle), 0., -np.sin(angle))
        z = (np.sin(angle), 0., np.cos(angle))
        self.frame = DatumCutFrame((33., -17., 43.), x, z)
        self.origin, self.basis = self.frame.basis()
        local = tessellate_solid_mesh(cad.Box(8., 10., 14.), 0, 'standard')
        world = self.origin + local.points @ self.basis.T
        self.mesh = TriangleGeometry(world.astype('<f8').tobytes(), local.indices)

    def distance(self, points):
        return (points - self.origin) @ self.basis[:, 2]

    def test_tilted_cut_preserves_source_vertices_and_exact_shared_world_seam(self):
        before = self.mesh.pack()
        offset = .7
        (positive, first), (negative, second) = cut_mesh_copy(self.mesh, self.frame, offset)
        self.assertEqual((positive, negative), (1, -1))
        self.assertTrue((self.distance(first.points) >= offset - 1e-10).all())
        self.assertTrue((self.distance(second.points) <= offset + 1e-10).all())
        seams = [{tuple(point) for point in side.points[np.isclose(self.distance(side.points), offset)]}
                 for side in (first, second)]
        self.assertEqual(len(seams[0]), 8)
        self.assertEqual(seams[0], seams[1])
        for side in (first, second):
            self.assertEqual(diagnose_mesh(side).boundary_edges, 8)
        retained = {tuple(point) for side in (first, second) for point in side.points}
        self.assertTrue(set(map(tuple, self.mesh.points)) <= retained)
        self.assertEqual(cut_mesh_copy(self.mesh, self.frame, offset, 'positive'), ((1, first),))
        self.assertEqual(self.mesh.pack(), before)
        self.assertIsNone(cut_mesh_copy(self.mesh, self.frame, offset, cancelled=lambda: True))

    def test_filled_tilted_cut_keeps_positive_volume_and_cap_face_orientation(self):
        offset = .7
        sides = cut_mesh_copy(self.mesh, self.frame, offset, fill=True)
        for sign, body in sides:
            with self.subTest(sign=sign):
                a, b, c = (body.points[body.faces] - self.origin).transpose(1, 0, 2)
                actual = np.einsum('ij,ij->', a, np.cross(b, c)) / 6.
                self.assertAlmostEqual(actual, 8. * 10. * (7. - sign * offset), places=8)
                self.assertFalse(diagnose_mesh(body).issues)
                triangles = body.points[body.faces]
                cap = triangles[np.isclose(self.distance(triangles), offset).all(axis=1)]
                normal = np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0])
                self.assertGreater(len(cap), 1)
                self.assertTrue(((normal @ self.basis[:, 2]) * sign < 0.).all())

    def test_tilted_cap_keeps_hole_and_known_material_area(self):
        local = tessellate_solid_mesh(cad.Box(10., 8., 4.) - cad.Box(3., 2., 8.), 0, 'standard')
        world = self.origin + local.points @ self.basis.T
        source = TriangleGeometry(world.astype('<f8').tobytes(), local.indices)
        for _, body in cut_mesh_copy(source, self.frame, .3, fill=True):
            self.assertFalse(diagnose_mesh(body).issues)
            triangles = body.points[body.faces]
            cap = triangles[np.isclose(self.distance(triangles), .3).all(axis=1)]
            area = np.linalg.norm(np.cross(cap[:, 1] - cap[:, 0], cap[:, 2] - cap[:, 0]), axis=1).sum() / 2
            self.assertAlmostEqual(area, 10. * 8. - 3. * 2., places=8)
            centers = (cap.mean(axis=1) - self.origin) @ self.basis
            self.assertFalse(((np.abs(centers[:, 0]) < 1.5) & (np.abs(centers[:, 1]) < 1.)).any())

    def test_planar_face_witness_keeps_location_and_outward_normal(self):
        part = cad.Pos(3., -4., 7.) * cad.Rot(12., 31., -8.) * cad.Box(4., 6., 8.)
        face = min(part.faces(), key=lambda item: item.center().Z)
        frame = DatumCutFrame.from_planar_face(face)
        origin, basis = frame.basis()
        np.testing.assert_allclose(origin, tuple(face.center()), atol=1.e-10)
        np.testing.assert_allclose(basis[:, 2], tuple(face.normal_at()), atol=1.e-10)
        for vertex in face.vertices():
            self.assertAlmostEqual(np.dot(np.asarray(tuple(vertex.center())) - origin, basis[:, 2]), 0., places=10)
        curved = next(item for item in cad.Cylinder(2., 6.).faces() if item.geom_type == cad.GeomType.CYLINDER)
        self.assertIsNone(DatumCutFrame.from_planar_face(curved))

    def test_invalid_frame_or_non_crossing_offset_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'construction plane'):
            cut_mesh_copy(self.mesh, DatumCutFrame((0, 0, 0), (1, 0, 1), (0, 0, 1)), 0.)
        with self.assertRaisesRegex(ValueError, 'crosses'):
            cut_mesh_copy(self.mesh, self.frame, 100.)
