"""Exact periodic B-spline sections on finite straight sketch curtains."""
import math

import build123d as cad
import numpy as np
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.bernstein_section_clipping import _stations, finite_extrusion_intervals
from UI.model.curve_spans import make_curve_edge, native_curve
from UI.model.exact_spline_line_sketch_section import _SPLINE_RAIL_PARALLEL, _finite_spline_section_rails
from UI.model.sketch_surface_intersections import _MAX_SPAN, _MAX_TOLERANCE, _require_valid_edge, _source_frame, _station_range
from UI.model.sweep_curved_rail import _casteljau


EXACT_PERIODIC_SPLINE_LINE_SECTION = 'curtain_sketch_exact_periodic_spline_line'
EXACT_PERIODIC_SPLINE_LINE_ARCHIVE = 691
EXACT_PERIODIC_SPLINE_RAIL_SECTION = 'curtain_sketch_exact_periodic_spline_rails'
EXACT_PERIODIC_SPLINE_RAIL_ARCHIVE = 692
_MAX_SPANS = 32
_MAX_PIECES = 16


def is_periodic_spline_line_pair(first, second):
    if not isinstance(first, cad.Edge) or not isinstance(second, cad.Edge):
        return False

    def qualifies(spline, line):
        return (spline.geom_type == cad.GeomType.BSPLINE and spline.is_closed
                and line.geom_type == cad.GeomType.LINE and native_curve(spline)[0].IsPeriodic())

    return qualifies(first, second) or qualifies(second, first)


def _require_transverse_boundary_events(coordinate, weights):
    margins = coordinate / weights
    if np.max(np.abs(margins)) <= 1.e-7:
        raise ValueError('A periodic spline span follows the end of the line curtain.')
    derivative = (len(coordinate)-1)*np.diff(coordinate)
    cuts = (*_stations(coordinate), *(p for p, q in ((0., margins[0]), (1., margins[-1])) if abs(q) <= 1.e-7))
    for root in cuts:
        speed = float(_casteljau(derivative, root) / _casteljau(weights, root))
        if not math.isfinite(speed) or abs(speed) <= 1.e-7:
            raise ValueError('The periodic spline must cross the end of the line curtain without tangency.')


def _trim_native_intervals(curve, first, last, start, along, length):
    bezier = GeomConvert_BSplineCurveToBezierCurve(curve, first, last, 1.e-11)
    count = bezier.NbArcs()
    if not 1 <= count <= _MAX_SPANS:
        raise ValueError('The periodic section exceeds the native spline span budget.')
    knots = TColStd_Array1OfReal(1, count+1)
    bezier.Knots(knots)
    knot_values = tuple(knots)
    eps = max(1.e-12, (last-first)*1.e-11)
    if abs(knot_values[0] - first) > eps or abs(knot_values[-1] - last) > eps:
        raise ValueError('Could not retain the exact native period during bounded trimming.')
    knot_values = (first, *knot_values[1:-1], last)
    intervals = []
    for index, (a, b) in enumerate(zip(knot_values[:-1], knot_values[1:], strict=True), 1):
        if not b - a > eps:
            raise ValueError('The periodic section contains an ambiguous native knot span.')
        span = bezier.Arc(index)
        weights = np.asarray([span.Weight(i) for i in range(1, span.NbPoles()+1)])
        coordinate = np.asarray([(cad.Vector(span.Pole(i).Coord())-start).dot(along)
                                 for i in range(1, span.NbPoles()+1)])*weights
        _require_transverse_boundary_events(coordinate, weights)
        _require_transverse_boundary_events(length*weights - coordinate, weights)
        for t, u in finite_extrusion_intervals(coordinate, weights, weights, (length, 2.)):
            lo = a if t == 0. else a+t*(b-a)
            hi = b if u == 1. else a+u*(b-a)
            if hi-lo <= eps:
                raise ValueError('An end of the line curtain creates an ambiguous short spline branch.')
            # The rational interval solver uses exact 0/1 when a span touches
            # its knot. Do not join genuinely separate clipped ranges.
            if intervals and intervals[-1][1] == lo:
                intervals[-1] = intervals[-1][0], hi
            else:
                intervals.append((lo, hi))
            if len(intervals) > _MAX_PIECES:
                raise ValueError('The periodic section exceeds the native edge budget.')
    if not intervals:
        raise ValueError('The straight line curtain does not cross the selected periodic spline.')
    return intervals


