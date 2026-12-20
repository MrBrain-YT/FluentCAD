"""Draft a complete cylindrical/conical support without moving its neutral ring."""
from dataclasses import dataclass
from math import atan, degrees, hypot, isclose, pi, radians, tan, tau

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.solid_operations import _solid_result

ROUND_DRAFT_FLAG = 'round_supports'
ROUND_DRAFT_FACES = (cad.GeomType.CYLINDER, cad.GeomType.CONE)
MIN_RADIUS = 1.e-5
TOL = 1.e-6
SUPPORT_REQUIRED = 'Round Draft needs a complete cylindrical or conical wall between two planar ends.'


@dataclass(frozen=True)
class RoundWall:
    axis_center: cad.Vector
    low: float
    high: float
    first: float
    last: float
    material: int

    @property
    def slope(self):
        return (self.last - self.first) / (self.high - self.low)

    def radius(self, z):
        return self.first + self.slope * (z - self.low)


@dataclass(frozen=True)
class DraftBand:
    low: float
    high: float
    original: tuple[float, float]
    desired: tuple[float, float]


def _round_wall(face, datum, signed_axis, *, body=None):
    if face.geom_type not in ROUND_DRAFT_FACES or face.inner_wires():
        raise ValueError(SUPPORT_REQUIRED)
    adapter = BRepAdaptor_Surface(face.wrapped, True)
    if abs(adapter.LastUParameter() - adapter.FirstUParameter() - tau) > 1.e-7:
        raise ValueError(SUPPORT_REQUIRED)
    support = adapter.Cylinder() if face.geom_type == cad.GeomType.CYLINDER else adapter.Cone()
    axis = cad.Vector(support.Axis().Direction().Coord())
    if axis.cross(signed_axis).length > 1.e-8:
        raise ValueError('The pull direction must be parallel to the round wall axis.')
    edges = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed]
    if len(edges) != 2 or len(face.edges()) != 3:
        raise ValueError(SUPPORT_REQUIRED)
    stations = sorted((((edge.arc_center - datum.origin).dot(signed_axis), edge.length / tau, edge)
                       for edge in edges), key=lambda row: row[0])
    (low, r0, first), (high, r1, last) = stations
    if (high - low <= TOL or min(r0, r1) <= MIN_RADIUS
            or not isclose(face.area, pi * (r0 + r1) * hypot(high - low, r1 - r0), rel_tol=1.e-8)):
        raise ValueError(SUPPORT_REQUIRED)
    center = first.arc_center - signed_axis * low
    if (last.arc_center - signed_axis * high - center).length > TOL:
        raise ValueError(SUPPORT_REQUIRED)
    if body is not None:
        for rim in edges:
            if sum(other.geom_type == cad.GeomType.PLANE and
                   other.normal_at().cross(signed_axis).length < 1.e-8 and
                   any(edge.is_same(rim) for edge in other.edges()) for other in body.faces()) != 1:
                raise ValueError(SUPPORT_REQUIRED)
    point = face.position_at(.37, .49)
    radial = point - center
    radial -= signed_axis * radial.dot(signed_axis)
    material = 1 if face.normal_at(point).dot(radial) > 0 else -1
    return RoundWall(center, low, high, r0, r1, material)


def _bands(wall, angle, other, sides, angle_mode, mode):
    if wall.low > TOL or wall.high < -TOL:
        raise ValueError('The neutral plane must intersect the complete round wall.')
    internal = wall.low < -TOL and wall.high > TOL
    if not internal and (sides != 'one' or mode == 'parting'):
        raise ValueError('Two-sided Round Draft needs a neutral plane inside the wall.')
    anchor = 0. if internal else wall.low if abs(wall.low) <= TOL else wall.high
    intervals = ((wall.low, anchor, -1), (anchor, wall.high, 1)) if internal else ((wall.low, wall.high, 1),)
    radius = wall.radius(anchor)
    result = []
    for low, high, direction in intervals:
        original = (wall.radius(low), wall.radius(high))
        if direction == -1 and sides == 'one':
            radii = original
        else:
            current = degrees(atan(-wall.material * wall.slope * direction))
            value = other if direction == -1 and sides == 'two' else angle
            final = current + value if angle_mode == 'relative' else value
            if abs(final) >= 89.:
                raise ValueError('The resulting draft angle must be between -89° and 89°.')
            slope = -wall.material * direction * tan(radians(final))
            radii = tuple(radius + slope * (z - anchor) for z in (low, high))
            if min(radii) <= MIN_RADIUS or max(radii) >= 1.e6:
                raise ValueError('Round Draft would collapse or excessively expand the wall.')
        result.append(DraftBand(low, high, original, radii))
    return result


def _volume(radii, length):
    a, b = radii
    return pi * length * (a*a + a*b + b*b) / 3.


def _primitive(plane, radii, length):
    if abs(radii[1] - radii[0]) <= 1.e-9:
        return cad.Solid.make_cylinder(radii[0], length, plane=plane)
    return cad.Solid.make_cone(*radii, length, plane=plane)


def _apply_band(body, wall, band, direction, x_dir):
    old_radii, new_radii = band.original, band.desired
    if all(abs(old - new) <= 1.e-8 for old, new in zip(old_radii, new_radii, strict=True)):
        return body, False
    length = band.high - band.low
    frame = cad.Plane(wall.axis_center + direction * band.low, x_dir=x_dir, z_dir=direction)
    old, new = [_primitive(frame, radii, length) for radii in (old_radii, new_radii)]
    volume = _volume(new_radii, length) - _volume(old_radii, length)
    outer, inner = (new, old) if volume > 0 else (old, new)
    delta = _solid_result(outer.cut(inner))
    if delta is None or not isclose(delta.volume, abs(volume), rel_tol=1.e-7, abs_tol=1.e-7):
        raise ValueError('The round draft could not preserve the exact neutral section.')
    signed = wall.material * volume
    result = _solid_result(body.fuse(delta) if signed > 0 else body.cut(delta))
    if (result is None or not result.is_valid or len(result.solids()) != 1 or
            not isclose(result.volume - body.volume, signed, rel_tol=1.e-7, abs_tol=1.e-7)):
        raise ValueError('Round Draft would affect features beyond the selected wall.')
    return result.solids()[0], True


def _verify(body, datum, direction, wall, bands):
    candidates = []
    for face in body.faces():
        try:
            candidate = _round_wall(face, datum, direction)
        except ValueError:
            continue
        if (candidate.axis_center - wall.axis_center).length <= TOL and candidate.material == wall.material:
            candidates.append(candidate)
    for band in bands:
        matches = [piece for piece in candidates if piece.low <= band.low + TOL and piece.high >= band.high - TOL
                   and all(abs(piece.radius(z) - r) <= TOL for z, r in zip(
                       (band.low, band.high), band.desired, strict=True))]
        if len(matches) != 1:
            raise ValueError('The rebuilt round wall does not match the reviewed draft.')


def draft_round_body(body, faces, datum, angle, other, sides, angle_mode, flip, mode):
    if len(faces) > 8:
        raise ValueError('Select at most eight round draft walls on one body.')
    direction = -datum.z_dir if flip else datum.z_dir
    plans = []
    for face in faces:
        wall = _round_wall(face, datum, direction, body=body)
        plans.append((wall, _bands(wall, angle, other, sides, angle_mode, mode)))
    result, changed = body, False
    for wall, bands in plans:
        for band in bands:
            result, touched = _apply_band(result, wall, band, direction, datum.x_dir)
            changed |= touched
    if changed:
        for wall, bands in plans:
            _verify(result, datum, direction, wall, bands)
    return result, changed
