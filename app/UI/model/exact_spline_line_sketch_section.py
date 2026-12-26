"""Finite two-sketch sections that do not need a monotone shared station."""
import math

import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.spline_edge_plane_point import _point_on_span, _rational_roots
from UI.model.sweep_curved_rail import _casteljau

from UI.model.sketch_surface_intersections import (
    _MAX_TOLERANCE, _curtain, _source_frame, _station_range, project_curve_to_plane,
)


EXACT_SPLINE_LINE_SKETCH_SECTION = 'curtain_sketch_exact_spline_line'
EXACT_SPLINE_LINE_SKETCH_ARCHIVE = 643
EXACT_SPLINE_LINE_RAIL_SECTION = 'curtain_sketch_exact_spline_line_rails'
EXACT_SPLINE_LINE_RAIL_ARCHIVE = 644
_SPLINE_RAIL_PARALLEL = 1.e-10
_MAX_RAIL_SPANS = 32
_MAX_RAIL_DEGREE = 10
_MAX_RAILS = 16
_SPLINES = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)


def is_open_spline_line_pair(first, second):
    if not isinstance(first, cad.Edge) or not isinstance(second, cad.Edge):
        return False

    def matches(spline, line):
        return spline.geom_type in _SPLINES and not spline.is_closed and line.geom_type == cad.GeomType.LINE

    return matches(first, second) or matches(second, first)


def _pair_frames(first, first_normal, second, second_normal):
    if not is_open_spline_line_pair(first, second):
        raise ValueError('Choose an open spline and one straight curve in another sketch.')
    if first.geom_type == cad.GeomType.LINE:
        spline, normal, line, line_normal = second, second_normal, first, first_normal
    else:
        spline, normal, line, line_normal = first, first_normal, second, second_normal
    source = _source_frame(spline, normal)
    target = _source_frame(line, line_normal)
    n, m = source.z_dir, target.z_dir
    if n.cross(m).length <= .01:
        raise ValueError('The two source sketch planes must be nonparallel.')
    start, end = line.position_at(0.), line.position_at(1.)
    along = (end - start).normalized()
    plane_normal = along.cross(m).normalized()
    return spline, line, source, target, along, plane_normal


def spline_line_sketch_defines_rails(first, first_normal, second, second_normal):
    if not is_open_spline_line_pair(first, second):
        return False
    _, _, source, _, _, plane_normal = _pair_frames(first, first_normal, second, second_normal)
    return abs(plane_normal.dot(source.z_dir)) <= _SPLINE_RAIL_PARALLEL


def exact_spline_line_sketch_intersection(first, first_normal, second, second_normal):
    """Intersect the spline extrusion with a finite-width straight curtain.

    Projection of the entire rational curve along its extrusion direction
    is exact. The planar Boolean only clips its parameter domain; it never
    has to infer a polynomial intersection curve between two surfaces.
    """
    spline, line, source, target, along, plane_normal = _pair_frames(first, first_normal, second, second_normal)
    n, m = source.z_dir, target.z_dir
    start = line.position_at(0.)
    denominator = plane_normal.dot(n)
    if abs(denominator) < 1.e-6:
        raise ValueError('The spline sweep is parallel to the straight sketch curtain.')

    # Dual of travel along m after projecting onto the straight curtain.
    # This bounds the entire native spline, not just endpoint or knot samples.
    dual = m - plane_normal * (m.dot(n) / denominator)
    scale = dual.length
    if not math.isfinite(scale) or scale < 1.e-9:
        raise ValueError('Could not bound the spline travel on the straight curtain.')
    low, high = _station_range(spline, cad.Plane(origin=start, z_dir=dual))
    pad = max(1.e-4, (high - low) * scale * 1.e-6)
    face = _curtain(line, target, low * scale - pad, high * scale + pad)
    pieces = project_curve_to_plane(spline, n, face, n, clip=True, all_pieces=True)
    for piece in pieces:
        if piece.is_closed or piece.geom_type != spline.geom_type:
            raise ValueError('The exact spline intersection must retain open native spline edges.')
        thickness = _station_range(piece, cad.Plane(origin=start, z_dir=plane_normal))
        extent = _station_range(piece, cad.Plane(origin=start, z_dir=along))
        if (max(map(abs, thickness)) > _MAX_TOLERANCE or extent[0] < -_MAX_TOLERANCE
                or extent[1] > line.length + _MAX_TOLERANCE):
            raise ValueError('The exact spline intersection escaped the finite straight curtain.')
        for station in (0., .2, .4, .6, .8, 1.):
            p = piece.position_at(station)
            q = p - n * ((p - source.origin).dot(n))
            if cad.Vertex(*tuple(q)).distance_to(spline) > _MAX_TOLERANCE:
                raise ValueError('The exact spline intersection escaped its original sketch curve.')
    return pieces


