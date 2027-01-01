"""Full-resolution STEP meshing of planar faces with circular holes."""
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model import step_meshing
from UI.model.ModelConverter import _bulk_triangulation


def plate():
    solid = cad.Box(20, 10, 2)
    for x in (-5, 5):
        solid -= cad.Pos(x, 0, 0) * cad.Cylinder(2, 4)
    return cad.Compound([solid])


def triangles(entity):
    face = TopoDS.Face_s(entity)
    poly = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    return _bulk_triangulation(face, poly, True)


class StepPlanarMeshTest(unittest.TestCase):
    def test_dense_hole_boundaries_skip_experimental_pass(self):
        # Two complete circles sampled at .01 rad yield over 2,048
        # boundary nodes, even though there are only three wires.
        part = plate()
        faces = part.entities('Face')
        with patch.object(step_meshing, '_discretize', wraps=step_meshing._discretize) as attempt:
            self.assertFalse(step_meshing.mesh_assembly(part.wrapped, faces, .001, .01))
        attempt.assert_not_called()
        part.mesh(.001, .01)
        holes = [triangles(face) for face in faces if face.NbChildren() == 3]
        self.assertEqual(len(holes), 2)
        for xyz, tri, _ in holes:
            self.assertGreater(len(xyz), 2048)
            self.assertEqual(len(tri), len(xyz) + 2)

    def test_holes_keep_all_boundary_samples_and_area(self):
        actual, expected = plate(), plate()
        expected.mesh(.001, .05)
        faces = actual.entities('Face')
        self.assertTrue(step_meshing.mesh_assembly(actual.wrapped, faces, .001, .05))
        checked = 0
        for face, reference in zip(faces, expected.entities('Face'), strict=True):
            xyz, tri, uv = triangles(face)
            x0, t0, uv0 = triangles(reference)
            np.testing.assert_array_equal(xyz, x0)
            np.testing.assert_array_equal(uv, uv0)
            if face.NbChildren() != 3:
                np.testing.assert_array_equal(tri, t0)
                continue
            checked += 1
            self.assertEqual(len(tri), len(t0))
            self.assertEqual(len(tri), len(xyz) + 2)
            np.testing.assert_array_equal(np.unique(tri), np.arange(1, len(xyz) + 1))

            def area(indices):
                a, b, c = xyz[indices - 1].transpose(1, 0, 2)
                return np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2

            self.assertAlmostEqual(area(tri), area(t0), places=10)
        self.assertEqual(checked, 2)

    def test_incomplete_planar_mesh_is_discarded(self):
        part = plate()
        faces = part.entities('Face')
        counts = step_meshing._planar_counts

        def extra_sample(item):
            if size := counts(item):
                return size[0] + 1, size[1] + 1
            return None

        with patch.object(step_meshing, '_planar_counts', extra_sample):
            self.assertFalse(step_meshing.mesh_assembly(part.wrapped, faces, .001, .05))
        for face in faces:
            self.assertIsNone(BRep_Tool.Triangulation_s(TopoDS.Face_s(face), TopLoc_Location()))
        self.assertTrue(step_meshing.mesh_assembly(part.wrapped, faces, .001, .05))