def _periodic_pair_frames(first, first_normal, second, second_normal):
    if not is_periodic_spline_line_pair(first, second):
        raise ValueError('Choose a closed periodic spline and one straight curve in another sketch.')
    if first.geom_type == cad.GeomType.LINE:
        spline, normal, line, line_normal = second, second_normal, first, first_normal
    else:
        spline, normal, line, line_normal = first, first_normal, second, second_normal
    source = _source_frame(spline, normal)
    target = _source_frame(line, line_normal)
    if source.z_dir.cross(target.z_dir).length <= .01:
        raise ValueError('The two source sketch planes must be nonparallel.')
    start, end = line.position_at(0.), line.position_at(1.)
    along = (end-start).normalized()
    plane_normal = along.cross(target.z_dir).normalized()
    return spline, line, source, target, along, plane_normal


def exact_periodic_spline_line_mode(first, first_normal, second, second_normal):
    if not is_periodic_spline_line_pair(first, second):
        return None
    _, _, source, _, _, plane_normal = _periodic_pair_frames(first, first_normal, second, second_normal)
    return (EXACT_PERIODIC_SPLINE_RAIL_SECTION if abs(plane_normal.dot(source.z_dir)) <= _SPLINE_RAIL_PARALLEL
            else EXACT_PERIODIC_SPLINE_LINE_SECTION)


def _review_native_period(spline):
    curve, low, high = native_curve(spline)
    if (not all(math.isfinite(v) for v in (low, high)) or not 1 <= curve.Degree() <= 10
            or not math.isclose(high-low, curve.Period(), rel_tol=1.e-10, abs_tol=1.e-10)):
        raise ValueError('Choose one complete native spline period with degree at most ten.')
    for i in range(1, curve.NbPoles()+1):
        if not math.isfinite(curve.Weight(i)) or not 1.e-7 <= curve.Weight(i) <= 1.e7:
            raise ValueError('The periodic spline exceeds the bounded native control range.')
    return curve, low, high


def exact_periodic_spline_rail_section(first, first_normal, second, second_normal):
    """Emit the finite straight trace of each transverse periodic hit."""
    frames = _periodic_pair_frames(first, first_normal, second, second_normal)
    _review_native_period(frames[0])
    return _finite_spline_section_rails(*frames, periodic_seam=True)


def exact_periodic_spline_line_section(first, first_normal, second, second_normal):
    """Map all native poles, then clip their original parameter domain at the two ends."""
    spline, line, source, _, along, plane_normal = _periodic_pair_frames(first, first_normal, second, second_normal)
    n = source.z_dir
    start, end = line.position_at(0.), line.position_at(1.)
    denominator = plane_normal.dot(n)
    if abs(denominator) < 1.e-6:
        raise ValueError('The periodic spline sweep is parallel to the straight sketch curtain.')
    source_curve, low, high = _review_native_period(spline)

    mapped = source_curve.Copy()
    for i in range(1, mapped.NbPoles()+1):
        pole = cad.Vector(source_curve.Pole(i).Coord())
        lifted = pole - n*((pole-start).dot(plane_normal)/denominator)
        if not all(math.isfinite(v) and abs(v) <= _MAX_SPAN for v in lifted):
            raise ValueError('The periodic spline exceeds the bounded native control range.')
        mapped.SetPole(i, lifted.to_pnt())

    length = (end-start).length
    intervals = _trim_native_intervals(mapped, low, high, start, along, length)
    full = intervals == [(low, high)]
    pieces = []
    for lo, hi in intervals:
        edge = make_curve_edge(mapped, lo, hi)
        if not spline.is_forward:
            edge = edge.reversed()
        _require_valid_edge(edge)
        width = _station_range(edge, cad.Plane(origin=start, z_dir=along))
        thickness = _station_range(edge, cad.Plane(origin=start, z_dir=plane_normal))
        if (edge.geom_type != cad.GeomType.BSPLINE or edge.is_closed != full
                or width[0] < -_MAX_TOLERANCE or width[1] > length + _MAX_TOLERANCE
                or max(map(abs, thickness)) > _MAX_TOLERANCE):
            raise ValueError('The periodic spline section escaped its finite line curtain.')
        for station in (0., .2, .5, .8, 1.):
            p = edge.position_at(station)
            q = p - n*((p-source.origin).dot(n))
            if cad.Vertex(*tuple(q)).distance_to(spline) > _MAX_TOLERANCE:
                raise ValueError('The periodic section escaped its original spline.')
        pieces.append(edge)
    return tuple(pieces if spline.is_forward else reversed(pieces))
