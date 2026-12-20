"""Trimmed spline isocurves come from native pcurves, never a projected grid."""

import math
import unittest

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.Geom2d import Geom2d_Circle
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Ax2d, gp_Dir2d, gp_Pnt2d

from UI.main.isocurve_dialog import _curve_mesh
from UI.model.bezier_surface import bezier_surface
from UI.model.cad_curvature import edge_comb
from UI.model.surface_isocurves import face_isocurves
from test_planar_patch_surface import _brep


def _patch():
    return bezier_surface({'origin': [0., 0., 0.], 'span': [10., 8.],
                           'heights': [0., 3., -2., 0.] * 4}).face


def _round_hole(support):
    hole = Geom2d_Circle(gp_Ax2d(gp_Pnt2d(.5, .5), gp_Dir2d(1., 0.)), .2)
    edge = BRepBuilderAPI_MakeEdge(hole, support, 0., math.tau).Edge()
    wire = BRepBuilderAPI_MakeWire(edge).Wire()
    wire.Reverse()
    maker = BRepBuilderAPI_MakeFace(support, 0., 1., 0., 1., 1.e-7)
    maker.Add(wire)
    face = maker.Face()
    BRepLib.BuildCurves3d_s(face)
    return cad.Face(face)


class SplineIsocurveTrimTest(unittest.TestCase):
    def test_round_parametric_hole_is_split_exactly_in_both_families(self):
        support = BRep_Tool.Surface_s(_patch().wrapped)
        transform = cad.Location((11., -7., 8.), (14., -30., 23.))
        for surface, kind in ((support, cad.GeomType.BEZIER),
                              (GeomConvert.SurfaceToBSplineSurface_s(support), cad.GeomType.BSPLINE)):
            original = _round_hole(surface)
            self.assertTrue(original.is_valid)
            moved = original.moved(transform)
            for face in (moved, -moved):
                with self.subTest(kind=kind, direction=face.wrapped.Orientation()):
                    self.assertEqual(face.geom_type, kind)
                    old = _brep(face)
                    result = face_isocurves(face, 1, 1)
                    self.assertEqual([len(result.constant_u), len(result.constant_v)], [2, 2])
                    global_surface = BRep_Tool.Surface_s(face.wrapped)
                    for index, edges in enumerate((result.constant_u, result.constant_v)):
                        for edge, limits in zip(edges, ((0., .3), (.7, 1.)), strict=True):
                            self.assertEqual(edge.geom_type, kind)
                            self.assertFalse(edge.is_closed)
                            for point, varying in zip((edge.start_point(), edge.end_point()), limits, strict=True):
                                uv = (.5, varying) if index == 0 else (varying, .5)
                                expect = global_surface.Value(*uv).Coord()
                                np.testing.assert_allclose(tuple(point), expect, rtol=0., atol=1.e-7)
                            interior = tuple(edge.position_at(.5))
                            self.assertLess(face.distance_to(cad.Vertex(*interior)), 1.e-7)
                    inside_hole = global_surface.Value(.5, .5).Coord()
                    self.assertGreater(min(edge.distance_to(cad.Vertex(*inside_hole))
                                           for edge in (*result.constant_u, *result.constant_v)), .6)
                    self.assertEqual(_brep(face), old)

    def test_spline_display_and_comb_use_more_than_just_endpoints(self):
        face = _patch()
        curve = face_isocurves(face, 0, 1).constant_v[0]
        self.assertAlmostEqual(curve.start_point().Z, 0.)
        self.assertAlmostEqual(curve.end_point().Z, 0.)
        mesh = _curve_mesh((curve,))
        self.assertEqual(mesh.GetNumberOfLines(), 1)
        self.assertGreater(mesh.GetNumberOfPoints(), 6)
        heights = [mesh.GetPoint(i)[2] for i in range(mesh.GetNumberOfPoints())]
        self.assertGreater(max(heights), .5)
        self.assertLess(min(heights), -.3)
        peak = max(sample.magnitude_per_mm for sample in edge_comb(curve, 32))
        self.assertGreater(peak, .04)

    def test_zero_counts_and_unaffected_native_face(self):
        source = _patch()
        encoded = _brep(source)
        result = face_isocurves(source, 0, 0)
        self.assertFalse(result.constant_u or result.constant_v)
        self.assertEqual(_brep(source), encoded)
