"""Unique native spline nearest path on a finite straight-edged planar region.

All candidates share the positive squared rational denominator. Once the
projected source crosses neither a boundary nor a segment's clamping limit,
each squared distance numerator is a Bernstein polynomial. Isolate their
pairwise equality events before choosing the lower envelope.
"""
from itertools import combinations

import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_intersection_groups import (
    END_TOLERANCE, SectionGroup, _check_interior_contacts, _track_nodes,
)
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_spline_polygon_closest import ProjectedSpan, SPLINE_KINDS, _merge_lines, _roots, _unique
from UI.model.variable_ring_loft import bernstein_product


PLANAR_SPLINE_REGION_CLOSEST = 'closest_planar_polygon_spline'
PLANAR_SPLINE_REGION_ARCHIVE = 555
_TOL = 1.e-7
_MAX_EVENTS = 4096
_MAX_PAIRS = 30000
_AMBIGUOUS = 'The planar polygon has more than one nearest point along the selected spline.'
_BUDGET = 'The finite spline nearest path exceeds its active-region event budget.'


def _square(values):
    return np.asarray(bernstein_product(values, values))


class RegionSpan:
    ambiguous_message = _AMBIGUOUS
    unstable_message = 'The spline nearest active regions are numerically ambiguous.'

    def __init__(self, source, region):
        self.region = region
        self.span = ProjectedSpan.from_span(source, region)
        self.lengths = np.sqrt(region.squares)
        self.tangents = region.directions / self.lengths[:, None]
        self.normals = np.column_stack((-self.tangents[:, 1], self.tangents[:, 0]))
        self.axes = np.eye(2)

    def xy(self, parameter):
        return self.span.xy(parameter)

    def partition(self):
        stations = [0., 1.]
        for anchor, tangent, normal, length in zip(
                self.region.anchors, self.tangents, self.normals, self.lengths, strict=True):
            for origin, direction in ((anchor, normal), (anchor, tangent), (anchor + tangent * length, tangent)):
                stations.extend(_roots(self.span.scalar(direction, origin)))
            stations.extend(_roots(self.span.scalar_speed(tangent)))
        for axis in self.axes:
            stations.extend(_roots(self.span.scalar_speed(axis)))
        partition = _unique(stations)
        if len(partition) > _MAX_EVENTS:
            raise ValueError(_BUDGET)
        return partition

    def _active_distance(self, point, index, coefficients):
        anchor = self.region.anchors[index]
        tangent = self.tangents[index]
        along = (point - anchor) @ tangent
        length = self.lengths[index]
        state = 0 if along <= 0. else 2 if along >= length else 1
        key = index, state
        if key not in coefficients:
            if state == 1:
                coefficients[key] = _square(self.span.scalar(self.normals[index], anchor))
            else:
                vertex = anchor if state == 0 else anchor + self.region.directions[index]
                coefficients[key] = sum(_square(self.span.scalar(axis, vertex)) for axis in self.axes)
        return key

    def needs_polygon_events(self, point):
        return not self.region.in_material(point)

    def events(self):
        base = self.partition()
        events = list(base)
        coefficients, roots = {}, {}
        pairs_checked = 0
        for lo, hi in zip(base, base[1:]):
            middle = self.xy((lo + hi) * .5)
            if not self.needs_polygon_events(middle):
                continue
            keys = tuple(self._active_distance(middle, i, coefficients) for i in range(len(self.lengths)))
            pairs_checked += len(keys) * (len(keys) - 1) // 2
            if pairs_checked > _MAX_PAIRS:
                raise ValueError(_BUDGET)
            for pair in combinations(keys, 2):
                if pair not in roots:
                    a, b = pair
                    # Identically equal branches contribute no isolated event.
                    # nearest() still rejects equal distinct feet throughout.
                    roots[pair] = _roots(coefficients[a] - coefficients[b])
                events.extend(t for t in roots[pair] if lo < t < hi)
                if len(events) > _MAX_EVENTS:
                    raise ValueError(_BUDGET)
        return _unique(events)

    def nearest(self, t):
        try:
            return self.region.nearest(self.xy(t))
        except ValueError as exc:
            raise ValueError(self.ambiguous_message) from exc

    def regime(self, t):
        point = self.xy(t)
        foot = self.nearest(t)
        if np.linalg.norm(point - foot) <= 1.e-10:
            return 'spline', *(self.span.speed_sign(t, axis) for axis in self.axes)
        for i, vertex in enumerate(self.region.anchors):
            if np.linalg.norm(foot - vertex) <= 1.e-10:
                return 'vertex', i
        for i, (anchor, tangent, normal, length) in enumerate(zip(
                self.region.anchors, self.tangents, self.normals, self.lengths, strict=True)):
            along = (foot - anchor) @ tangent
            if 0. < along < length and abs((foot - anchor) @ normal) <= 1.e-10:
                return 'edge', i, self.span.speed_sign(t, tangent)
        raise ValueError('Could not establish the finite spline nearest feature.')

    def intervals(self):
        stations = self.events()
        # At a double root the same branch may win on both sides, yet its
        # exact tied foot can be distinct. Do not review only the intervals.
        for t in stations:
            self.nearest(t)
        intervals = []
        for lo, hi in zip(stations, stations[1:]):
            regime = self.regime((lo + hi) * .5)
            if any(self.regime(lo + (hi - lo) * t) != regime for t in (.13, .37, .63, .87)):
                raise ValueError(self.unstable_message)
            if intervals and intervals[-1][2] == regime:
                intervals[-1] = (intervals[-1][0], hi, regime)
            else:
                intervals.append((lo, hi, regime))
        return intervals

    def pieces(self, face):
        for lo, hi, regime in self.intervals():
            first, last = self.nearest(lo), self.nearest(hi)
            branch = regime[0]
            if branch == 'vertex':
                if np.linalg.norm(first - last) > _TOL:
                    raise ValueError('A vertex nearest region did not remain stationary.')
                continue
            if branch == 'spline':
                if not any(regime[1:]):
                    raise ValueError('The nearest spline span collapses or doubles back.')
                edge = self.span.exact_edge(lo, hi)
            else:
                if np.linalg.norm(first - last) <= _TOL:
                    if regime[2]:
                        raise ValueError('The nearest spline edge projection is too short to retain.')
                    continue
                if not regime[2]:
                    raise ValueError('The nearest spline edge projection is not monotone.')
                edge = cad.Edge.make_line(self.region.point(first), self.region.point(last))
            if not edge.is_valid or edge.length <= _TOL:
                raise ValueError('The nearest spline path contains invalid native geometry.')
            # Independent verification against the actual finite BRep and
            # emitted edge; the branch selection above is event-based.
            for station in np.linspace(lo, hi, 7):
                candidate = cad.Vertex(*self.region.point(self.nearest(float(station))))
                if max(edge.distance_to(candidate), face.distance_to(candidate)) > _TOL:
                    raise ValueError('The finite spline nearest path failed its native geometry certificate.')
            yield edge


