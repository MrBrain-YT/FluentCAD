"""One unique construction point on a finite rational spline and a plane."""
import math

import build123d as cad
import numpy as np

from UI.model.bernstein_section_clipping import _stations
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sweep_curved_rail import _casteljau


POINT_SPLINE_PLANE = 'point_native_spline_plane'
SPLINE_POINT_ARCHIVE = 547
SPLINE_POINT_EDGES = frozenset((cad.GeomType.BEZIER,cad.GeomType.BSPLINE))


def _point_on_span(span, station):
    origin = span.poles[0]
    points = np.array([(*((point-origin)*weight),weight)
                       for point,weight in zip(span.poles,span.weights,strict=True)])
    value = _casteljau(points,station)
    if not np.isfinite(value).all() or value[3] <= 0.:
        raise ValueError('The selected spline edge has no finite rational point.')
    return origin+cad.Vector(*(value[:3]/value[3]))


def _span_plane_roots(span, plane, tolerance):
    signed = np.array([(pole-plane.origin).dot(plane.z_dir) for pole in span.poles])
    if not np.isfinite(signed).all():
        raise ValueError('The selected spline and plane must have finite coordinates.')
    if np.max(np.abs(signed)) <= tolerance:
        raise ValueError('A finite span of the selected spline lies in the plane.')
    yield from _rational_roots(signed,span.weights,tolerance)


def _rational_roots(signed, weights, tolerance):
    # A positive rational denominator leaves exactly the roots of the
    # homogeneous Bernstein numerator, including stationary contacts.
    weights = np.array(weights)
    numerator = signed*weights
    if abs(signed[0]) <= tolerance:
        yield 0.
    for station in _stations(numerator):
        residual = _casteljau(numerator,station)/_casteljau(weights,station)
        if abs(residual) <= tolerance:
            yield station
    if abs(signed[-1]) <= tolerance:
        yield 1.


def point_at_native_spline_and_plane(edge,plane):
    if not isinstance(edge,cad.Edge) or edge.geom_type not in SPLINE_POINT_EDGES or not edge.is_valid:
        raise ValueError('Select one finite native Bézier or B-spline model edge.')
    if not isinstance(plane,cad.Plane):
        raise ValueError('Select one reference plane or planar model face.')
    try:
        spans = _convert_edge(edge)
    except (ValueError,RuntimeError) as exc:
        raise ValueError('Could not retain the selected finite native spline edge.') from exc
    magnitude = max(abs(value) for point in (plane.origin,*(pole for span in spans for pole in span.poles))
                    for value in point)
    if not math.isfinite(magnitude):
        raise ValueError('The selected spline and plane must have finite coordinates.')
    tolerance = max(2.e-10,32.*math.ulp(magnitude))
    candidates = ((index,station,_point_on_span(span,station))
                  for index,span in enumerate(spans) for station in _span_plane_roots(span,plane,tolerance))
    hits = _canonical_spline_hits(edge,len(spans),candidates,tolerance)
    if not hits:
        raise ValueError('The plane does not meet the selected finite spline edge.')
    if len(hits)!=1:
        raise ValueError('The selected spline edge meets the plane at more than one station.')
    point = hits[0][2]
    if (abs((point-plane.origin).dot(plane.z_dir)) > 2.*tolerance
            or edge.distance_to(cad.Vertex(point)) > max(2.*tolerance,1.e-7)):
        raise ValueError('Could not verify the intersection on the selected finite spline edge.')
    return point


def _canonical_spline_hits(edge,span_count,candidates,tolerance):
    hits = []
    for index,station,point in candidates:
        # Distinct close roots are not a shared native knot.
        if (hits and station == 0. and hits[-1][:2] == (index-1,1.)
                and (point-hits[-1][2]).length <= tolerance):
            continue
        hits.append((index,station,point))
    if (len(hits)>1 and edge.is_closed and hits[0][:2] == (0,0.)
            and hits[-1][:2] == (span_count-1,1.) and (hits[0][2]-hits[-1][2]).length <= tolerance):
        hits.pop()
    return hits
