"""Unique world-space closest point on a finite polygonal planar face."""
from dataclasses import dataclass
from collections.abc import Mapping
import math

import build123d as cad

from UI.model.sketch_polygon_closest import PolygonRegion
from UI.model.sketch_projection_direction import resolve_projection_direction, validate_projection_direction


PLANAR_POINT_CLOSEST = 'closest_planar_named_point'
PLANAR_POINT_CLOSEST_ARCHIVE = 696
POINT_KIND = 'sketch_point'
PLANAR_DATUM_POINT_CLOSEST = 'closest_planar_datum_point'
PLANAR_DATUM_POINT_CLOSEST_ARCHIVE = 697
DATUM_POINT_KIND = 'datum_point'
PLANAR_POINT_VECTOR = 'vector_planar_typed_point'
PLANAR_POINT_VECTOR_ARCHIVE = 699
PLANAR_POINT_AXIS_VECTOR = 'vector_planar_point_construction'
PLANAR_POINT_AXIS_VECTOR_ARCHIVE = 700
PLANAR_POINT_GEOMETRY_VECTOR = 'vector_planar_point_geometry'
PLANAR_POINT_GEOMETRY_VECTOR_ARCHIVE = 812
PLANAR_VERTEX_GEOMETRY_VECTOR = 'vector_planar_vertex_geometry'
PLANAR_VERTEX_GEOMETRY_VECTOR_ARCHIVE = 815
PLANAR_GEOMETRY_VECTOR_MODES = (PLANAR_POINT_GEOMETRY_VECTOR, PLANAR_VERTEX_GEOMETRY_VECTOR)
PLANAR_POINT_VECTOR_MODES = (PLANAR_POINT_VECTOR, PLANAR_POINT_AXIS_VECTOR, *PLANAR_GEOMETRY_VECTOR_MODES)
PLANAR_POINT_MODES = (PLANAR_POINT_CLOSEST, PLANAR_DATUM_POINT_CLOSEST)
_MAX_COORDINATE = 1.e6


class PlanarPointRayMiss(ValueError):
    """A valid forward ray failed to find a point within this support."""


def validate_planar_point_direction(reference):
    validate_projection_direction(reference)
    if 'axis' not in reference:
        raise ValueError('Choose a construction axis or a construction plane axis for the point direction.')


@dataclass(frozen=True)
class PlanarPointConstructionDirection:
    """Live authoring input; only the typed reference and last unit are saved."""
    reference: dict
    results: Mapping

    def resolve(self):
        validate_planar_point_direction(self.reference)
        return resolve_projection_direction(self.reference, self.results)


def valid_point_name(name):
    return isinstance(name, str) and 1 <= len(name) <= 128 and bool(name.strip()) and not name.startswith('@')


def _entity_uses_name(entity, name):
    # Be conservative about nested slot paths and other authored entities.
    # A stored control/center is not an independently authored point.
    if isinstance(entity, dict):
        return any(_entity_uses_name(value, name) for value in entity.values())
    if isinstance(entity, (list, tuple)):
        return any(_entity_uses_name(value, name) for value in entity)
    return isinstance(entity, str) and entity == name


def named_planar_source_point(sketch, name):
    from UI.model.parametric_sketch import ParametricSketch

    if not valid_point_name(name) or not isinstance(sketch, ParametricSketch):
        return None
    status = sketch.constraint_status
    if status is None or any(_entity_uses_name(entity, name) for entity in sketch.entities):
        return None
    local = status.points.get(name)
    if local is None or len(local) != 2 or not all(math.isfinite(v) and abs(v) <= _MAX_COORDINATE for v in local):
        return None
    return sketch.plane.from_local_coords((*local, 0.))


def native_datum_source_point(result):
    if (isinstance(result, cad.Vector)
            and all(math.isfinite(value) and abs(value) <= _MAX_COORDINATE for value in result)):
        return result
    return None


def closest_planar_point(source, face):
    if not isinstance(source, cad.Vector) or not all(math.isfinite(v) and abs(v) <= _MAX_COORDINATE for v in source):
        raise ValueError('Choose a finite standalone named sketch point.')
    region = PolygonRegion.from_face(face)
    uv = region.coordinates(source)
    if not all(math.isfinite(v) and abs(v) <= _MAX_COORDINATE for v in uv):
        raise ValueError('The selected point is outside the certified planar projection range.')
    # The height term in squared distance is constant over the entire face.
    # Compare nearest candidates in its own chart, not in the source plane.
    return region.point(region.nearest(uv, ambiguity_message='The planar face has more than one nearest point.'))


def _validate_point_ray(source, unit):
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite point for projection along a vector.')
    if (not isinstance(unit, cad.Vector) or not math.isclose(unit.length, 1., rel_tol=0., abs_tol=1.e-10)):
        raise ValueError('Enter a nonzero world XYZ direction vector.')


def _forward_planar_ray_point(source, unit, origin, normal):
    cosine = unit.dot(normal)
    if abs(cosine) <= 1.e-8:
        raise PlanarPointRayMiss('The projection vector is parallel or nearly parallel to the planar face.')
    station = (origin - source).dot(normal) / cosine
    # Round-off in an OCCT rigid placement can give a point authored on
    # the face a tiny negative station. Keep the actual ray origin only
    # when the deviation is at floating-point scale, never a trim snap.
    scale = max(1., *(abs(value) for value in (*source, *origin)))
    origin_error = min(1.e-9, 32. * math.ulp(scale) / abs(cosine))
    if -origin_error <= station < 0.:
        station = 0.
    if not math.isfinite(station) or not 0. <= station <= _MAX_COORDINATE:
        raise PlanarPointRayMiss('The forward projection ray does not reach the planar face within the supported range.')
    point = source + station * unit
    if native_datum_source_point(point) is None:
        raise PlanarPointRayMiss('The projected point is outside the supported coordinate range.')
    return point


def directed_planar_point(source, unit, face):
    """Intersect the forward ray once; never snap a missed hit to a trim."""
    _validate_point_ray(source, unit)
    region = PolygonRegion.from_face(face)
    point = _forward_planar_ray_point(source, unit, region.origin, region.x_axis.cross(region.y_axis))
    uv = region.coordinates(point)
    if not region.in_material(uv):
        # The ray is allowed to land exactly on a boundary, including the
        # inner rim. Nearest feet only certify membership; never return a foot.
        feet = region.feet(uv)
        if not any((float(delta[0])**2 + float(delta[1])**2) <= (2.e-8)**2 for delta in feet - uv):
            raise PlanarPointRayMiss('The projection ray misses the material of the selected planar face.')
    if face.distance_to(cad.Vertex(*point)) > 1.e-7:
        raise ValueError('The ray hit cannot be verified on the native face.')
    return point
