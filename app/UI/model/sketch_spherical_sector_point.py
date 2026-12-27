"""Unique world-space nearest point on a certified pole-to-pole sphere sector."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.exact_sphere_sector_arcs import certified_spherical_meridians
from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_spherical_point_projection import SphericalPointFoot

SPHERICAL_SECTOR_NAMED_POINT_CLOSEST = 'closest_spherical_sector_named_point'
SPHERICAL_SECTOR_DATUM_POINT_CLOSEST = 'closest_spherical_sector_datum_point'
SPHERICAL_SECTOR_POINT_MODES = (SPHERICAL_SECTOR_NAMED_POINT_CLOSEST, SPHERICAL_SECTOR_DATUM_POINT_CLOSEST)
SPHERICAL_SECTOR_POINT_ARCHIVE = 771

_MAX_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_TRIM_ERROR = 'Choose a spherical sector bounded by two native meridians and no other trims.'
_TIE = 'Closest Point is ambiguous on the selected spherical sector.'


def verified_spherical_sector(face):
    """Return the authored pole-to-pole longitude chart and both meridian edges."""
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.SPHERE
            or not face.is_valid or len(face.edges()) > 4):
        raise ValueError(_TRIM_ERROR)
    chart, model, (low, high), meridians = certified_spherical_meridians(face, _FACE_TOLERANCE)
    radius = model.base_radius
    if max(radius, *map(abs, model.center)) > _MAX_MM:
        raise ValueError('The selected sector is outside the certified spherical projection range.')
    poles = tuple(model.point(sign*radius) for sign in (-1., 1.))
    for edge in meridians.values():
        native = BRepAdaptor_Curve(edge.wrapped).Circle()
        if (abs(native.Radius() - radius) > _FACE_TOLERANCE
                or (cad.Vector(native.Location().Coord()) - model.center).length > _FACE_TOLERANCE
                or any(all((vertex.center() - pole).length > _FACE_TOLERANCE for vertex in edge.vertices())
                       for pole in poles)):
            raise ValueError(_TRIM_ERROR)
    for edge in face.edges():
        if BRep_Tool.Degenerated_s(edge.wrapped):
            if (not edge.vertices() or any(
                    all((vertex.center() - pole).length > _FACE_TOLERANCE for pole in poles)
                    for vertex in edge.vertices())):
                raise ValueError(_TRIM_ERROR)
    area = 2.*radius*radius*(high-low)
    if not math.isclose(face.area, area, rel_tol=2.e-9, abs_tol=_FACE_TOLERANCE):
        raise ValueError(_TRIM_ERROR)
    return chart, model, (low, high), {'u_min': meridians['l'], 'u_max': meridians['h']}


def spherical_sector_point_domain(face):
    chart, model, window, _ = verified_spherical_sector(face)
    return chart, model, window


def _best_on_meridian(coordinates, u, role, eps):
    x, y, z = coordinates
    along = x*math.cos(u) + y*math.sin(u)
    if along > 0.:
        return ((math.hypot(along, z), math.atan2(z, along), role),)
    # With nonpositive horizontal coefficient the restricted maximum is
    # a pole. If z is zero both poles tie, also witnessing a flat
    # objective over the entire meridian when along is zero.
    poles = ((-z, -math.pi/2., 'south-pole'), (z, math.pi/2., 'north-pole'))
    if abs(z) <= eps:
        return poles
    return (poles[1 if z > 0. else 0],)


def closest_spherical_sector_point(source, face):
    """Minimize actual Euclidean distance over the finite native sector."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the spherical sector projection.')
    chart, model, (low, high) = spherical_sector_point_domain(face)
    relative = source - model.center
    radius = model.base_radius
    if max(relative.length, *map(abs, source)) > _MAX_MM:
        raise ValueError('The selected point is outside the certified spherical projection range.')
    if relative.length <= max(1.e-10, 64.*max(math.ulp(value) for value in (*source, *model.center))):
        raise ValueError('Closest Point is ambiguous at the sphere center.')

    position = chart.Sphere().Position()
    frame = tuple(cad.Vector(direction.Coord()) for direction in (
        position.XDirection(), position.YDirection(), position.Direction()))
    unit = relative.normalized()
    coordinates = tuple(unit.dot(axis) for axis in frame)
    x, y, z = coordinates
    radial = math.hypot(x, y)
    eps = 2.e-13
    azimuth = (math.atan2(y, x)-low) % math.tau
    if radial <= eps:
        sign = 1. if z > 0. else -1.
        point = model.point(sign*radius)
        role = 'north-pole' if sign > 0. else 'south-pole'
    elif 0. < azimuth < high-low:
        # The unrestricted radial point is the unique nearest in the full
        # sphere, hence also in this interior of the certified trim.
        point, role = model.center + unit*radius, 'sector-interior'
    else:
        candidates = []
        # At non-polar latitude cos(v) is positive. If the preferred
        # azimuth is excluded, horizontal dot is maximal on an end
        # meridian; no sampling of the trimmed surface is needed.
        for u, boundary in ((low, 'first-meridian'), (high, 'last-meridian')):
            for score, latitude, candidate_role in _best_on_meridian(coordinates, u, boundary, eps):
                if candidate_role.endswith('-pole'):
                    candidate = model.point(radius if latitude > 0. else -radius)
                else:
                    candidate = cad.Vector(chart.Value(u, latitude).Coord())
                candidates.append((score, candidate, candidate_role))
        score, point, role = max(candidates, key=lambda item: item[0])
        # A nearly flat best meridian cannot certify a stable unique
        # latitude even when round-off happens to leave a tiny nonzero dot.
        if score <= 8.*eps or any(score-other_score <= eps and (point-other).length > 2.e-9
                                for other_score, other, _ in candidates):
            raise ValueError(_TIE)

    measured = face.distance_to(cad.Vertex(*source))
    witness = face.distance_to(cad.Vertex(*point))
    if (not all(math.isfinite(value) for value in (measured, witness))
            or abs(measured - (source-point).length) > _FACE_TOLERANCE
            or witness > _FACE_TOLERANCE):
        raise ValueError('Could not verify the closest point on the native spherical sector.')
    return SphericalPointFoot(point, role)