def nearest_spline_on_polygon_region(source, face):
    if not isinstance(source, cad.Edge) or source.geom_type not in SPLINE_KINDS or not source.is_valid:
        raise ValueError('Choose a nondegenerate native spline for finite polygon Closest Point.')
    frame = PolygonRegion.from_face(face)
    native = _convert_edge(source)
    if len(native) > 16:
        raise ValueError('The finite spline nearest path supports at most sixteen source spans.')
    pieces = _merge_lines([edge for span in native for edge in RegionSpan(span, frame).pieces(face)])
    if not 1 <= len(pieces) <= 16:
        raise ValueError('The nearest spline path must have between one and sixteen native curve pieces.')
    for a, b in zip(pieces, pieces[1:]):
        if (a.position_at(1.) - b.position_at(0.)).length > END_TOLERANCE:
            raise ValueError('The nearest spline path does not form one connected chain.')
    closed = (pieces[-1].position_at(1.) - pieces[0].position_at(0.)).length <= END_TOLERANCE
    if closed != source.is_closed:
        raise ValueError('The nearest spline path changed its open or closed topology.')
    nodes, directed = _track_nodes(pieces)
    _check_interior_contacts(pieces, cad.Plane(face), directed, nodes)
    return SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(pieces, 1)),
                        ((closed, tuple(edge.geom_type.name for edge in pieces)),))
