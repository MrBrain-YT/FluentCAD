"""Directed native distance from a unique review point on a periodic spline."""
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.parallel_sweep_native import _span_controls
from UI.model.plane_along_path import _native_derivative, _native_path_sample, native_path_length
from UI.model.spline_edge_plane_point import _canonical_spline_hits, _point_on_span, _rational_roots


POINT_CLOSED_SPLINE = 'point_along_closed_spline'
PLANE_CLOSED_SPLINE = 'plane_along_closed_spline'
CLOSED_SPLINE_ARCHIVE = 551
_SPLINE_ERROR = 'Select one complete closed native B-spline with stable native spans.'
_START_ERROR = 'The selected start point must lie on the closed spline path.'


def is_closed_spline(edge):
    if (not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.BSPLINE
            or not edge.is_closed or not edge.is_valid):
        return False
    adaptor = edge.geom_adaptor()
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if not (math.isfinite(first) and math.isfinite(last) and last - first > 1.e-10):
        return False
    if adaptor.IsPeriodic():
        return math.isclose(last - first, adaptor.Period(), rel_tol=2.e-10, abs_tol=1.e-12)
    native = BRep_Tool.Curve_s(edge.wrapped, first, last)
    return (abs(first - native.FirstParameter()) <= 1.e-10
            and abs(last - native.LastParameter()) <= 1.e-10)


def _spans(edge, *, closed=True):
    if closed and not is_closed_spline(edge):
        raise ValueError(_SPLINE_ERROR)
    if not closed and (edge.geom_type not in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE) or edge.is_closed):
        raise ValueError('The selected fit loop needs open native spline segments.')
    adaptor = edge.geom_adaptor()
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    curve = BRep_Tool.Curve_s(edge.wrapped, first, last)
    if not 2 <= curve.Degree() <= 12 or getattr(curve, 'NbKnots', lambda: 2)() > 97:
        raise ValueError(_SPLINE_ERROR)
    try:
        # Keep the original arc parameter intervals. Converting a complete
        # edge by arc length would lose the unique mapping from a nearby
        # branch of a self-touching spline to its actual station.
        if edge.geom_type == cad.GeomType.BEZIER:
            bounded = curve.Copy()
            bounded.Segment(first, last)
            knots, controls = (first, last), (_span_controls(bounded),)
        else:
            convert = GeomConvert_BSplineCurveToBezierCurve(curve, first, last, 1.e-12)
            count = convert.NbArcs()
            if not 1 <= count <= 96:
                raise ValueError(_SPLINE_ERROR)
            array = TColStd_Array1OfReal(1, count + 1)
            convert.Knots(array)
            knots = tuple(array)
            controls = tuple(_span_controls(convert.Arc(i)) for i in range(1, count + 1))
    except RuntimeError as exc:
        raise ValueError(_SPLINE_ERROR) from exc
    magnitude = max(abs(value) for span in controls for pole in span.poles for value in pole)
    if not math.isfinite(magnitude):
        raise ValueError(_SPLINE_ERROR)
    tolerance = max(2.e-9, 64. * math.ulp(magnitude))
    if (abs(first - knots[0]) > 1.e-10 or abs(last - knots[-1]) > 1.e-10
            or any(not math.isfinite(v) for v in knots)
            or any(b <= a for a, b in zip(knots, knots[1:]))):
        raise ValueError(_SPLINE_ERROR)
    for span, low, high in zip(controls, knots[:-1], knots[1:], strict=True):
        if not all(math.isfinite(w) and w > 0. for w in span.weights):
            raise ValueError(_SPLINE_ERROR)
        for t in (0., .5, 1.):
            native = cad.Vector(adaptor.Value(low + (high - low) * t).Coord())
            if (native - _point_on_span(span, t)).length > 4. * tolerance:
                raise ValueError(_SPLINE_ERROR)
    return adaptor, curve, knots, controls, tolerance


def _start_hits(edge, controls, start, tolerance):
    if not isinstance(start, cad.Vector) or not all(math.isfinite(value) for value in start):
        raise ValueError(_START_ERROR)

    def candidates():
        for index, span in enumerate(controls):
            coordinates = np.array([tuple(pole - start) for pole in span.poles])
            if not np.isfinite(coordinates).all():
                raise ValueError(_START_ERROR)
            axis = np.argmax(np.max(np.abs(coordinates), axis=0))
            signed = coordinates[:, axis]
            if np.max(np.abs(signed)) <= tolerance:
                raise ValueError('The selected start point has no unique native spline station.')
            for t in _rational_roots(signed, span.weights, tolerance):
                point = _point_on_span(span, t)
                if (start - point).length <= 2. * tolerance:
                    yield index, t, point

    return _canonical_spline_hits(edge, len(controls), candidates(), 2. * tolerance)


