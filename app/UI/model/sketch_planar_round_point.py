"""Finite exact point projection to disks and concentric planar rings."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_annulus_closest import AnnulusFrame
from UI.model.sketch_disk_closest import DiskFrame
from UI.model.sketch_planar_point_projection import (
    PlanarPointRayMiss, _forward_planar_ray_point, _validate_point_ray, native_datum_source_point,
)
from UI.model.sketch_trimmed_round_closest import NativeAxes

PLANAR_ROUND_POINT_REGION = 'planar_round_region'
PLANAR_ROUND_POINT_ARCHIVE = 767
PLANAR_ROUND_POINT_REGIONS = ('disk', 'annulus')

_DOMAIN = 'Choose a true circular planar disk or a concentric circular ring.'
_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class PlanarRoundPointRegion:
    axes: NativeAxes
    inner: float
    outer: float

    @classmethod
    def from_face(cls, face):
        if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE or not face.is_valid:
            raise ValueError(_DOMAIN)
        if face.inner_wires():
            ring = AnnulusFrame.from_face(face)
            edge, = face.inner_wires()[0].edges()
            inner_center = cad.Vector(BRepAdaptor_Curve(edge.wrapped).Circle().Location().Coord())
            if (inner_center-ring.axes.center).length > 2.e-9:
                raise ValueError(_DOMAIN)
            axes, inner, outer = ring.axes, ring.inner, ring.outer
        else:
            disk = DiskFrame.from_face(face)
            axes, inner, outer = disk.axes, 0., disk.radius
        if max(outer, *map(abs, axes.center)) > _LIMIT_MM:
            raise ValueError('The selected disk or ring is outside the certified projection range.')
        return cls(axes, inner, outer)

    @property
    def kind(self):
        return 'annulus' if self.inner else 'disk'

    def coordinates(self, source):
        x, y, z = self.axes.coords(source)
        if not all(math.isfinite(value) and abs(value) <= _LIMIT_MM for value in (x, y, z)):
            raise ValueError('The source is outside the certified disk or ring projection range.')
        return x, y, z

    def point(self, x, y):
        return self.axes.center + self.axes.x*x + self.axes.y*y


@dataclass(frozen=True)
class PlanarRoundPointFoot:
    point: cad.Vector
    role: str


def planar_round_point_kind(face):
    try:
        return PlanarRoundPointRegion.from_face(face).kind
    except (ValueError, RuntimeError):
        return None


def _pinned_region(face, expected):
    region = PlanarRoundPointRegion.from_face(face)
    if expected is not None and region.kind != expected:
        raise ValueError('The linked circular point projection no longer has the original disk or ring.')
    return region


def closest_planar_round_point(source, face, *, expected=None):
    """The axial height is constant, so only the in-plane radial distance varies."""
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the disk or ring projection.')
    region = _pinned_region(face, expected)
    x, y, _ = region.coordinates(source)
    radius = math.hypot(x, y)
    if region.inner and radius <= 1.e-9:
        raise ValueError('Closest Point is ambiguous on the axis of the planar ring.')
    if region.inner and radius <= region.inner:
        ratio, role = region.inner/radius, 'inner-rim'
    elif radius >= region.outer:
        ratio, role = region.outer/radius, 'outer-rim'
    else:
        ratio, role = 1., 'interior'
    point = region.point(x*ratio, y*ratio)
    witness = face.distance_to(cad.Vertex(*point))
    measured = face.distance_to(cad.Vertex(*source))
    if (not all(math.isfinite(value) for value in (witness, measured)) or witness > _FACE_TOLERANCE
            or abs((point-source).length-measured) > _FACE_TOLERANCE):
        raise ValueError('The closest point could not be verified on the native disk or ring.')
    return PlanarRoundPointFoot(point, role)


def directed_planar_round_point(source, unit, face, *, expected=None):
    """Keep the one forward line/plane intersection only if it hits material."""
    _validate_point_ray(source, unit)
    region = _pinned_region(face, expected)
    region.coordinates(source)
    point = _forward_planar_ray_point(source, unit, region.axes.center, region.axes.normal)
    x, y, _ = region.coordinates(point)
    radius = math.hypot(x, y)
    # This tolerance only covers numerical noise at an exact rim. The
    # returned point is never clamped, including for a hit near the boundary.
    eps = 2.e-9
    if radius < region.inner - eps or radius > region.outer + eps:
        raise PlanarPointRayMiss('The forward projection ray misses the material of the selected disk or ring.')
    witness = face.distance_to(cad.Vertex(*point))
    if not math.isfinite(witness) or witness > _FACE_TOLERANCE:
        raise ValueError('The forward hit could not be verified on the native disk or ring.')
    return point
