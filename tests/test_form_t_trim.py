"""Native UV holes on standalone deformed bicubic faces."""
from copy import deepcopy
import math
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape, BRepOffsetAPI_MakeThickSolid
from OCP.Geom import Geom_BSplineSurface
from OCP.Geom2d import Geom2d_Line
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Pnt2d

from UI.model.form_t_trim import copy_trimmed_face, trim_face, validate_holes


_ELBOW = [[.15, .12], [.15, .8], [.37, .8], [.37, .26], [.6, .26], [.6, .12]]
_TRIANGLE = [[.48, .63], [.78, .92], [.91, .37]]
_RECT = [[.2, .2], [.2, .4], [.6, .4], [.6, .2]]


def _array(cls, values):
    result = cls(1, len(values))
    for i, value in enumerate(values, 1):
        result.SetValue(i, value)
    return result


def _face(height=1., knots=(0., .26, .55, 1.)):
    """Linear Greville grid plus a non-affine displacement in all three axes."""
    stations = _array(TColStd_Array1OfReal, knots)
    mult = _array(TColStd_Array1OfInteger, [4]+[1]*(len(knots)-2)+[4])
    expanded = (0.,)*3 + knots + (1.,)*3
    axis = [sum(expanded[i:i+3])/3 for i in range(1, len(expanded)-3)]
    poles = TColgp_Array2OfPnt(1, len(axis), 1, len(axis))
    plane = cad.Plane(origin=(7., -4., 12.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
    for i, u in enumerate(axis, 1):
        for j, v in enumerate(axis, 1):
            z = height*math.sin(5*u)*math.sin(4*v)
            p = plane.from_local_coords((46*u+.25*z, 32*v+.08*z, z))
            poles.SetValue(i, j, gp_Pnt(*p))
    surface = Geom_BSplineSurface(poles, stations, stations, mult, mult, 3, 3, False, False)
    return cad.Face(BRepBuilderAPI_MakeFace(surface, 0., 1., 0., 1., 1.e-7).Face())


def _state(face, u, v):
    return BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), 1.e-9).State()


class FormTrimValidationTest(TestCase):
    def test_canonical_clockwise_cycles_are_detached_and_order_independent(self):
        raw = [_TRIANGLE[1:] + _TRIANGLE[:1], _ELBOW[::-1]]
        before = deepcopy(raw)
        canonical = validate_holes(raw)
        self.assertEqual(validate_holes([]), [])
        self.assertEqual(canonical, [_ELBOW, _TRIANGLE])
        self.assertEqual(validate_holes(canonical), canonical)
        canonical[1][0][0] = .67
        self.assertEqual(raw, before)

    def test_disjoint_polygon_in_concavity_with_overlapping_bounding_boxes(self):
        small = [[.42, .32], [.42, .46], [.51, .38]]
        self.assertEqual(validate_holes([small, _ELBOW]), [_ELBOW, small])

    def test_invalid_shapes_values_degeneracy_and_self_contact(self):
        invalid = [None, {}, True, '[]', [None], [[]], [_RECT[:2]], [_RECT + [_RECT[0]]],
                   [_RECT[:2] + _RECT[1:]], [_RECT] * 17,
                   [[[.2, .2], [.4, .4], [.6, .6]]],
                   [[[.2, .2], [.6, .2], [.4, .2], [.4, .8]]],
                   [[[.2, .2], [.8, .8], [.2, .8], [.5, .2]]],
                   [[[.2, .2], [.8, .2], [.8, .8], [.5, .2], [.2, .8]]]]
        for point in (None, {}, [], [.2], [.2, .2, .2], 'uv'):
            invalid.append([_RECT[:-1] + [point]])
        for value in (True, False, None, '0.5', math.inf, -math.inf, math.nan, 0., 1., -.1, 1.1, 10**400):
            invalid.append([_RECT[:-1] + [[value, .2]]])
        for holes in invalid:
            with self.subTest(holes=holes), self.assertRaises(ValueError):
                validate_holes(holes)

    def test_pairwise_intersections_touches_shared_edges_and_nesting(self):
        for other in (_RECT, [[.3, .1], [.4, .6], [.5, .1]],
                      [[.3, .4], [.45, .73], [.54, .62]],
                      [[.6, .4], [.75, .7], [.8, .5]],
                      [[.6, .2], [.6, .4], [.73, .4], [.73, .2]],
                      [[.25, .23], [.32, .33], [.45, .27]],
                      [[.1, .1], [.1, .8], [.8, .8], [.8, .1]]):
            with self.subTest(other=other), self.assertRaises(ValueError):
                validate_holes([_RECT, other])


