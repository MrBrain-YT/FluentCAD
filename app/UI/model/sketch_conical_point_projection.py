"""Unique world-space nearest point on a finite analytic frustum side."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.conical_surface_offset import conical_sector
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_round_point_angle import nearest_round_trim_angle


CONICAL_NAMED_POINT_CLOSEST = 'closest_conical_named_point'
CONICAL_DATUM_POINT_CLOSEST = 'closest_conical_datum_point'
CONICAL_POINT_MODES = (CONICAL_NAMED_POINT_CLOSEST, CONICAL_DATUM_POINT_CLOSEST)
CONICAL_POINT_ARCHIVE = 762
_MAX_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class ConicalPointFoot:
    point: cad.Vector
    angular: str
    generator: str

    @property
    def role(self):
        return f'{self.angular}-{self.generator}'


def closest_conical_point(source, face):
    """Project to a certified frustum or sector away from an apex or holes."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the conical projection.')
    cone, (u0, u1, low, high), radii, _, full, _ = conical_sector(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    frame = cone.Position()
    relative = source - cad.Vector(frame.Location().Coord())
    x, y, z = (relative.dot(cad.Vector(direction.Coord()))
               for direction in (frame.XDirection(), frame.YDirection(), frame.Direction()))
    if (not all(math.isfinite(value) for value in (x, y, z))
            or max(relative.length, *radii, abs(low), abs(high), cone.RefRadius()) > _MAX_MM):
        raise ValueError('The selected point is outside the certified conical projection range.')
    if math.hypot(x, y) <= max(1.e-7, 1.e-9 * max(radii)):
        raise ValueError('Closest Point is ambiguous on the cone axis.')

    # Every certified generator station has positive radius. At any such
    # station the angular minimizer therefore maximizes the same radial
    # dot product. Once fixed, the generator is a finite 3D line.
    u, angular = nearest_round_trim_angle(
        x, y, u0, u1, full, max(radii),
        'Closest Point is ambiguous between the two conical sector boundaries.')
    radial_station = x * math.cos(u) + y * math.sin(u)
    slope = cone.SemiAngle()
    v = (radial_station - cone.RefRadius()) * math.sin(slope) + z * math.cos(slope)
    if v <= low:
        v, generator = low, 'first-rim'
    elif v >= high:
        v, generator = high, 'last-rim'
    else:
        generator = 'interior'
    point = cad.Vector(support.Value(u, v).Coord())
    expected_distance = (point - source).length
    measured_distance = face.distance_to(cad.Vertex(*source))
    if (not math.isfinite(measured_distance)
            or abs(measured_distance - expected_distance) > _FACE_TOLERANCE
            or face.distance_to(cad.Vertex(*point)) > _FACE_TOLERANCE):
        raise ValueError('The closest point cannot be verified on the native conical face.')
    return ConicalPointFoot(point, angular, generator)
