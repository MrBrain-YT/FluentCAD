"""Finite nearest and forward point images on one native planar ellipse."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.sketch_elliptic_disk_closest import EllipticDisk, MAX_ELLIPTIC_OPENINGS
from UI.model.sketch_planar_point_projection import (
    PlanarPointRayMiss, _forward_planar_ray_point, _validate_point_ray, native_datum_source_point,
)

PLANAR_ELLIPTIC_POINT_REGION = 'planar_elliptic_region'
PLANAR_ELLIPTIC_POINT_ARCHIVE = 770

_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class PlanarEllipticPointFoot:
    point: cad.Vector
    role: str


def _frame(face, expected=None):
    if not isinstance(face, cad.Face):
        raise ValueError('Choose a finite native elliptical face for point projection.')
    disk = EllipticDisk.from_face(face, pierced=bool(face.inner_wires()), allow_elliptic=True)
    for boundary in (disk, *disk.openings):
        if max(boundary.major, *map(abs, boundary.axes.center)) > _LIMIT_MM:
            raise ValueError('The selected ellipse is outside the certified point projection range.')
    if expected is not None and _signature(disk) != expected:
        raise ValueError('The linked elliptic point projection no longer has the original opening types and counts.')
    return disk


def _signature(disk):
    circular = sum(hole.major == hole.minor for hole in disk.openings)
    return {'circular': circular, 'elliptical': len(disk.openings) - circular}


def valid_elliptic_point_region(region):
    return (isinstance(region, dict) and set(region) == {'circular', 'elliptical'}
            and all(type(value) is int and value >= 0 for value in region.values())
            and sum(region.values()) <= MAX_ELLIPTIC_OPENINGS)


def planar_elliptic_point_region(face):
    try:
        return _signature(_frame(face))
    except (ValueError, RuntimeError):
        return None


def _coordinates(disk, point):
    xyz = disk.axes.coords(point)
    if not all(math.isfinite(value) and abs(value) <= _LIMIT_MM for value in xyz):
        raise ValueError('The point is outside the certified elliptical projection range.')
    return xyz


def _level(boundary, point):
    x, y, _ = _coordinates(boundary, point)
    return math.hypot(x / boundary.major, y / boundary.minor)


def _witness(face, point):
    distance = face.distance_to(cad.Vertex(*point))
    return math.isfinite(distance) and distance <= _FACE_TOLERANCE


def closest_planar_elliptic_point(source, face, *, expected=None):
    """The height term is constant on the face; solve in its Euclidean chart."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for elliptical face projection.')
    disk = _frame(face, expected)
    _coordinates(disk, source)
    uv = disk.xy(source)
    flattened = disk.point(uv)
    level = _level(disk, flattened)
    if level >= 1.:
        point = disk.point(disk.nearest(uv))
        role = 'outer-rim'
    else:
        for opening in disk.openings:
            level = _level(opening, flattened)
            if level <= 1.:
                foot = opening.nearest_inner_rim(opening.xy(flattened))
                point = opening.point(foot)
                role = 'inner-circular-rim' if opening.major == opening.minor else 'inner-elliptical-rim'
                break
        else:
            point, role = flattened, 'interior'
    measured = face.distance_to(cad.Vertex(*source))
    if (not _witness(face, point) or not math.isfinite(measured)
            or abs((point - source).length - measured) > _FACE_TOLERANCE):
        raise ValueError('Could not verify the closest point on the native elliptical face.')
    return PlanarEllipticPointFoot(point, role)


def directed_planar_elliptic_point(source, unit, face, *, expected=None):
    """Keep the original forward line/plane intersection without rim clamping."""
    _validate_point_ray(source, unit)
    disk = _frame(face, expected)
    _coordinates(disk, source)
    point = _forward_planar_ray_point(source, unit, disk.axes.center, disk.axes.normal)
    # Permit round-off at a native rim, not motion of the hit towards one.
    eps = 2.e-12
    if (_level(disk, point) > 1. + eps
            or any(_level(opening, point) < 1. - eps for opening in disk.openings)):
        raise PlanarPointRayMiss('The forward projection ray misses the material of the selected ellipse.')
    if not _witness(face, point):
        raise ValueError('Could not verify the forward hit on the native elliptical face.')
    return point