class FormTrimGeometryTest(TestCase):
    def test_flat_tilted_rectangle_has_expected_area_and_no_change_to_source(self):
        face = _face(0.)
        result = trim_face(face, [_RECT[::-1]])
        self.assertAlmostEqual(result.area, 46*32*(1.-.4*.2), places=8)
        self.assertEqual(len(result.inner_wires()), 1)
        self.assertEqual(len(face.edges()), 4)
        self.assertFalse(face.inner_wires())
        self.assertFalse(result.wrapped.IsPartner(face.wrapped))
        self.assertEqual(BRep_Tool.Surface_s(result.wrapped), BRep_Tool.Surface_s(face.wrapped))
        self.assertEqual(_state(result, .3, .3), TopAbs_OUT)
        self.assertEqual(_state(face, .3, .3), TopAbs_IN)
        self.assertAlmostEqual(trim_face(face, []).area, face.area)

    def test_exact_native_pcurves_cross_knots_on_deformed_surface(self):
        for knots in ((0., .26, .55, 1.), tuple(i/32 for i in range(33))):
            source = _face(4., knots)
            result = trim_face(source, [_TRIANGLE[::-1], _ELBOW])
            self.assertTrue(BRepCheck_Analyzer(result.wrapped, True, False, True).IsValid())
            self.assertEqual(result.geom_type, cad.GeomType.BSPLINE)
            self.assertLess(result.area, source.area)
            self.assertEqual(len(result.edges()), 13)
            self.assertEqual(_state(result, .3, .3), TopAbs_OUT)
            self.assertEqual(_state(result, .83, .6), TopAbs_OUT)
            self.assertEqual(_state(result, .4, .4), TopAbs_IN)
            support = BRep_Tool.Surface_s(source.wrapped)
            for wire, ring in zip(result.inner_wires(), (_ELBOW, _TRIANGLE), strict=True):
                self.assertTrue(wire.is_closed)
                expected = {tuple(a): b for a, b in zip(ring, ring[1:] + ring[:1], strict=True)}
                for edge in wire.edges():
                    native = edge.wrapped
                    lo, hi = BRep_Tool.Range_s(native, result.wrapped)
                    line = BRep_Tool.CurveOnSurface_s(native, result.wrapped, lo, hi)
                    self.assertIsInstance(line, Geom2d_Line)
                    end = expected.pop(line.Value(lo).Coord())
                    self.assertLess(math.dist(end, line.Value(hi).Coord()), 1.e-14)
                    curve = BRep_Tool.Curve_s(native, lo, hi)
                    self.assertTrue(BRep_Tool.SameRange_s(native) and BRep_Tool.SameParameter_s(native))
                    for t in (lo, .19*hi, .44*hi, .83*hi, hi):
                        point = support.Value(*line.Value(t).Coord())
                        self.assertLess(point.Distance(curve.Value(t)), 1.e-7)
                self.assertFalse(expected)

    def test_finish_preserves_pose_orientation_and_independent_geometry(self):
        face = -_face().moved(cad.Location((3., 7., 6.), (14., 21., -57.)))
        trimmed = trim_face(face, [_ELBOW, _TRIANGLE])
        trimmed.tessellate(.1)
        result = copy_trimmed_face(trimmed)
        self.assertEqual(result.wrapped.Orientation(), face.wrapped.Orientation())
        self.assertTrue(result.wrapped.Location().IsEqual(face.wrapped.Location()))
        self.assertAlmostEqual(result.area, trimmed.area, places=10)
        self.assertEqual(len(result.inner_wires()), 2)
        for get_parts in (cad.Face.wires, cad.Face.edges, cad.Face.vertices):
            for original, copy in zip(get_parts(trimmed), get_parts(result), strict=True):
                self.assertFalse(copy.wrapped.IsPartner(original.wrapped))
                self.assertEqual(original.wrapped.Orientation(), copy.wrapped.Orientation())
        for a, b in zip(trimmed.edges(), result.edges(), strict=True):
            self.assertNotEqual(BRep_Tool.Curve_s(a.wrapped, TopLoc_Location(), 0., 0.),
                                BRep_Tool.Curve_s(b.wrapped, TopLoc_Location(), 0., 0.))
            self.assertNotEqual(BRep_Tool.CurveOnSurface_s(a.wrapped, trimmed.wrapped, 0., 0.),
                                BRep_Tool.CurveOnSurface_s(b.wrapped, result.wrapped, 0., 0.))
        before = BRep_Tool.Surface_s(trimmed.wrapped, TopLoc_Location())
        after = BRep_Tool.Surface_s(result.wrapped, TopLoc_Location())
        self.assertNotEqual(before, after)
        self.assertEqual(before.Pole(3, 3).Coord(), after.Pole(3, 3).Coord())
        after.SetPole(3, 3, gp_Pnt(0., 0., 0.))
        self.assertNotEqual(before.Pole(3, 3).Coord(), after.Pole(3, 3).Coord())

    def test_native_simple_offset_and_thick_solid_preserve_holes(self):
        face = copy_trimmed_face(trim_face(_face(), [_ELBOW, _TRIANGLE]))
        for distance in (.25, -.25):
            maker = BRepOffsetAPI_MakeOffsetShape()
            maker.PerformBySimple(face.wrapped, distance)
            self.assertTrue(maker.IsDone())
            cap = cad.Face(TopoDS.Face_s(maker.Shape()))
            self.assertTrue(cap.is_valid)
            self.assertEqual(cap.geom_type, cad.GeomType.OFFSET)
            self.assertEqual(len(cap.inner_wires()), 2)
            self.assertEqual(_state(cap, .3, .3), TopAbs_OUT)
            self.assertEqual(_state(cap, .83, .6), TopAbs_OUT)
            self.assertEqual(_state(cap, .4, .4), TopAbs_IN)
        wall = BRepOffsetAPI_MakeThickSolid()
        wall.MakeThickSolidBySimple(face.wrapped, -.25)
        self.assertTrue(wall.IsDone())
        solid = cad.Solid(TopoDS.Solid_s(wall.Shape()))
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()), 2 + len(face.edges()))
        self.assertGreater(abs(solid.volume), 0.)

    def test_rejects_wrong_support_partial_outer_trim_and_retrimming(self):
        face = _face()
        surface = BRep_Tool.Surface_s(face.wrapped)
        partial = cad.Face(BRepBuilderAPI_MakeFace(surface, .1, .9, .1, .9, 1.e-7).Face())
        for bad in (None, cad.Face(), cad.Face.make_rect(14., 23.), partial):
            with self.subTest(face=bad), self.assertRaises(ValueError):
                trim_face(bad, [_RECT])
        with self.assertRaises(ValueError):
            trim_face(trim_face(face, [_RECT]), [_TRIANGLE])
        with self.assertRaises(ValueError):
            copy_trimmed_face(face)

    def test_finish_checks_inner_edge_and_vertex_tolerances(self):
        for kind in ('edge', 'vertex'):
            face = trim_face(_face(), [_ELBOW, _TRIANGLE])
            last = face.inner_wires()[-1]
            if kind == 'edge':
                BRep_Builder().UpdateEdge(last.edges()[-1].wrapped, .001)
            else:
                BRep_Builder().UpdateVertex(last.vertices()[-1].wrapped, .001)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                copy_trimmed_face(face)

    def test_finish_rejects_an_open_pcurve_chain_within_native_3d_tolerance(self):
        face = trim_face(_face(), [_ELBOW, _TRIANGLE])
        edge = face.inner_wires()[-1].edges()[1].wrapped
        line = BRep_Tool.CurveOnSurface_s(edge, face.wrapped, 0., 0.)
        u, v = line.Location().Coord()
        line.SetLocation(gp_Pnt2d(u+1.e-10, v))
        self.assertTrue(face.is_valid)
        with self.assertRaises(ValueError):
            copy_trimmed_face(face)

    def test_finish_detects_a_changed_interior_pole_even_with_unchanged_boundary(self):
        face = trim_face(_face(), [_RECT])
        builder = BRepBuilderAPI_Copy(face.wrapped, True, False)
        target = TopoDS.Face_s(builder.Shape())
        support = BRep_Tool.Surface_s(target)
        pole = support.Pole(5, 5)
        pole.SetZ(pole.Z()+1.e-8)
        support.SetPole(5, 5, pole)
        self.assertTrue(cad.Face(target).is_valid)
        with patch('UI.model.form_t_trim.BRepBuilderAPI_Copy', return_value=builder):
            with self.assertRaisesRegex(ValueError, 'independent copy'):
                copy_trimmed_face(face)
