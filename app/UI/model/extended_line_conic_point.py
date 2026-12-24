"""Intersect a continued straight edge with one unextended native conic trim."""

import math

import build123d as cad
import numpy as np

from UI.model.extended_line_point import (
    MAX_EXTENSION, ExtendedLineReview, StraightExtension, pinned_extension_edges,
)


POINT_EXTENDED_LINE_CONIC = 'point_extended_line_finite_conic'
EXTENDED_LINE_CONIC_ARCHIVE = 603
_CONICS = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))
_UNSTABLE = 'The straight support and finite conic have an uncertain or tangent intersection.'


def _normalized_stations(origin, direction, length, tolerance, normalized_window):
    height, slope = origin[2], direction[2]
    # For distinctly spatial lines this is a single plane crossing. An
    # almost parallel line cannot use a huge and unstable plane runout.
    if abs(slope) >= 1.e-7:
        return (-height / slope,)
    if abs(height) > tolerance or abs(height + length * slope) > tolerance:
        if slope != 0. and abs(height / slope) <= length + MAX_EXTENSION:
            raise ValueError(_UNSTABLE)
        return ()
    u, v = origin[:2], direction[:2]
    speed = float(np.linalg.norm(v))
    if not math.isfinite(speed) or speed <= 1.e-14:
        raise ValueError(_UNSTABLE)
    along = v / speed
    station = -float(u @ along) / speed
    # Signed perpendicular distance in the unit ellipse frame. This
    # avoids subtracting two large nearly equal quadratic terms.
    perpendicular = abs(float(u[0] * along[1] - u[1] * along[0]))
    margin = 1. - perpendicular
    if margin < -normalized_window:
        return ()
    # Resolve distinct transverse crossings before filtering by the arc.
    if margin <= normalized_window:
        raise ValueError(_UNSTABLE)
    spread = math.sqrt(margin * (1. + perpendicular)) / speed
    return station - spread, station + spread


def _recover_trim_point(curve, lo, hi, angle, parameter_tolerance):
    lap = math.ceil((lo - angle - parameter_tolerance) / math.tau)
    station = angle + lap * math.tau
    if station > hi + parameter_tolerance:
        return None
    return cad.Vector(curve.Value(min(hi, max(lo, station))).Coord())


def review_extended_line_conic(first, second):
    from UI.model.construction_geometry import _conic_curve_and_frame

    if not all(isinstance(edge, cad.Edge) and edge.is_valid for edge in (first, second)):
        raise ValueError('Select one straight edge and one circular or elliptical edge.')
    line, conic = (second, first) if first.geom_type in _CONICS else (first, second)
    if line.geom_type != cad.GeomType.LINE or conic.geom_type not in _CONICS or len(line.vertices()) != 2:
        raise ValueError('Select one straight edge and one circular or elliptical edge.')
    start, end = line.position_at(0.), line.position_at(1.)
    length = (end - start).length
    curve, frame, major, minor = _conic_curve_and_frame(conic)
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    center = cad.Vector(frame.Location().Coord())
    values = (*start, *end, *center, major, minor, lo, hi, length)
    if not all(math.isfinite(value) for value in values):
        raise ValueError(_UNSTABLE)
    tolerance = max(1.e-7, 48. * math.ulp(max(abs(value) for value in values)))
    if (tolerance > 1.e-4 or minor <= tolerance * 32. or not 1.e-9 < hi - lo <= math.tau + 1.e-8
            or length <= tolerance or max(abs(lo), abs(hi)) > 1.e4):
        raise ValueError(_UNSTABLE)
    x, y, z = (cad.Vector(direction.Coord()) for direction in
               (frame.XDirection(), frame.YDirection(), frame.Direction()))
    rel = start - center
    direction = (end - start) / length
    scale = np.array([major, minor, 1.])
    origin = np.array([rel.dot(axis) for axis in (x, y, z)]) / scale
    vector = np.array([direction.dot(axis) for axis in (x, y, z)]) / scale
    normalized_window = max(tolerance * 2. / minor, 2.e-10)
    if not np.isfinite(origin).all() or np.max(np.abs(origin)) > 1.e6 or normalized_window > 1.e-3:
        raise ValueError(_UNSTABLE)
    matches = []
    for station in _normalized_stations(origin, vector, length, tolerance, normalized_window):
        u, v, height = origin + station * vector
        # The plane crossing of a spatial line often lies nowhere near
        # the conic. Keep the actual radial and native parameter tests.
        if abs(height) > tolerance or abs(math.hypot(u, v) - 1.) > normalized_window:
            continue
        point = _recover_trim_point(curve, lo, hi, math.atan2(v, u), normalized_window)
        if point is None:
            continue
        if (point - (start + station * direction)).length > tolerance:
            raise ValueError(_UNSTABLE)
        if conic.distance_to(cad.Vertex(point)) > tolerance:
            raise ValueError(_UNSTABLE)
        matches.append((station, point))
    if not matches:
        raise ValueError('The extended straight edge does not meet the finite conic.')
    if len(matches) != 1:
        raise ValueError('The straight support meets the finite conic at more than one point.')
    (station, point), = matches
    travel = station if station < -tolerance else station - length if station > length + tolerance else 0.
    if abs(travel) > MAX_EXTENSION:
        raise ValueError('The required edge extension is outside the supported range.')
    if not travel and line.distance_to(cad.Vertex(point)) > tolerance:
        raise ValueError('The unextended edge does not contain the verified intersection.')
    straight = StraightExtension(start, end, travel)
    arc = StraightExtension(conic.position_at(0.), conic.position_at(1.), 0.)
    return (ExtendedLineReview(point, (straight, arc), finite_only=(1,)) if line is first else
            ExtendedLineReview(point, (arc, straight), finite_only=(0,)))


def build_extended_line_conic_point(kind, params, results, names):
    if kind != 'datum_point' or set(params) != {'method', 'references', 'extend_edges'}:
        raise ValueError('Invalid extended-edge point recipe.')
    edges = pinned_extension_edges(params['references'], results, names)
    return review_extended_line_conic(*edges).authorize(params['extend_edges'])
