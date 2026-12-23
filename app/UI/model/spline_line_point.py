"""One native rational spline crossing with a bounded straight edge."""
import math

import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.spline_edge_plane_point import (
    SPLINE_POINT_EDGES,_canonical_spline_hits,_point_on_span,_rational_roots,
)
from UI.model.sweep_curved_rail import _casteljau


POINT_LINE_SPLINE = 'point_native_line_spline'
LINE_SPLINE_POINT_ARCHIVE = 548
_OVERLAP = 'The selected straight and spline edges overlap along a finite interval.'


def _transverse_frame(tangent):
    coordinate = min(range(3),key=lambda i:abs(tuple(tangent)[i]))
    axis = cad.Vector(*(float(i==coordinate) for i in range(3)))
    first = tangent.cross(axis).normalized()
    return first,tangent.cross(first).normalized()


def _longitudinal_contacts(span, controls, length, tolerance):
    """For a collinear span, distinguish isolated endpoint touch from overlap."""
    if max(controls) < -tolerance or min(controls) > length+tolerance:
        return ()
    weights = np.array(span.weights)
    roots = set()
    for terminal in (0.,length):
        signed = controls-terminal
        if np.max(np.abs(signed)) <= tolerance:
            raise ValueError(_OVERLAP)
        roots.update(_rational_roots(signed,weights,tolerance))
    breaks = sorted({0.,1.,*roots})
    for left,right in zip(breaks,breaks[1:]):
        mid = (left+right)*.5
        axial = _casteljau(weights*controls,mid)/_casteljau(weights,mid)
        if -tolerance <= axial <= length+tolerance:
            raise ValueError(_OVERLAP)
    return tuple(sorted(roots))


def _curve_hits(spans, origin, tangent, length, tolerance):
    normals = _transverse_frame(tangent)
    for index,span in enumerate(spans):
        relative = tuple(pole-origin for pole in span.poles)
        data = np.array([[point.dot(normal) for point in relative] for normal in normals])
        if not np.isfinite(data).all():
            raise ValueError('The selected edges must have finite support coordinates.')
        scales = np.max(np.abs(data),axis=1)
        axis = int(np.argmax(scales))
        if scales[axis] <= tolerance:
            axial = np.array([point.dot(tangent) for point in relative])
            stations = _longitudinal_contacts(span,axial,length,tolerance)
        else:
            stations = _rational_roots(data[axis],span.weights,tolerance)
        for station in stations:
            point = _point_on_span(span,station)
            offset = point-origin
            axial = offset.dot(tangent)
            # A root on one supporting plane may be far from the line.
            # Check both transverse coordinates and the actual line trim.
            if (-tolerance <= axial <= length+tolerance
                    and (offset-tangent*axial).length <= 2.*tolerance):
                yield index,station,point


def point_through_line_and_native_spline(first,second):
    if (isinstance(first,cad.Edge) and first.geom_type in SPLINE_POINT_EDGES):
        first,second = second,first
    if (not isinstance(first,cad.Edge) or first.geom_type != cad.GeomType.LINE or not first.is_valid
            or not isinstance(second,cad.Edge) or second.geom_type not in SPLINE_POINT_EDGES or not second.is_valid):
        raise ValueError('Select one straight edge and one finite Bézier or B-spline edge.')
    origin,end = first.position_at(0.),first.position_at(1.)
    direction = end-origin
    length = direction.length
    if not math.isfinite(length) or length <= 1.e-8:
        raise ValueError('The selected straight edge is too short to intersect.')
    try:
        spans = _convert_edge(second)
    except (ValueError,RuntimeError) as exc:
        raise ValueError('Could not retain the selected finite native spline edge.') from exc
    magnitude = max(abs(value) for point in (origin,end,*(pole for span in spans for pole in span.poles))
                    for value in point)
    if not math.isfinite(magnitude):
        raise ValueError('The selected edges must have finite support coordinates.')
    tolerance = max(2.e-10,32.*math.ulp(magnitude))
    hits = _canonical_spline_hits(second,len(spans),
                                  _curve_hits(spans,origin,direction/length,length,tolerance),tolerance)
    if not hits:
        raise ValueError('The selected straight and spline edges do not meet on their finite lengths.')
    if len(hits)!=1:
        raise ValueError('The selected straight and spline edges meet at more than one station.')
    point = hits[0][2]
    vertex = cad.Vertex(point)
    if max(first.distance_to(vertex),second.distance_to(vertex)) > max(2.*tolerance,1.e-7):
        raise ValueError('Could not verify the intersection on both selected finite edges.')
    return point
