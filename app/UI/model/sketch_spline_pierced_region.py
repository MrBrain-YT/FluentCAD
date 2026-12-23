"""Unique native spline nearest path on a polygonal face pierced by circles.

Each round opening is strictly surrounded by material. Its internal
points can only have nearest feet on its own rim: a line to any other
boundary would first hit that rim. Elsewhere the round holes cannot win
against the polygonal region, so no mixed rational/radical distance
comparison or point sampling decides the active feature.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_eccentric_planar_region import EccentricDisk, native_circular_roles
from UI.model.sketch_conic_round_closest import _det_product, _dot_product
from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup, _check_interior_contacts, _track_nodes
from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS, _evaluate, _merge_lines, _rational_derivative, _roots, _unique
from UI.model.sketch_spline_region_closest import RegionSpan
from UI.model.sketch_trimmed_round_closest import _curve_arc
from UI.model.variable_ring_loft import bernstein_product

PLANAR_SPLINE_PIERCED_CLOSEST = 'closest_planar_pierced_spline'
PLANAR_SPLINE_PIERCED_ARCHIVE = 557
_TOL = 1.e-7
_BOUNDARY = 'Select one native polygonal planar face with one to four separated circular holes.'
_TIE = 'The nearest point at a circular opening center is not unique.'


def has_circular_opening(face):
    return any(len(edges := tuple(wire.edges())) == 1 and edges[0].geom_type == cad.GeomType.CIRCLE
               and edges[0].is_closed and wire.is_closed for wire in face.inner_wires())


@dataclass(frozen=True)
class RoundHole:
    center: np.ndarray
    radius: float


@dataclass(frozen=True)
class PiercedPolygon:
    base: PolygonRegion
    holes: tuple[RoundHole, ...]

    @classmethod
    def from_face(cls, face):
        if not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE:
            raise ValueError(_BOUNDARY)
        rounds, others = [], []
        for hole in face.inner_wires():
            edges = tuple(hole.edges())
            if len(edges) == 1 and edges[0].geom_type == cad.GeomType.CIRCLE and edges[0].is_closed and hole.is_closed:
                rounds.append(BRepAdaptor_Curve(edges[0].wrapped).Circle())
            else:
                others.append(hole)
        if not 1 <= len(rounds) <= 4 or len(others) + len(rounds) > 5:
            raise ValueError(_BOUNDARY)
        base_face = cad.Face(face.outer_wire(), others)
        base = PolygonRegion.from_face(base_face)
        holes = []
        normal = base.x_axis.cross(base.y_axis).normalized()
        for circle in rounds:
            center = cad.Vector(*circle.Location().Coord())
            p, r = base.coordinates(center), circle.Radius()
            axis = cad.Vector(*circle.Axis().Direction().Coord())
            if (not math.isfinite(r) or r <= _TOL or abs((center - base.origin).dot(normal)) > _TOL
                    or abs(axis.dot(normal)) < 1. - 1.e-10 or not np.isfinite(p).all()
                    or not base.in_material(p) or np.min(np.linalg.norm(base.feet(p) - p, axis=1)) <= r + 4. * _TOL
                    or any(np.linalg.norm(p - old.center) <= r + old.radius + 4. * _TOL for old in holes)):
                raise ValueError(_BOUNDARY)
            holes.append(RoundHole(p, r))
        if not math.isclose(base_face.area - math.fsum(math.pi * h.radius ** 2 for h in holes),
                            face.area, rel_tol=1.e-9, abs_tol=_TOL):
            raise ValueError(_BOUNDARY)
        return cls(base, tuple(holes))

    def inside_hole(self, p):
        for i, hole in enumerate(self.holes):
            if np.linalg.norm(p - hole.center) < hole.radius - 1.e-10:
                return i
        return None

    def nearest(self, p):
        index = self.inside_hole(p)
        if index is None:
            return self.base.nearest(p)
        hole = self.holes[index]
        ray = p - hole.center
        distance = np.linalg.norm(ray)
        if distance <= _TOL:
            raise ValueError(_TIE)
        return hole.center + ray * (hole.radius / distance)


def polygonal_opening_roles(face, edges):
    frame = PiercedPolygon.from_face(face)
    outline = frame.base.loops[0]
    low, high = np.min(outline, axis=0), np.max(outline, axis=0)
    # Anchor to the bounded outer chart, not the changing radii or to
    # native wire enumeration. Normalized positions stay in [-1, 1].
    center = (low + high) * .5
    scale = float(np.max(high - low)) * .5
    if not math.isfinite(scale) or scale <= _TOL:
        raise ValueError(_BOUNDARY)
    roles = native_circular_roles(frame.base, frame.holes, scale, edges, relative_origin=center)
    anchors = frame.base.anchors
    directions = frame.base.directions
    lengths_squared = frame.base.squares
    for i, edge in enumerate(edges):
        if roles[i] != 'projected' or edge.geom_type != cad.GeomType.LINE:
            continue
        first, last = (frame.base.coordinates(edge.position_at(t)) for t in (0., 1.))
        matches = np.ones(len(anchors), dtype=bool)
        for point in (first, last):
            fraction = np.sum((point - anchors) * directions, axis=1) / lengths_squared
            clamped = anchors + np.clip(fraction, 0., 1.)[:, None] * directions
            matches &= np.linalg.norm(point - clamped, axis=1) <= _TOL
        if np.any(matches):
            roles[i] = 'polygon'
    return roles


class PiercedSpan(RegionSpan):
    def __init__(self, source, pierced):
        super().__init__(source, pierced.base)
        self.pierced = pierced
        self.round_events = tuple(self._round_polynomials(hole) for hole in pierced.holes)

    def needs_polygon_events(self, point):
        return (bool(len(self.lengths)) and self.pierced.inside_hole(point) is None
                and super().needs_polygon_events(point))

    def _round_polynomials(self, hole):
        h = self.span.homogeneous - self.span.weights[:, None] * hole.center
        w2 = np.array(bernstein_product(self.span.weights, self.span.weights))
        numerator = _dot_product(h, h)
        turn = _det_product(h, (len(h) - 1) * np.diff(h, axis=0))
        return numerator - hole.radius ** 2 * w2, _rational_derivative(numerator, w2), turn, h[:, 0], h[:, 1]

    def partition(self):
        stations = super().partition()
        result = _unique([*stations, *(root for event in self.round_events for values in event for root in _roots(values))])
        if len(result) > 1024:
            raise ValueError('The finite spline nearest path exceeds its active-region event budget.')
        return result

    def nearest(self, t):
        return self.pierced.nearest(self.xy(t))

    def regime(self, t):
        index = self.pierced.inside_hole(self.xy(t))
        if index is None:
            return super().regime(t)
        turn = self.round_events[index][2]
        value = float(_evaluate(turn, t))
        sign = 0 if abs(value) <= 1.e-12 * max(1., float(np.max(np.abs(turn)))) else 1 if value > 0 else -1
        return 'rim', index, sign

    def reviewed_runs(self):
        stations = self.events()
        for t in stations:
            self.nearest(t)
        runs = []
        for lo, hi in zip(stations, stations[1:]):
            regime = self.regime((lo + hi) / 2.)
            if any(self.regime(lo + q * (hi - lo)) != regime for q in (.13, .37, .63, .87)):
                raise ValueError(self.unstable_message)
            sweep = 0.
            if regime[0] == 'rim':
                hole = self.pierced.holes[regime[1]]
                a, b = (self.xy(x) - hole.center for x in (lo, hi))
                sweep = math.atan2(float(np.linalg.det(np.stack((a, b)))), float(a @ b))
                if abs(sweep) > math.pi / 2. + 1.e-8 or sweep * regime[2] < -1.e-10:
                    raise ValueError('The nearest circular opening traversal is ambiguous.')
            if runs:
                a, _, branch, angle = runs[-1]
                if branch == regime:
                    runs[-1] = a, hi, branch, angle + sweep
                    continue
                if branch[0] == regime[0] == 'spline':
                    # An extremum in one coordinate need not split the
                    # native curve if another coordinate stays monotone.
                    signs = tuple(x if x == y else 0 for x, y in zip(branch[1:], regime[1:], strict=True))
                    if any(signs):
                        runs[-1] = a, hi, ('spline', *signs), 0.
                        continue
            runs.append((lo, hi, regime, sweep))
        return runs

    def _projected_piece(self, lo, hi):
        return self.span.exact_edge(lo, hi)

    def pieces(self, face):
        for lo, hi, regime, sweep in self.reviewed_runs():
            first, last = self.nearest(lo), self.nearest(hi)
            branch, *args = regime
            if branch == 'vertex':
                if np.linalg.norm(first - last) > _TOL:
                    raise ValueError('A vertex nearest region did not remain stationary.')
                continue
            if branch == 'rim':
                hole = self.pierced.holes[args[0]]
                if abs(sweep) * hole.radius <= _TOL:
                    if args[1]:
                        raise ValueError('The circular opening projection is too short to retain.')
                    continue
                if abs(sweep) > math.tau + 1.e-9 or not args[1]:
                    raise ValueError('The nearest circular opening traversal is ambiguous.')
                ray = first - hole.center
                edge = _curve_arc(self.region.point(hole.center), self.region.x_axis, self.region.y_axis,
                                  hole.radius, math.atan2(float(ray[1]), float(ray[0])), sweep, _TOL)
            elif branch == 'spline':
                if not any(args):
                    raise ValueError('The nearest spline span collapses or doubles back.')
                edge = self._projected_piece(lo, hi)
            else:
                if np.linalg.norm(first - last) <= _TOL:
                    if args[1]:
                        raise ValueError('The nearest spline edge projection is too short to retain.')
                    continue
                edge = cad.Edge.make_line(self.region.point(first), self.region.point(last))
            for t in np.linspace(lo, hi, 7):
                candidate = cad.Vertex(*self.region.point(self.nearest(float(t))))
                if max(edge.distance_to(candidate), face.distance_to(candidate)) > _TOL:
                    raise ValueError('The finite spline nearest path failed its native geometry certificate.')
            yield edge


def _rim_circle(edge):
    if edge.geom_type != cad.GeomType.CIRCLE:
        return None
    circ = BRepAdaptor_Curve(edge.wrapped).Circle()
    c = cad.Vector(*circ.Location().Coord())
    start = edge.position_at(0.) - c
    axis = start.cross(edge.tangent_at(0.)).normalized()
    return c, circ.Radius(), axis


def _merge_neighboring_rim_arcs(edges):
    """Suppress source Bezier-knot seams only along one directed native rim."""
    output = []
    for edge in edges:
        common = False
        right = _rim_circle(edge)
        left = _rim_circle(output[-1]) if output else None
        if left is not None and right is not None:
            c, radius, axis = left
            other, r, sign = right
            previous = output[-1]
            common = ((c - other).length <= _TOL and abs(radius - r) <= _TOL
                      and axis.dot(sign) >= 1. - 1.e-10
                      and (previous.position_at(1.) - edge.position_at(0.)).length <= _TOL)
        if not common:
            output.append(edge)
            continue
        sweep = (previous.length + edge.length) / radius
        if sweep > math.tau + 1.e-9:
            raise ValueError('The nearest circular opening traversal is ambiguous.')
        if abs(sweep - math.tau) <= 1.e-9:
            sweep = math.tau
        ray = (previous.position_at(0.) - c).normalized()
        merged = _curve_arc(c, ray, axis.cross(ray), radius, 0., sweep, _TOL)
        if ((merged.position_at(1.) - edge.position_at(1.)).length > _TOL
                or merged.distance_to(cad.Vertex(previous.position_at(.5))) > _TOL
                or merged.distance_to(cad.Vertex(edge.position_at(.5))) > _TOL):
            raise ValueError('The nearest circular opening seam could not be removed exactly.')
        output[-1] = merged
    return output


def nearest_spline_on_pierced_polygon(source, face, *, eccentric=False):
    if not isinstance(source, cad.Edge) or source.geom_type not in SPLINE_KINDS or not source.is_valid:
        raise ValueError('Choose a nondegenerate native spline for finite polygon Closest Point.')
    frame = (EccentricDisk if eccentric else PiercedPolygon).from_face(face)
    native = _convert_edge(source)
    if not 1 <= len(native) <= 16:
        raise ValueError('The finite spline nearest path supports at most sixteen source spans.')
    edges = (edge for span in native for edge in PiercedSpan(span, frame).pieces(face))
    return pierced_section(source, face, _merge_neighboring_rim_arcs(edges))


def pierced_section(source, face, edges):
    pieces = _merge_lines(list(edges))
    if not 1 <= len(pieces) <= 16:
        raise ValueError('The nearest spline path must have between one and sixteen native curve pieces.')
    for first, last in zip(pieces, pieces[1:]):
        if (first.position_at(1.) - last.position_at(0.)).length > END_TOLERANCE:
            raise ValueError('The nearest spline path does not form one connected chain.')
    closed = (pieces[-1].position_at(1.) - pieces[0].position_at(0.)).length <= END_TOLERANCE
    if closed != source.is_closed:
        raise ValueError('The nearest spline path changed its open or closed topology.')
    nodes, directed = _track_nodes(pieces)
    _check_interior_contacts(pieces, cad.Plane(face), directed, nodes)
    return SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(pieces, 1)),
                        ((closed, tuple(edge.geom_type.name for edge in pieces)),))
