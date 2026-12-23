"""Unique native circle/ellipse nearest path on a straight-edged planar region.

Use rational quadratic charts only for finite region events. Reconstruct the
interior intervals as arcs of the actual projected circle or ellipse; chart
seams do not appear in the model or the saved link.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import BezierSpan
from UI.model.sketch_conic_polygon_closest import ProjectedConic
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE, SectionGroup, _check_interior_contacts, _track_nodes,
)
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_spline_polygon_closest import _merge_lines
from UI.model.sketch_spline_region_closest import RegionSpan


PLANAR_CONIC_REGION_CLOSEST = 'closest_planar_polygon_conic'
PLANAR_CONIC_REGION_ARCHIVE = 556
_TOL = 1.e-7
_AMBIGUOUS = 'The planar polygon has more than one nearest point along the selected conic.'


class ConicEventSpan(RegionSpan):
    ambiguous_message = _AMBIGUOUS
    unstable_message = 'The conic nearest active regions are numerically ambiguous.'


@dataclass(frozen=True)
class ConicChart:
    theta_lo: float
    theta_hi: float
    middle: float
    s_lo: float
    s_hi: float
    events: RegionSpan

    def angle(self, station):
        if station == 0.:
            return self.theta_lo
        if station == 1.:
            return self.theta_hi
        return self.middle + 2. * math.atan(self.s_lo + station * (self.s_hi - self.s_lo))

    @classmethod
    def from_conic(cls, conic, theta_lo, theta_hi, *, events_factory=ConicEventSpan):
        middle = (theta_lo + theta_hi) * .5
        a, b = (math.tan((theta - middle) * .5) for theta in (theta_lo, theta_hi))
        center = conic.center
        first = conic.A * math.cos(middle) + conic.B * math.sin(middle)
        second = conic.derivative(middle)

        def numerator(s):
            return center + first + 2. * second * s + (center - first) * (s * s)

        start_h = numerator(a)
        end_h = numerator(b)
        middle_h = start_h + (b - a) * (second + (center - first) * a)
        weights = (1. + a * a, 1. + a * b, 1. + b * b)
        poles = tuple(conic.frame.point(value / weight)
                      for value, weight in zip((start_h, middle_h, end_h), weights, strict=True))
        events = events_factory(BezierSpan(poles, weights), conic.frame)
        chart = cls(theta_lo, theta_hi, middle, a, b, events)
        for t in (0., .23, .61, 1.):
            if np.linalg.norm(events.xy(t) - conic.xy(chart.angle(t))) > 2.e-8:
                raise ValueError('Could not retain the exact projected conic chart.')
        return chart


def _merged_intervals(conic):
    count = max(1, math.ceil((conic.high - conic.low) / (math.pi * .5)))
    angles = np.linspace(conic.low, conic.high, count + 1)
    intervals = []
    for left, right in zip(angles, angles[1:]):
        chart = ConicChart.from_conic(conic, left, right)
        for a, b, regime in chart.events.intervals():
            lower, upper = chart.angle(a), chart.angle(b)
            if regime[0] == 'spline':
                # A nondegenerate projected conic never reverses its own
                # traversal. Its coordinate extrema are not BRep vertices.
                regime = ('conic',)
            if intervals and intervals[-1][2] == regime and abs(intervals[-1][1] - lower) <= 1.e-11:
                intervals[-1] = (intervals[-1][0], upper, regime)
            else:
                intervals.append((lower, upper, regime))
    return intervals


def nearest_conic_on_polygon_region(source, face):
    frame = PolygonRegion.from_face(face)
    conic = ProjectedConic.from_edge(source, frame)

    def closest(t):
        try:
            return frame.nearest(conic.xy(t))
        except ValueError as exc:
            raise ValueError(_AMBIGUOUS) from exc

    pieces = []
    for lo, hi, regime in _merged_intervals(conic):
        first, last = closest(lo), closest(hi)
        if regime[0] == 'vertex':
            if np.linalg.norm(first - last) > _TOL:
                raise ValueError('A vertex nearest region did not remain stationary.')
            continue
        if regime[0] == 'conic':
            edge = conic.exact_arc(lo, hi)
        elif np.linalg.norm(first - last) <= _TOL:
            if regime[2]:
                raise ValueError('The nearest conic edge projection is too short to retain.')
            continue
        elif regime[2]:
            edge = cad.Edge.make_line(frame.point(first), frame.point(last))
        else:
            raise ValueError('The nearest conic edge projection is not monotone.')
        if not edge.is_valid or edge.length <= _TOL:
            raise ValueError('The nearest conic path contains invalid native geometry.')
        for t in np.linspace(lo, hi, 7):
            point = cad.Vertex(*frame.point(closest(float(t))))
            if max(edge.distance_to(point), face.distance_to(point)) > _TOL:
                raise ValueError('The finite conic nearest path failed its native geometry certificate.')
        pieces.append(edge)
    if conic.reversed:
        pieces = [edge.reversed() for edge in reversed(pieces)]
    pieces = _merge_lines(pieces)
    if not 1 <= len(pieces) <= 16:
        raise ValueError('The nearest conic path must have between one and sixteen native curve pieces.')
    for a, b in zip(pieces, pieces[1:]):
        if (a.position_at(1.) - b.position_at(0.)).length > END_TOLERANCE:
            raise ValueError('The nearest conic path does not form one connected chain.')
    closed = (pieces[-1].position_at(1.) - pieces[0].position_at(0.)).length <= END_TOLERANCE
    if closed != source.is_closed:
        raise ValueError('The nearest conic path changed its open or closed topology.')
    nodes, directed = _track_nodes(pieces)
    _check_interior_contacts(pieces, cad.Plane(face), directed, nodes)
    return SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(pieces, 1)),
                        ((closed, tuple(edge.geom_type.name for edge in pieces)),))
