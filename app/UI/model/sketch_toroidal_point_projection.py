"""Unique nearest point on a regular ring torus or its certified rectangular trim."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt2d

from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.toroidal_surface_tools import toroidal_trim

TOROIDAL_NAMED_POINT_CLOSEST = 'closest_toroidal_named_point'
TOROIDAL_DATUM_POINT_CLOSEST = 'closest_toroidal_datum_point'
TOROIDAL_POINT_MODES = (TOROIDAL_NAMED_POINT_CLOSEST, TOROIDAL_DATUM_POINT_CLOSEST)
TOROIDAL_POINT_ARCHIVE = 774
TOROIDAL_POINT_REGION = 'toroidal_point_region'
TOROIDAL_POINT_REGIONS = ('full-ring', 'incomplete-sweep', 'incomplete-tube', 'bounded-both')
_REGION_BY_PERIODICITY = dict(zip(((True, True), (False, True), (True, False), (False, False)),
                                 TOROIDAL_POINT_REGIONS, strict=True))

_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_ANGLE_TOLERANCE = 2.e-13


@dataclass(frozen=True)
class ToroidalPointFoot:
    point: cad.Vector
    role: str


def toroidal_point_domain(face, *, expected=None):
    trim = toroidal_trim(face)
    if max(trim.major + trim.minor, *map(abs, trim.center)) > _LIMIT_MM:
        raise ValueError('The selected torus is outside the certified point projection range.')
    if expected is not None and _region(trim) != expected:
        raise ValueError('The linked toroidal point no longer has the original trim family.')
    return trim


def _region(trim):
    return _REGION_BY_PERIODICITY[trim.full_u, trim.full_v]


def toroidal_point_region(face):
    return _region(toroidal_point_domain(face))


def _nearest_angle(x, y, limits, periodic, roles, linear_tol, continuum, tie):
    norm = math.hypot(x, y)
    if norm <= linear_tol:
        raise ValueError(continuum)
    low, high = limits
    raw = math.atan2(y, x)
    station = (raw - low) % math.tau
    if periodic:
        return low + station, None
    eps = _ANGLE_TOLERANCE
    if min(station, math.tau-station) <= eps:
        return low, roles[0]
    if abs(station-(high-low)) <= eps:
        return high, roles[1]
    if station < high-low:
        return low + station, None
    left, right = (x*math.cos(u)+y*math.sin(u) for u in (low, high))
    if abs(left-right) <= eps*norm:
        raise ValueError(tie)
    return (low, roles[0]) if left > right else (high, roles[1])


def _interior_native_witness(face, trim, source, point, u, v):
    # On a partly periodic face the topological distance operation can
    # return a rim instead of the interior stationary point. Independently
    # require the BREP classifier and its bounded surface extrema to agree
    # with the analytic point. This fallback never accepts a trim edge.
    classifier = BRepClass_FaceClassifier(face.wrapped, gp_Pnt2d(u, v), 1.e-9)
    if classifier.State() != TopAbs_IN:
        return False
    native = BRep_Tool.Surface_s(face.wrapped)
    projection = GeomAPI_ProjectPointOnSurf(source.to_pnt(), native, *trim.bounds, 1.e-10)
    if not projection.IsDone() or not projection.NbPoints():
        return False
    return ((cad.Vector(projection.NearestPoint().Coord()) - point).length <= _FACE_TOLERANCE
            and abs(projection.LowerDistance() - (source-point).length) <= _FACE_TOLERANCE)


def closest_toroidal_point(source, face, *, expected=None):
    """Minimize native Euclidean distance, not distances in angular parameters."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the toroidal projection.')
    trim = toroidal_point_domain(face, expected=expected)
    delta = source - trim.center
    if max(delta.length, *map(abs, source)) > _LIMIT_MM:
        raise ValueError('The selected point is outside the certified toroidal projection range.')
    eps = max(1.e-10, 64.*max(math.ulp(value) for value in (*source, *trim.center, trim.major)))
    frame = trim.model.Position()
    x, y = (delta.dot(cad.Vector(direction.Coord())) for direction in (frame.XDirection(), frame.YDirection()))
    z = delta.dot(trim.axis)
    u0, u1, v0, v1 = trim.bounds
    # In squared distance the azimuth dot has coefficient
    # -2*(major+minor*cos(v)), strictly negative on a real ring torus.
    # Therefore the same azimuth minimizes distance at every latitude.
    u, azimuth = _nearest_angle(x, y, (u0, u1), trim.full_u, ('first-azimuth', 'last-azimuth'), eps,
                               'Closest Point is ambiguous on the torus rotation axis.',
                               'Closest Point is ambiguous between the two toroidal azimuth boundaries.')
    # The source projection in that *selected* meridian plane is not its
    # cylindrical radius when the azimuth has been clamped.
    depth = x*math.cos(u)+y*math.sin(u)-trim.major
    v, meridian = _nearest_angle(depth, z, (v0, v1), trim.full_v, ('first-tube-rim', 'last-tube-rim'), eps,
                                'Closest Point is ambiguous at the toroidal meridian center.',
                                'Closest Point is ambiguous between the two toroidal minor boundaries.')
    point = trim.point(u, v)
    witness = face.distance_to(cad.Vertex(*point))
    measured = face.distance_to(cad.Vertex(*source))
    certified = (math.isfinite(witness) and math.isfinite(measured) and witness <= _FACE_TOLERANCE
                 and abs((source-point).length-measured) <= _FACE_TOLERANCE)
    if not certified and (azimuth or meridian or not _interior_native_witness(face, trim, source, point, u, v)):
        raise ValueError('Could not verify the closest point on the native ring torus.')
    return ToroidalPointFoot(point, '/'.join(side for side in (azimuth, meridian) if side) or 'torus-interior')
