"""Coaxial ring-torus sections from certified meridian intersections."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.exact_coaxial_round_section import (
    _common_axis, clip_certified_circles, valid_ordered_circle_roles,
)
from UI.model.round_surface_support import axial_bounds, ROUND_SUPPORT_TYPES, support_of

TOROIDAL_ROUND_SECTION = 'intersection_exact_toroidal_round'
TOROIDAL_ROUND_ARCHIVE = 589
TOROIDAL_SECTION_KINDS = (cad.GeomType.TORUS, *ROUND_SUPPORT_TYPES)
_MIN = 2.e-6
_MAX = 100_000.
_LINE_ROOTS = ('lower', 'upper')
_MERIDIAN_ROOTS = ('meridian-negative', 'meridian-positive')
_MERIDIAN_CIRCLES = (cad.GeomType.TORUS, cad.GeomType.SPHERE)


def valid_toroidal_section_roles(roles):
    return valid_ordered_circle_roles(roles, _LINE_ROOTS) or valid_ordered_circle_roles(roles, _MERIDIAN_ROOTS)


@dataclass(frozen=True)
class _RingWall:
    center: cad.Vector
    axis: cad.Vector
    x_axis: cad.Vector
    major: float
    minor: float
    kind: cad.GeomType = cad.GeomType.TORUS

    @property
    def tolerance(self):
        return max(_MIN, 2.e-9*(self.major+self.minor))

    def station(self, point):
        return (point-self.center).dot(self.axis)

    def point(self, station):
        return self.center+self.axis*station

    def plane(self, station):
        return cad.Plane(self.point(station), x_dir=self.x_axis, z_dir=self.axis)


def _read_wall(face):
    if face.geom_type != cad.GeomType.TORUS:
        return support_of(face)
    native = BRepAdaptor_Surface(face.wrapped, True).Torus()
    major, minor = native.MajorRadius(), native.MinorRadius()
    if (not all(math.isfinite(value) for value in (major, minor))
            or minor <= _MIN or major-minor <= _MIN or major+minor > _MAX):
        raise ValueError('Exact toroidal sections require a regular ring torus, not a horn or spindle.')
    frame = native.Position()
    return _RingWall(cad.Vector(frame.Location().Coord()), cad.Vector(frame.Direction().Coord()),
                     cad.Vector(frame.XDirection().Coord()), major, minor)


def _meridian_circle(model, frame):
    station = frame.station(model.center)
    if model.kind == cad.GeomType.TORUS:
        return model.major, station, model.minor
    return 0., station, model.base_radius


def _circle_crossings(a, b, frame, tol):
    r0, z0, rad0 = _meridian_circle(a, frame)
    r1, z1, rad1 = _meridian_circle(b, frame)
    delta_r, delta_z = r1-r0, z1-z0
    distance = math.hypot(delta_r, delta_z)
    if distance <= abs(rad0-rad1)+tol or distance >= rad0+rad1-tol:
        raise ValueError('The circular meridians do not cross transversely.')
    chord = (distance**2+(rad0-rad1)*(rad0+rad1))/(2.*distance)
    half = math.sqrt(max(0., (rad0-chord)*(rad0+chord)))
    if half <= tol:
        raise ValueError('The toroidal meridian roots are tangent or indistinguishable.')
    dr, dz = delta_r/distance, delta_z/distance
    return [(role, z0+chord*dz+sign*half*dr, r0+chord*dr-sign*half*dz)
            for role, sign in zip(_MERIDIAN_ROOTS, (-1, 1), strict=True)]


def _linear_crossings(line, torus, frame, tol):
    station = frame.station(torus.center)
    slope = line.slope * line.axis.dot(frame.axis)
    radial = line.radius(line.station(torus.center))
    separation = radial-torus.major
    scale = 1.+slope*slope
    # Intersect the actual meridian line with the minor circle.
    # Work around the torus center to avoid cancellation at distant placements.
    discriminant = scale * torus.minor**2 - separation**2
    if discriminant <= tol**2:
        raise ValueError('The linear meridian is disjoint from or tangent to the ring torus.')
    root = math.sqrt(discriminant)
    return [(role, station+height, radial+slope*height)
            for role, sign in zip(_LINE_ROOTS, (-1, 1), strict=True)
            for height in ((-slope*separation+sign*root)/scale,)]


def _meridian_residual(model, point, radial):
    station = model.station(point)
    if model.kind == cad.GeomType.TORUS:
        return abs(math.hypot(radial-model.major, station)-model.minor)
    if model.kind == cad.GeomType.SPHERE:
        return abs(math.hypot(radial, station)-model.base_radius)
    return abs(radial-model.radius(station))


def exact_toroidal_round_sections(first, second):
    """Keep exact circles or arcs after clipping both real face trims."""
    faces = first, second
    if (any(not isinstance(face, cad.Face) or not face.is_valid or face.geom_type not in TOROIDAL_SECTION_KINDS
            or len(face.edges()) > 96 for face in faces)
            or not any(face.geom_type == cad.GeomType.TORUS for face in faces)):
        raise ValueError('Choose a finite ring torus and another supported round face.')
    a, b = (_read_wall(face) for face in faces)
    tol = max(a.tolerance, b.tolerance, _MIN)
    a, b = _common_axis(a, b, tol)
    spans = [axial_bounds(a, face) for face in faces]
    low, high = max(bounds[0] for bounds in spans), min(bounds[1] for bounds in spans)
    if max(abs(low), abs(high)) > _MAX or high-low <= _MIN:
        raise ValueError('The toroidal faces have no bounded common axial span.')
    if all(model.kind in _MERIDIAN_CIRCLES for model in (a, b)):
        roots = _circle_crossings(a, b, a, tol)
    else:
        line, torus = (b, a) if a.kind == cad.GeomType.TORUS else (a, b)
        roots = _linear_crossings(line, torus, a, tol)
    kept = []
    for role, axial, radial in roots:
        if not low-tol <= axial <= high+tol:
            continue
        if (not all(math.isfinite(value) and abs(value) <= _MAX for value in (axial, radial))
                or radial <= 4.*tol or any(
                    _meridian_residual(model, a.point(axial), radial) > tol for model in (a, b))):
            raise ValueError('The crossing circle does not match both original toroidal meridians.')
        kept.append((role, axial, radial))
    if not kept:
        raise ValueError('The toroidal meridians do not cross inside the finite common span.')
    if len(kept) == 2 and math.hypot(kept[0][1]-kept[1][1], kept[0][2]-kept[1][2]) <= 8.*tol:
        raise ValueError('The toroidal meridian roots are tangent or indistinguishable.')
    return clip_certified_circles(first, second, a, kept, tol)