def _start_parameter(edge, adaptor, knots, controls, start, tolerance):
    hits = _start_hits(edge, controls, start, tolerance)
    if not hits:
        raise ValueError(_START_ERROR)
    if len(hits) != 1:
        raise ValueError('The selected start point has more than one native spline station.')
    index, t, _ = hits[0]
    parameter = knots[index] + (knots[index + 1] - knots[index]) * t
    if (cad.Vector(adaptor.Value(parameter).Coord()) - start).length > 2. * tolerance:
        raise ValueError(_START_ERROR)
    return parameter


def _sample(edge, start, mode, value, reverse):
    if type(reverse) is not bool or mode not in ('relative', 'distance') or not math.isfinite(value):
        raise ValueError('Choose a finite distance or relative position on one full loop.')
    adaptor, curve, knots, controls, tol = _spans(edge)
    parameter = _start_parameter(edge, adaptor, knots, controls, start, tol)
    length = native_path_length(edge)
    if not math.isfinite(length) or length <= 1.e-8:
        raise ValueError(_SPLINE_ERROR)
    travel = length * value if mode == 'relative' else value
    tolerance = max(1.e-9, length * 1.e-10)
    if travel < -tolerance or travel > length + tolerance:
        raise ValueError('The selected distance must stay within one full loop.')
    if tolerance < travel < length - tolerance:
        station = (GCPnts_AbscissaPoint.Length_s(adaptor, knots[0], parameter, 1.e-10)
                   if parameter > knots[0] else 0.)
        if not math.isfinite(station):
            raise ValueError(_SPLINE_ERROR)
        station = station if edge.is_forward else length - station
        adaptor, parameter = _native_path_sample(edge, (station + (-travel if reverse else travel)) % length)
    return adaptor, curve, parameter, knots, controls, tol


def point_along_closed_spline(edge, start, mode, value, *, reverse=False):
    adaptor, _, parameter, _, _, _ = _sample(edge, start, mode, value, reverse)
    return cad.Vector(adaptor.Value(parameter).Coord())


def _planar_binormal(curve, controls, tolerance):
    interior = range(1, curve.NbKnots() + 1) if curve.IsPeriodic() else range(2, curve.NbKnots())
    if any(curve.Multiplicity(i) >= curve.Degree() for i in interior):
        raise ValueError('A closed spline path plane requires a continuously differentiable loop.')
    origin = controls[0].poles[0]
    offsets = tuple(pole - origin for span in controls for pole in span.poles)
    # Choose the first usable pair relative to the pole spread. Ordered
    # native controls keep the sign stable under a rigid pose or path reversal.
    scale = max(offset.length for offset in offsets)
    axes = tuple(offset.normalized() for offset in offsets if offset.length > max(tolerance, scale * 1.e-6))
    if not axes:
        raise ValueError('The closed spline has no stable supporting plane.')
    normal = next((axes[0].cross(axis).normalized() for axis in axes[1:]
                   if axes[0].cross(axis).length > 1.e-4), None)
    if normal is None or any(abs(offset.dot(normal)) > tolerance for offset in offsets):
        raise ValueError('A closed spline path plane requires one native planar spline.')
    return normal


def plane_along_closed_spline(edge, start, mode, value, *, reverse=False, roll=0.):
    if not math.isfinite(roll) or abs(roll) > 360.:
        raise ValueError('The closed path plane roll must be between −360° and 360°.')
    adaptor, curve, parameter, knots, controls, tolerance = _sample(edge, start, mode, value, reverse)
    binormal = _planar_binormal(curve, controls, tolerance)
    _, first = _native_derivative(adaptor, knots[0])
    _, last = _native_derivative(adaptor, knots[-1])
    if (first - last).length > 1.e-7:
        raise ValueError('The closed spline seam has no common tangent.')
    position, tangent = _native_derivative(adaptor, parameter)
    if edge.is_forward == reverse:
        tangent = -tangent
    binormal = (binormal - tangent * binormal.dot(tangent)).normalized()
    angle = math.radians(roll)
    x_dir = binormal * math.cos(angle) + tangent.cross(binormal) * math.sin(angle)
    return cad.Plane(origin=position, x_dir=x_dir, z_dir=tangent)