def _native_transverse_hits(spline, plane, *, periodic_seam=False):
    spans = _convert_edge(spline)
    if len(spans) > _MAX_RAIL_SPANS or any(len(span.poles) > _MAX_RAIL_DEGREE + 1 for span in spans):
        raise ValueError('The spline section exceeds its native span or degree limit.')
    magnitude = max(abs(value) for point in (plane.origin, *(p for span in spans for p in span.poles))
                    for value in point)
    tol = max(2.e-10, 32. * math.ulp(magnitude))
    hits = []
    for index, span in enumerate(spans):
        signed = np.array([(p - plane.origin).dot(plane.z_dir) for p in span.poles])
        if not np.isfinite(signed).all():
            raise ValueError('The selected spline and plane must have finite coordinates.')
        if np.max(np.abs(signed)) <= tol:
            raise ValueError('A finite span of the selected spline lies in the plane.')
        weights = np.array(span.weights)
        numerator = signed * weights
        derivative = (len(signed) - 1) * np.diff(numerator)
        for t in _rational_roots(signed, weights, tol):
            point = _point_on_span(span, t)
            speed = float(_casteljau(derivative, t) / _casteljau(weights, t))
            if not math.isfinite(speed) or abs(speed) <= max(32. * tol, 1.e-8):
                raise ValueError('The spline must cross the straight curtain without tangency.')
            if abs((point - plane.origin).dot(plane.z_dir)) > 2. * tol:
                raise ValueError('Could not verify an exact spline crossing on the straight curtain.')
            shared = None
            if hits and t == 0. and hits[-1][:2] == (index - 1, 1.):
                shared = hits[-1]
            elif (periodic_seam and hits and (index, t) == (len(spans)-1, 1.) and hits[0][:2] == (0, 0.)):
                shared = hits[0]
            if shared is not None:
                _, _, prior, prior_speed = shared
                if (prior - point).length > 2. * tol or prior_speed * speed <= 0.:
                    raise ValueError('The spline must cross the straight curtain without tangency.')
                continue  # Two exact span endpoints at one directed crossing.
            if any((earlier - point).length <= _MAX_TOLERANCE for _, _, earlier, _ in hits):
                raise ValueError('The exact spline section rails cannot be distinguished.')
            hits.append((index, t, point, speed))
            if len(hits) > _MAX_RAILS:
                raise ValueError('The intersection needs between 1 and 16 native edges.')
    if not hits:
        raise ValueError('The straight curtain does not meet the selected finite spline.')
    return tuple(point for _, _, point, _ in hits)


def exact_spline_line_sketch_rails(first, first_normal, second, second_normal):
    """Finite directed rails from transverse rational spline/plane hits."""
    frames = _pair_frames(first, first_normal, second, second_normal)
    return _finite_spline_section_rails(*frames)


def _finite_spline_section_rails(spline, line, source, target, along, plane_normal, *, periodic_seam=False):
    n, m = source.z_dir, target.z_dir
    if abs(plane_normal.dot(n)) > _SPLINE_RAIL_PARALLEL:
        raise ValueError('The sketch curves no longer define parallel spline section rails.')
    stretch = n.dot(along)
    if abs(stretch) < .01:
        raise ValueError('The straight line cannot bound both endpoints of the spline section rails.')
    start, end = line.position_at(0.), line.position_at(1.)
    crossings = _native_transverse_hits(spline, cad.Plane(origin=start, z_dir=plane_normal),
                                        periodic_seam=periodic_seam)
    if periodic_seam and len(crossings) % 2:
        raise ValueError('A periodic spline rail section must retain an even number of transverse crossings.')
    rails = []
    for point in crossings:
        if cad.Vertex(*tuple(point)).distance_to(spline) > _MAX_TOLERANCE:
            raise ValueError('Could not verify an exact spline crossing on the original curve.')
        endpoints = []
        for expected in (start, end):
            world = point + n * ((expected - point).dot(along) / stretch)
            foot = world - m * (world - start).dot(m)
            if (foot - expected).length > _MAX_TOLERANCE:
                raise ValueError('The exact spline rail escaped a straight sketch endpoint.')
            endpoints.append(world)
        rail = cad.Edge.make_line(*endpoints)
        _station_range(rail, target)
        if not rail.is_valid or rail.length <= _MAX_TOLERANCE:
            raise ValueError('The exact spline section collapsed to a point.')
        rails.append(rail)
    return tuple(rails)
