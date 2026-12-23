"""One authored closed Fit Point Spline, evaluated on its original edges."""
from bisect import bisect_right
from dataclasses import dataclass
import math

import build123d as cad
from OCP.GCPnts import GCPnts_AbscissaPoint

from UI.model.closed_spline_path import _spans, _start_hits
from UI.model.plane_along_path import _native_derivative, _native_path_sample, native_path_length
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name


POINT_CLOSED_FIT = 'point_along_closed_fit_loop'
PLANE_CLOSED_FIT = 'plane_along_closed_fit_loop'
CLOSED_FIT_ARCHIVE = 552
FIT_LOOP_KIND = 'sketch_fit_loop'
_PATH_ERROR = 'The saved full closed Fit Point Spline is missing, trimmed, or changed segment order.'
_JOIN_ERROR = 'The closed fit spline has a gap or an ambiguous join.'


@dataclass(frozen=True)
class FitLoop:
    edges: tuple
    frame: cad.Plane
    analytic: bool = False


def _fit_records(sketch, seed):
    if not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        return None
    normal = tuple(sketch.plane.z_dir)
    matches = []
    for entity, tool in zip(sketch.entities, sketch.tools, strict=True):
        if entity.get('type') != 'fit_spline' or entity.get('fit_closed') is not True:
            continue
        edges = tuple(indexed_sketch_edges(tool, normal))
        tokens = tuple(sketch_curve_name(entity, i) for i, _ in edges)
        if seed not in tokens:
            continue
        # The source record explicitly denotes the full authoring loop.
        # Never connect a trimmed remainder to an unrelated neighboring fit.
        forbidden = bool(getattr(tool, 'curve_spans', None) or getattr(tool, 'corner_limits', None)
                         or entity.get('curve_spans') or entity.get('construction'))
        if forbidden or len(set(tokens)) != len(tokens) or not 3 <= len(tokens) <= 64:
            raise ValueError(_PATH_ERROR)
        matches.append((tokens, tuple(edge for _, edge in edges)))
    if len(matches) > 1:
        raise ValueError(_PATH_ERROR)
    return matches[0] if matches else None


def closed_fit_reference(sketch, feature_id, selected):
    if not selected or len(set(selected)) != len(selected):
        return None
    if not (record := _fit_records(sketch, selected[0])):
        return None
    tokens, _ = record
    if len(selected) != 1 and set(selected) != set(tokens):
        return None  # The open-chain command can still use an explicit subset.
    return {'kind': FIT_LOOP_KIND, 'feature_id': feature_id, 'curves': list(tokens)}


def resolve_closed_fit_path(reference, results):
    if (not isinstance(reference, dict) or set(reference) != {'kind', 'feature_id', 'curves'}
            or reference.get('kind') != FIT_LOOP_KIND or not isinstance(reference.get('feature_id'), str)
            or not isinstance(tokens := reference.get('curves'), (list, tuple))
            or not 3 <= len(tokens) <= 64 or any(not isinstance(token, str) for token in tokens)):
        raise ValueError(_PATH_ERROR)
    sketch = results.get(reference['feature_id'])
    record = _fit_records(sketch, tokens[0])
    if not record or record[0] != tuple(tokens):
        raise ValueError(_PATH_ERROR)
    return FitLoop(record[1], sketch.plane)


