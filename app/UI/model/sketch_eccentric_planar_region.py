"""Finite disk material with disjoint, strictly enclosed off-center openings."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

ECCENTRIC_SEGMENT_CLOSEST = 'closest_planar_eccentric_segment'
ECCENTRIC_CONIC_CLOSEST = 'closest_planar_eccentric_conic'
ECCENTRIC_SPLINE_CLOSEST = 'closest_planar_eccentric_spline'
ECCENTRIC_PLANAR_MODES = (ECCENTRIC_SEGMENT_CLOSEST, ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_SPLINE_CLOSEST)
ECCENTRIC_PLANAR_ARCHIVE = 560
_TOL = 1.e-7
_DOMAIN = 'Select one circular planar face with separated, completely enclosed round openings.'
_TIE = 'The nearest point at a circular opening center is not unique.'


def _native(wire):
    edges = tuple(wire.edges())
    if (len(edges) != 1 or not wire.is_closed or not edges[0].is_closed
            or edges[0].geom_type != cad.GeomType.CIRCLE):
        return None
    curve = BRepAdaptor_Curve(edges[0].wrapped)
    if abs(curve.LastParameter() - curve.FirstParameter() - math.tau) > 1.e-9:
        return None
    return curve.Circle()


def has_eccentric_planar_openings(face):
    outer = _native(face.outer_wire())
    holes = tuple(face.inner_wires())
    if outer is None or not holes:
        return False
    circles = tuple(_native(hole) for hole in holes)
    return all(circle is not None for circle in circles) and (
        len(circles) > 1 or outer.Location().Distance(circles[0].Location()) > _TOL)


@dataclass(frozen=True)
class RadialBoundary:
    center: np.ndarray
    radius: float


@dataclass(frozen=True)
class DiskChart:
    origin: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector

    @property
    def anchors(self):
        return np.empty((0, 2))

    @property
    def directions(self):
        return np.empty((0, 2))

    @property
    def squares(self):
        return np.empty(0)

    def coordinates(self, world):
        p = world - self.origin
        return np.asarray((p.dot(self.x_axis), p.dot(self.y_axis)))

    def point(self, coordinates):
        return self.origin + float(coordinates[0]) * self.x_axis + float(coordinates[1]) * self.y_axis


@dataclass(frozen=True)
class EccentricDisk:
    base: DiskChart
    holes: tuple[RadialBoundary, ...]

    @classmethod
    def from_face(cls, face):
        if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
                or not has_eccentric_planar_openings(face)):
            raise ValueError(_DOMAIN)
        outer = _native(face.outer_wire())
        wires = tuple(face.inner_wires())
        radius = outer.Radius()
        if not 1 <= len(wires) <= 4 or not math.isfinite(radius) or not _TOL < radius <= 1.e5:
            raise ValueError(_DOMAIN)
        normal = face.normal_at().normalized()
        origin = cad.Vector(*outer.Location().Coord())
        x = cad.Vector(*outer.Position().XDirection().Coord())
        chart = DiskChart(origin, x, normal.cross(x).normalized())
        openings = []
        for wire in wires:
            circle = _native(wire)
            p, r = cad.Vector(*circle.Location().Coord()), circle.Radius()
            axis = cad.Vector(*circle.Axis().Direction().Coord())
            center = chart.coordinates(p)
            if (not math.isfinite(r) or r <= _TOL or abs((p - origin).dot(normal)) > _TOL
                    or abs(axis.dot(normal)) < 1. - 1.e-10
                    or np.linalg.norm(center) + r >= radius - 4. * _TOL
                    or any(np.linalg.norm(center - h.center) <= r + h.radius + 4. * _TOL for h in openings)):
                raise ValueError(_DOMAIN)
            openings.append(RadialBoundary(center, r))
        if not math.isclose(math.pi * (radius ** 2 - math.fsum(h.radius ** 2 for h in openings)),
                            face.area, rel_tol=1.e-9, abs_tol=_TOL):
            raise ValueError(_DOMAIN)
        return cls(chart, (*openings, RadialBoundary(np.zeros(2), radius)))

    def inside_hole(self, p):
        # The outer rim is the last radial regime. Boundary points need
        # no clamping and agree exactly with their adjacent run.
        if np.linalg.norm(p) > self.holes[-1].radius + 1.e-10:
            return len(self.holes) - 1
        for i, hole in enumerate(self.holes[:-1]):
            if np.linalg.norm(p - hole.center) < hole.radius - 1.e-10:
                return i
        return None

    def nearest(self, p):
        index = self.inside_hole(p)
        if index is None:
            return p
        hole = self.holes[index]
        ray = p - hole.center
        distance = np.linalg.norm(ray)
        if distance <= _TOL:
            raise ValueError(_TIE)
        return hole.center + ray * (hole.radius / distance)


def _station_token(value):
    # Stable local coordinate key in millionths of the outer radius.
    # A moved cutout conservatively requires review; a radius edit at
    # the same center or a rigid placement of the whole face does not.
    return str(round(float(value) * 1_000_000))


def native_circular_roles(chart, holes, scale, edges, *, outer_index=None, relative_origin=None):
    """Report a circular trim only if its native center and radius match."""
    result = []
    relative_origin = np.zeros(2) if relative_origin is None else relative_origin
    for edge in edges:
        if edge.geom_type != cad.GeomType.CIRCLE:
            result.append('projected')
            continue
        circle = BRepAdaptor_Curve(edge.wrapped).Circle()
        center = chart.coordinates(cad.Vector(*circle.Location().Coord()))
        radius = circle.Radius()
        matches = [i for i, hole in enumerate(holes)
                   if np.linalg.norm(center - hole.center) <= _TOL and abs(radius - hole.radius) <= _TOL]
        if len(matches) > 1:
            raise ValueError('The nearest circular boundary cannot be identified uniquely.')
        if not matches:
            result.append('projected')
        elif matches[0] == outer_index:
            result.append('outer')
        else:
            hole = holes[matches[0]]
            tx, ty = (_station_token(value / scale) for value in (hole.center - relative_origin))
            result.append(f'opening:{tx}:{ty}')
    return result


def eccentric_boundary_roles(face, edges):
    frame = EccentricDisk.from_face(face)
    outer_index = len(frame.holes) - 1
    return native_circular_roles(frame.base, frame.holes, frame.holes[outer_index].radius, edges,
                                 outer_index=outer_index)


def validated_circular_roles(roles, types, *, allow_outer, allow_polygon=False):
    if not isinstance(roles, list) or len(roles) != len(types) or not 1 <= len(roles) <= 16:
        return False
    for role, geometry in zip(roles, types, strict=True):
        if role == 'projected':
            continue
        if role == 'polygon' and allow_polygon and geometry == 'LINE':
            continue
        if not isinstance(role, str) or len(role) > 48 or geometry != 'CIRCLE':
            return False
        if role == 'outer':
            if not allow_outer:
                return False
            continue
        pieces = role.split(':')
        if len(pieces) != 3 or pieces[0] != 'opening':
            return False
        for field in pieces[1:]:
            digits = field.removeprefix('-')
            if not digits or len(digits) > 7 or not digits.isascii() or not digits.isdecimal():
                return False
            if str(int(field)) != field or abs(int(field)) > 1_000_000:
                return False
    return True
