"""Unique world-space nearest point on a finite analytic cylindrical side."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_round_point_angle import nearest_round_trim_angle


CYLINDRICAL_NAMED_POINT_CLOSEST = 'closest_cylindrical_named_point'
CYLINDRICAL_DATUM_POINT_CLOSEST = 'closest_cylindrical_datum_point'
CYLINDRICAL_POINT_MODES = (CYLINDRICAL_NAMED_POINT_CLOSEST, CYLINDRICAL_DATUM_POINT_CLOSEST)
CYLINDRICAL_POINT_ARCHIVE = 761
_MAX_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class CylindricalPointFoot:
    point: cad.Vector
    angular: str
    axial: str

    @property
    def role(self):
        return f'{self.angular}-{self.axial}'


def closest_cylindrical_point(source, face):
    """Project to a full band or rectangular sector, never to an extension or cap."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the cylindrical projection.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstVParameter(), support.LastVParameter()
    u0, u1 = support.FirstUParameter(), support.LastUParameter()
    radius = cylinder.Radius()
    frame = cylinder.Position()
    relative = source - cad.Vector(frame.Location().Coord())
    x, y, z = (relative.dot(cad.Vector(direction.Coord()))
               for direction in (frame.XDirection(), frame.YDirection(), frame.Direction()))
    if (not all(math.isfinite(value) for value in (x, y, z))
            or max(relative.length, radius, abs(low), abs(high)) > _MAX_MM):
        raise ValueError('The selected point is outside the certified cylindrical projection range.')
    if math.hypot(x, y) <= max(1.e-7, 1.e-9 * radius):
        raise ValueError('Closest Point is ambiguous on the cylinder axis.')

    u, angular = nearest_round_trim_angle(
        x, y, u0, u1, full, radius,
        'Closest Point is ambiguous between the two cylindrical sector boundaries.')
    if z <= low:
        v, axial = low, 'bottom'
    elif z >= high:
        v, axial = high, 'top'
    else:
        v, axial = z, 'middle'
    point = cad.Vector(support.Value(u, v).Coord())
    expected_distance = (point - source).length
    measured_distance = face.distance_to(cad.Vertex(*source))
    if (not math.isfinite(measured_distance)
            or abs(measured_distance - expected_distance) > _FACE_TOLERANCE
            or face.distance_to(cad.Vertex(*point)) > _FACE_TOLERANCE):
        raise ValueError('The closest point cannot be verified on the native cylindrical face.')
    return CylindricalPointFoot(point, angular, axial)