@dataclass(frozen=True)
class NativeFitSegment:
    edge: cad.Edge
    adaptor: object
    curve: object
    knots: tuple
    controls: tuple
    tolerance: float
    length: float

    @classmethod
    def from_edge(cls, edge, *, analytic=False):
        if not edge.is_valid:
            raise ValueError(_PATH_ERROR)
        if analytic and edge.geom_type in (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
            adaptor = edge.geom_adaptor()
            first, last = adaptor.FirstParameter(), adaptor.LastParameter()
            if edge.is_closed or not (math.isfinite(first) and math.isfinite(last) and first < last):
                raise ValueError(_PATH_ERROR)
            if edge.geom_type != cad.GeomType.LINE and last - first >= math.tau - 1.e-9:
                raise ValueError(_PATH_ERROR)
            magnitude = max(abs(v) for u in (first, last) for v in adaptor.Value(u).Coord())
            curve, knots, controls, tolerance = None, (first, last), (), max(2.e-9, 64. * math.ulp(magnitude))
        else:
            adaptor, curve, knots, controls, tolerance = _spans(edge, closed=False)
        length = native_path_length(edge)
        if not math.isfinite(length) or length <= 1.e-7:
            raise ValueError(_PATH_ERROR)
        return cls(edge, adaptor, curve, knots, controls, tolerance, length)

    def parameter(self, span, local):
        left, right = self.knots[span:span + 2]
        return left + (right - left) * local

    def endpoint(self, logical_end):
        parameter = self.knots[-1] if logical_end == self.edge.is_forward else self.knots[0]
        return parameter, cad.Vector(self.adaptor.Value(parameter).Coord())

    def tangent(self, parameter):
        _, tangent = _native_derivative(self.adaptor, parameter)
        return tangent if self.edge.is_forward else -tangent

    def station(self, parameter):
        first, last = self.knots[0], self.knots[-1]
        if parameter == first:
            distance = 0.
        elif parameter == last:
            distance = self.length
        else:
            distance = GCPnts_AbscissaPoint.Length_s(self.adaptor, first, parameter, 1.e-10)
            if not 0. < distance < self.length:
                raise ValueError('The selected start point has no unique native spline station.')
        return distance if self.edge.is_forward else self.length - distance

    def _analytic_parameter(self, point):
        first, last = self.knots
        if self.edge.geom_type == cad.GeomType.LINE:
            line = self.adaptor.Line()
            return (point - cad.Vector(line.Location().Coord())).dot(cad.Vector(line.Direction().Coord()))
        support = self.adaptor.Circle() if self.edge.geom_type == cad.GeomType.CIRCLE else self.adaptor.Ellipse()
        frame = support.Position()
        major, minor = ((support.Radius(),) * 2 if self.edge.geom_type == cad.GeomType.CIRCLE
                        else (support.MajorRadius(), support.MinorRadius()))
        relative = point - cad.Vector(frame.Location().Coord())
        x, y = (cad.Vector(axis.Coord()) for axis in (frame.XDirection(), frame.YDirection()))
        return first + (math.atan2(relative.dot(y) / minor, relative.dot(x) / major) - first) % math.tau

    def supporting_points(self):
        if self.controls:
            yield from (pole for span in self.controls for pole in span.poles)
        elif self.edge.geom_type == cad.GeomType.LINE:
            yield from (self.endpoint(which)[1] for which in (False, True))
        else:
            # Three distinct points of a nondegenerate conic certify its plane,
            # but a very short trim may make them numerically collinear. Use
            # the full native conic basis, not three near-coincident samples.
            support = self.adaptor.Circle() if self.edge.geom_type == cad.GeomType.CIRCLE else self.adaptor.Ellipse()
            frame = support.Position()
            center = cad.Vector(frame.Location().Coord())
            major, minor = ((support.Radius(),) * 2 if self.edge.geom_type == cad.GeomType.CIRCLE
                            else (support.MajorRadius(), support.MinorRadius()))
            yield center
            yield center + cad.Vector(frame.XDirection().Coord()) * major
            yield center + cad.Vector(frame.YDirection().Coord()) * minor

    def start_hits(self, point):
        if not self.controls:
            if not isinstance(point, cad.Vector) or not all(math.isfinite(v) for v in point):
                raise ValueError('The selected start point must lie on the closed path.')
            first, last = self.knots
            for endpoint in (first, last):
                exact = cad.Vector(self.adaptor.Value(endpoint).Coord())
                if (point - exact).length <= self.tolerance:
                    yield endpoint
                    return
            parameter = self._analytic_parameter(point)
            if first < parameter < last:
                exact = cad.Vector(self.adaptor.Value(parameter).Coord())
                if (point - exact).length <= self.tolerance:
                    yield parameter
            return
        for span, local, _ in _start_hits(self.edge, self.controls, point, self.tolerance):
            parameter = self.parameter(span, local)
            exact = cad.Vector(self.adaptor.Value(parameter).Coord())
            if (point - exact).length <= 2. * self.tolerance:
                yield parameter


@dataclass(frozen=True)
class MeasuredFitLoop:
    segments: tuple
    offsets: tuple

    @property
    def length(self):
        return self.offsets[-1]

    @classmethod
    def make(cls, path, *, plane):
        if not isinstance(path, FitLoop) or not (2 if path.analytic else 3) <= len(path.edges) <= 64:
            raise ValueError(_PATH_ERROR)
        segments = tuple(NativeFitSegment.from_edge(edge, analytic=path.analytic) for edge in path.edges)
        if sum(len(s.controls) for s in segments) > 128:
            raise ValueError(_PATH_ERROR)
        for previous, following in zip(segments, (*segments[1:], segments[0])):
            end, a = previous.endpoint(True)
            begin, b = following.endpoint(False)
            tolerance = max(previous.tolerance, following.tolerance)
            if (a - b).length > 2. * tolerance:
                raise ValueError(_JOIN_ERROR)
            if plane and (previous.tangent(end) - following.tangent(begin)).length > 1.e-7:
                raise ValueError('The closed fit spline has a corner instead of one continuous tangent.')
        if plane:
            for segment in segments:
                if any(abs((pole - path.frame.origin).dot(path.frame.z_dir)) > 2. * segment.tolerance
                       for pole in segment.supporting_points()):
                    raise ValueError('A closed fit spline plane needs one planar source.')
                if segment.curve is None:
                    continue
                degree = segment.curve.Degree()
                if any(segment.curve.Multiplicity(i) >= degree
                       for i in range(2, getattr(segment.curve, 'NbKnots', lambda: 2)())):
                    raise ValueError('The closed fit spline has a corner instead of one continuous tangent.')
        offsets = tuple(math.fsum(s.length for s in segments[:i]) for i in range(len(segments) + 1))
        if not all(math.isfinite(v) for v in offsets) or any(b <= a for a, b in zip(offsets, offsets[1:])):
            raise ValueError(_PATH_ERROR)
        return cls(segments, offsets)

    def start_station(self, point):
        hits = {}
        for i, segment in enumerate(self.segments):
            for parameter in segment.start_hits(point):
                local = segment.station(parameter)
                if local == 0. or local == segment.length:
                    # Only merge actual adjacent endpoints of the same
                    # authored joint. A nearby interior crossing remains distinct.
                    index = (i if local == 0. else i + 1) % len(self.segments)
                    key, station = ('joint', index), self.offsets[index]
                else:
                    key, station = ('interior', i, parameter), self.offsets[i] + local
                hits[key] = station
        if not hits:
            raise ValueError('The selected start point must lie on the closed path.')
        if len(hits) != 1:
            raise ValueError('The selected start point has more than one native spline station.')
        return next(iter(hits.values()))

    def sample(self, point, mode, distance, reverse):
        if type(reverse) is not bool or mode not in ('relative', 'distance') or not math.isfinite(distance):
            raise ValueError('Choose a finite distance or relative position on one full loop.')
        start = self.start_station(point)
        travel = self.length * distance if mode == 'relative' else distance
        tolerance = max(1.e-9, self.length * 1.e-10)
        if travel < -tolerance or travel > self.length + tolerance:
            raise ValueError('The selected distance must stay within one full loop.')
        if travel <= tolerance or travel >= self.length - tolerance:
            target = start
        else:
            target = (start + (-travel if reverse else travel)) % self.length
        index = min(bisect_right(self.offsets, target) - 1, len(self.segments) - 1)
        segment = self.segments[index]
        _, parameter = _native_path_sample(segment.edge, target - self.offsets[index])
        return segment, parameter


def point_along_closed_fit(path, start, mode, value, *, reverse=False):
    segment, parameter = MeasuredFitLoop.make(path, plane=False).sample(start, mode, value, reverse)
    return cad.Vector(segment.adaptor.Value(parameter).Coord())


def plane_along_closed_fit(path, start, mode, value, *, reverse=False, roll=0.):
    if not math.isfinite(roll) or abs(roll) > 360.:
        raise ValueError('The closed path plane roll must be between −360° and 360°.')
    segment, parameter = MeasuredFitLoop.make(path, plane=True).sample(start, mode, value, reverse)
    tangent = segment.tangent(parameter) * (-1. if reverse else 1.)
    binormal = path.frame.z_dir
    binormal = (binormal - tangent * binormal.dot(tangent)).normalized()
    angle = math.radians(roll)
    axis = binormal * math.cos(angle) + tangent.cross(binormal) * math.sin(angle)
    return cad.Plane(cad.Vector(segment.adaptor.Value(parameter).Coord()), x_dir=axis, z_dir=tangent)
