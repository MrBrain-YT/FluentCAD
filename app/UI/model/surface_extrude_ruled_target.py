"""Exact affine target-plane clipping for a rational sketch generator."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface, Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal, TColStd_Array2OfReal

from UI.model.native_spline_integrals import native_spline_moments
from UI.model.plane_along_path import native_curve
from UI.model.split_face_review import native_face_area

_CURVE_TOL = 1.e-7
_STATION_LIMIT = 1.e7
_WEIGHT_CONDITION = 1.e-8
_MAX_POLES = 128
_MAX_DEGREE = 12


def reviewed_spline(edge):
    """Get the directed, clamped, finite native generator (no sampled fit)."""
    if edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.BSPLINE, cad.GeomType.BEZIER):
        raise ValueError('The angled target supports open arcs and native splines.')
    curve, start, stop = native_curve(edge)
    spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve, start, stop))
    if not edge.is_forward:
        spline.Reverse()
    count, degree = spline.NbPoles(), spline.Degree()
    if (not 2 <= count <= _MAX_POLES or not 1 <= degree <= _MAX_DEGREE or spline.IsPeriodic()
            or spline.Multiplicity(1) != degree + 1 or spline.Multiplicity(spline.NbKnots()) != degree + 1):
        raise ValueError('The angled target needs a bounded clamped rational generator.')
    poles = [cad.Vector(spline.Pole(i).Coord()) for i in range(1, count + 1)]
    weights = [spline.Weight(i) for i in range(1, count + 1)]
    if (not all(math.isfinite(weight) and weight > 0. for weight in weights)
            or min(weights) < _WEIGHT_CONDITION * max(weights)
            or (poles[0] - edge.start_point()).length > _CURVE_TOL
            or (poles[-1] - edge.end_point()).length > _CURVE_TOL):
        raise ValueError('The angled target could not certify the native rational generator.')
    return spline, poles, weights


def _ruled_chart(spline, poles, endpoints, weights):
    # An affine projection maps rational points by applying the same map
    # to its Cartesian control polygon, preserving its positive weights.
    # Sharing those weights along V gives linear generators all in the
    # extrusion direction, with no interpolation or approximated trim.
    count, n_knots = len(poles), spline.NbKnots()
    native_poles = TColgp_Array2OfPnt(1, count, 1, 2)
    native_weights = TColStd_Array2OfReal(1, count, 1, 2)
    for i, (a, b, weight) in enumerate(zip(poles, endpoints, weights, strict=True), 1):
        native_poles.SetValue(i, 1, a.to_pnt())
        native_poles.SetValue(i, 2, b.to_pnt())
        native_weights.SetValue(i, 1, weight)
        native_weights.SetValue(i, 2, weight)
    u_knots, u_multiplicities = TColStd_Array1OfReal(1, n_knots), TColStd_Array1OfInteger(1, n_knots)
    for index in range(1, n_knots + 1):
        u_knots.SetValue(index, spline.Knot(index))
        u_multiplicities.SetValue(index, spline.Multiplicity(index))
    v_knots, v_multiplicities = TColStd_Array1OfReal(1, 2), TColStd_Array1OfInteger(1, 2)
    for i in (1, 2):
        v_knots.SetValue(i, float(i - 1))
        v_multiplicities.SetValue(i, 2)
    return Geom_BSplineSurface(native_poles, native_weights, u_knots, v_knots, u_multiplicities, v_multiplicities,
                              spline.Degree(), 1, False, False)


def build_ruled_target_face(edge, sketch_plane, station):
    spline, poles, weights = reviewed_spline(edge)
    axis = sketch_plane.z_dir
    distances = tuple(station(pole) for pole in poles)
    if (any(abs((p - sketch_plane.origin).dot(axis)) > _CURVE_TOL for p in poles)
            or not all(math.isfinite(d) and _CURVE_TOL <= abs(d) <= _STATION_LIMIT for d in distances)
            or min(distances) < 0. < max(distances)):
        raise ValueError('The angled target does not bound every spline generator on one side.')
    endpoints = [point + axis * travel for point, travel in zip(poles, distances, strict=True)]
    native = _ruled_chart(spline, poles, endpoints, weights)
    start, end = spline.FirstParameter(), spline.LastParameter()
    builder = BRepBuilderAPI_MakeFace(native, start, end, 0., 1., _CURVE_TOL)
    if not builder.IsDone():
        raise ValueError('Could not build the native ruled target surface.')
    face = cad.Face(builder.Face())
    if (face.geom_type != cad.GeomType.BSPLINE or not face.is_valid or face.inner_wires() or len(face.edges()) != 4):
        raise ValueError('The native ruled target surface changed its four original boundaries.')
    _, expected = native_spline_moments(edge, lambda point: abs(station(point)))
    if not any(math.isclose(area, expected, rel_tol=2.e-6, abs_tol=2.e-8)
               for area in (native_face_area(face), face.area)):
        raise ValueError('The ruled target surface could not verify its swept area.')

    end_edges = [boundary for boundary in face.edges()
                 if (boundary.geom_type != cad.GeomType.LINE
                     and all(boundary.distance_to(cad.Vertex(*p)) <= _CURVE_TOL for p in (endpoints[0], endpoints[-1])))]
    if len(end_edges) != 1:
        raise ValueError('Could not identify the native target curve.')
    return face, end_edges[0], (poles[-1], axis * distances[-1]), distances
