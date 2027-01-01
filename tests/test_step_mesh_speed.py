"""Compare the first display mesh with per-element OCCT access."""

import sys
import unittest
from io import BytesIO
from math import pi
from pathlib import Path
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Torus
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model import ModelConverter as converter
from UI.model import step_meshing


class StepMeshSpeedTest(unittest.TestCase):
    def assert_same_array(self, actual, expected):
        self.assertEqual(actual.dtype, expected.dtype)
        self.assertEqual(actual.shape, expected.shape)
        self.assertEqual(actual.tobytes(), expected.tobytes())

    @staticmethod
    def assembly():
        fillet = cad.Solid(BRepPrimAPI_MakeTorus(3., .5, 0., pi / 2, pi / 2).Shape())
        box = cad.Box(1, 1, 1)
        # 257 located faces, but only 11 distinct faces for OCCT to mesh.
        return cad.Compound([fillet, *(box.moved(cad.Pos(6 + 2 * i, 0, 0)) for i in range(42))])

    def test_regular_torus_keeps_samples_and_attaches_native_triangles(self):
        part = self.assembly()
        reference = self.assembly()
        reference.mesh(.001, .05)
        with patch.object(part, 'mesh', side_effect=AssertionError('unexpected fallback')):
            mesh = converter.DisplayMesh(part).mesh
        self.assertTrue(BRepTools.Triangulation_s(part.wrapped, .001, True))
        nodes = np.asarray(mesh.point_data[converter.CAD_NODE])
        uv = np.asarray(mesh.point_data[converter.CAD_UV])
        cells = mesh.regular_faces
        vertex = cell = 0
        for i, (entity, original) in enumerate(zip(part.entities('Face'), reference.entities('Face'))):
            face, other = TopoDS.Face_s(entity), TopoDS.Face_s(original)
            location = TopLoc_Location()
            poly = BRep_Tool.Triangulation_s(face, location)
            baseline = BRep_Tool.Triangulation_s(other, TopLoc_Location())
            self.assertEqual(poly.NbNodes(), baseline.NbNodes())
            self.assertEqual(poly.NbTriangles(), baseline.NbTriangles())
            self.assertAlmostEqual(poly.Deflection(), baseline.Deflection(), places=10)
            xyz, tri, params = converter._bulk_triangulation(face, poly, True)
            x0, t0, uv0 = converter._bulk_triangulation(other, baseline, True)
            # The Delaunay backends may choose opposite diagonals and
            # enumerate the same samples in a different order.
            order, previous = np.lexsort(params.T), np.lexsort(uv0.T)
            self.assert_same_array(xyz[order], x0[previous])
            self.assert_same_array(params[order], uv0[previous])
            if BRepAdaptor_Surface(face).GetType() != GeomAbs_Torus:
                self.assert_same_array(tri, t0)
            if face.Orientation() == TopAbs_REVERSED:
                tri[:, [1, 2]] = tri[:, [2, 1]]
            points = slice(vertex, vertex + len(xyz))
            triangles = slice(cell, cell + len(tri))
            self.assertTrue(np.all(mesh.cell_data['face_id'][triangles] == i))
            self.assertTrue(np.all(nodes[cells[triangles], 0] == i))
            np.testing.assert_array_equal(nodes[cells[triangles], 1], tri)
            self.assert_same_array(uv[points], params)
            transform = location.Transformation()
            expected = [poly.Node(j).Transformed(transform).Coord() for j in range(1, len(xyz) + 1)]
            self.assert_same_array(mesh.points[points], np.asarray(expected, np.float32))
            vertex += len(xyz)
            cell += len(tri)
        self.assertEqual(cell, mesh.n_cells)
        self.assertEqual(vertex, mesh.n_points)

    def test_incomplete_pass_is_cleaned_before_default_meshing(self):
        part = self.assembly()
        original = step_meshing._discretize

        def interrupted(*args):
            self.assertTrue(original(*args))
            raise RuntimeError('interrupted after generating triangles')

        def fallback(tol, ang):
            self.assertEqual((tol, ang), (.001, .05))
            for entity in part.entities('Face'):
                self.assertIsNone(BRep_Tool.Triangulation_s(TopoDS.Face_s(entity), TopLoc_Location()))
            cad.Compound.mesh(part, tol, ang)

        with patch.object(step_meshing, '_discretize', side_effect=interrupted) as attempt, \
                patch.object(part, 'mesh', side_effect=fallback) as standard:
            converter.DisplayMesh(part)
        attempt.assert_called_once()
        standard.assert_called_once()
        with patch.object(step_meshing, '_mesh', side_effect=AssertionError('replaced existing mesh')):
            self.assertFalse(step_meshing.mesh_assembly(part.wrapped, part.entities('Face'), .001, .05))

    def test_first_mesh_matches_individual_access_for_located_cavities(self):
        base = cad.Box(20, 10, 4) - cad.Cylinder(3, 4)
        assembly = cad.Compound([base, cad.Pos(32.25, -5, 2) * base,
                                 cad.Pos(70, 0, 3) * cad.Rot(20, 45, 33) * base])
        writer = STEPControl_Writer()
        stream = BytesIO()
        self.assertEqual(writer.Transfer(assembly.wrapped, STEPControl_AsIs), IFSelect_RetDone)
        self.assertEqual(writer.WriteStream(stream), IFSelect_RetDone)
        for capture in (False, True):
            with self.subTest(capture=capture):
                reader = STEPControl_Reader()
                stream.seek(0)
                self.assertEqual(reader.ReadStream('assembly.step', stream), IFSelect_RetDone)
                self.assertGreater(reader.TransferRoots(), 0)
                part = cad.Compound.cast(reader.OneShape())
                actual = converter.b123d_to_pro_mesh(part, .001, .1, capture_parameters=capture)
                faces = part.faces()
                entities = part.entities('Face')
                self.assertEqual(len(faces), len(entities))
                for face, entity in zip(faces, entities):
                    self.assertTrue(face.wrapped.IsEqual(TopoDS.Face_s(entity)))

                with patch.object(converter, '_bulk_triangulation', return_value=None):
                    expected = converter.b123d_to_pro_mesh(part, .001, .1, capture_parameters=capture)
                self.assert_same_array(actual.points, expected.points)
                self.assert_same_array(actual.faces, expected.faces)
                self.assertEqual(actual.active_scalars_info, expected.active_scalars_info)
                for name in ('point_data', 'cell_data', 'field_data'):
                    a, b = getattr(actual, name), getattr(expected, name)
                    self.assertEqual(list(a.keys()), list(b.keys()))
                    for key in a.keys():
                        self.assert_same_array(a[key], b[key])

    def test_small_planar_faces_use_the_same_checked_stream_as_large_faces(self):
        part = cad.Box(1, 2, 3)
        part.mesh(.001, .05)
        face = part.faces()[0].wrapped
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, location)
        self.assertEqual(poly.NbNodes(), 4)
        with patch.object(converter, '_bulk_triangulation', return_value=None):
            reference = converter._face_arrays(face, poly, location, True)
        with patch.object(converter, '_bulk_triangulation', wraps=converter._bulk_triangulation) as bulk:
            actual = converter._face_arrays(face, poly, location, True)
            bulk.assert_called_once()
        for a, b in zip(actual, reference, strict=True):
            self.assert_same_array(a, b)

    def test_stream_matches_occt_and_rejects_unexpected_layout(self):
        part = cad.Sphere(2)
        part.mesh(.01, .3)
        face = part.faces()[0].wrapped
        location = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, location)
        self.assertGreaterEqual(poly.NbNodes(), 32)
        for with_uv in (True, False):
            if not with_uv:
                poly.RemoveUVNodes()
            xyz, triangles, uv = converter._bulk_triangulation(face, poly, True)
            nodes = range(1, poly.NbNodes() + 1)
            self.assert_same_array(xyz, np.array([poly.Node(i).Coord() for i in nodes]))
            self.assert_same_array(triangles, np.array([t.Get() for t in poly.Triangles()], np.int64))
            if with_uv:
                self.assert_same_array(uv, np.array([poly.UVNode(i).Coord() for i in nodes]))
            else:
                self.assertIsNone(uv)
            with patch.object(converter, '_TRI_HEADER', b'Unexpected layout'):
                self.assertIsNone(converter._bulk_triangulation(face, poly, True))
                fallback = converter._face_arrays(face, poly, location, True)
            for a, b in zip(converter._face_arrays(face, poly, location, True), fallback):
                self.assert_same_array(a, b)
