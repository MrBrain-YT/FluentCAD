"""First meshing of long, rounded profiles after a B-rep round trip."""
from io import BytesIO
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BinTools import BinTools, BinTools_FormatVersion_CURRENT
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

from UI.model import step_meshing
from UI.model.ModelConverter import _bulk_triangulation


def scalloped_plate(gap):
    # Seventeen semicircles give the outer wire over 2,048 samples at .05.
    edges = []
    x = 0
    for _ in range(17):
        edges.append(cad.Edge.make_three_point_arc((x, 0), (x + 1, -1), (x + 2, 0)))
        x += 2
        if gap:
            edges.append(cad.Edge.make_line((x, 0), (x + gap, 0)))
            x += gap
    edges.extend([cad.Edge.make_line((x, 0), (x, 6)),
                  cad.Edge.make_line((x, 6), (0, 6)),
                  cad.Edge.make_line((0, 6), (0, 0))])
    hole = cad.Wire.make_circle(1, cad.Plane(origin=(4, 3, 0)))
    profile = cad.Face(cad.Wire(edges), [hole])
    return cad.Solid.extrude(profile, (0, 0, 1))


def round_trip(shape):
    stream = BytesIO()
    BinTools.Write_s(shape.wrapped, stream, False, False, BinTools_FormatVersion_CURRENT)
    stream.seek(0)
    restored = TopoDS_Shape()
    BinTools.Read_s(restored, stream)
    return cad.Compound.cast(restored)


def triangulation(face):
    return BRep_Tool.Triangulation_s(face, TopLoc_Location())


class StepSegmentedMeshTest(unittest.TestCase):
    def test_long_chain_of_adjacent_arcs_stays_on_standard_path(self):
        part = round_trip(cad.Compound([scalloped_plate(0)]))
        with patch.object(step_meshing, '_discretize') as attempt:
            self.assertFalse(step_meshing.mesh_assembly(part.wrapped, part.entities('Face'), .001, .05))
        attempt.assert_not_called()

    def test_only_incomplete_profile_is_replaced_before_post_processing(self):
        # Opposite caps of one extrusion can share a TShape. Build two
        # independent plates so that the dispatcher sees distinct profiles.
        assembly = cad.Compound([scalloped_plate(1), cad.Pos(0, 0, 4) * scalloped_plate(1)])
        part, reference = round_trip(assembly), round_trip(assembly)
        reference.mesh(.001, .05)
        faces = part.entities('Face')
        run = step_meshing._run_faces
        profiles = []

        def drop_triangle(context, factory, skip):
            model = context.GetModel()
            if factory is step_meshing.BRepMesh.BRepMesh_DelabellaMeshAlgoFactory:
                self.assertTrue(run(context, factory, skip))
                profiles.extend(i for i in range(model.FacesNb()) if i not in skip)
                poly = triangulation(model.GetFace(profiles[0]).GetFace())
                self.assertGreater(poly.NbNodes(), 2048)
                poly.ResizeTriangles(poly.NbTriangles() - 1, True)
                return True
            self.assertEqual(skip, profiles[1:])
            return run(context, factory, skip)

        with patch.object(step_meshing, '_run_faces', drop_triangle):
            self.assertTrue(step_meshing.mesh_assembly(part.wrapped, faces, .001, .05))
        self.assertGreaterEqual(len(profiles), 2)
        self.assertTrue(BRepTools.Triangulation_s(part.wrapped, .001, True))
        for entity, original in zip(faces, reference.entities('Face'), strict=True):
            if entity.NbChildren() != 2:
                continue
            face, other = TopoDS.Face_s(entity), TopoDS.Face_s(original)
            xyz, tri, uv = _bulk_triangulation(face, triangulation(face), True)
            x0, t0, uv0 = _bulk_triangulation(other, triangulation(other), True)
            np.testing.assert_array_equal(xyz, x0)
            np.testing.assert_array_equal(uv, uv0)
            self.assertEqual(len(tri), len(t0))
            np.testing.assert_array_equal(np.unique(tri), np.arange(1, len(xyz) + 1))

            def area(indices):
                a, b, c = xyz[indices - 1].transpose(1, 0, 2)
                return np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2

            self.assertAlmostEqual(area(tri), area(t0), places=10)
