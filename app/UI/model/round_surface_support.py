"""Reviewed native analytic supports shared by face and solid modifications."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box

ROUND_SUPPORT_TYPES = frozenset((cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE))
ANALYTIC_SPLITTING_TYPES = ROUND_SUPPORT_TYPES | {cad.GeomType.PLANE}
ANALYTIC_REPLACEMENT = 'analytic_support'
ANALYTIC_SPLIT_TOOL = 'analytic_tool'
ANALYTIC_CLOSEST = 'analytic_closest'
_EPS = 1.e-7
_MAX = 1.e7


@dataclass(frozen=True)
class RoundSupport:
    kind: cad.GeomType
    center: cad.Vector
    axis: cad.Vector
    x_axis: cad.Vector
    base_radius: float
    slope: float
    start: float
    end: float
    restored_sweep: float

    @property
    def tolerance(self):
        return max(_EPS, 2.e-9 * max(self.base_radius, abs(self.start), abs(self.end)))

    def station(self, point):
        return (point - self.center).dot(self.axis)

    def point(self, station):
        return self.center + self.axis * station

    def radius(self, station):
        if self.kind == cad.GeomType.SPHERE:
            return math.sqrt(max(0., self.base_radius**2 - station**2))
        return self.base_radius + station * self.slope

    def plane(self, station):
        return cad.Plane(origin=self.point(station), x_dir=self.x_axis, z_dir=self.axis)

    def full_area(self, low, high):
        if self.kind == cad.GeomType.SPHERE:
            return math.tau * self.base_radius * (high - low)
        return math.pi * (self.radius(low) + self.radius(high)) * (high - low) * math.hypot(1., self.slope)

    def full_wrap(self, face):
        return (abs(self.restored_sweep - math.tau) < 1.e-7 and not face.inner_wires()
                and math.isclose(face.area, self.full_area(self.start, self.end), rel_tol=5.e-8, abs_tol=_EPS**2))


def support_of(face):
    if not isinstance(face, cad.Face) or not face.is_valid or face.geom_type not in ROUND_SUPPORT_TYPES:
        raise ValueError('Choose a valid cylindrical, conical or spherical face.')
    surface = BRepAdaptor_Surface(face.wrapped, True)
    kind = face.geom_type
    low, high = float(surface.FirstVParameter()), float(surface.LastVParameter())
    if kind == cad.GeomType.CYLINDER:
        model = surface.Cylinder()
        radius, slope = float(model.Radius()), 0.
    elif kind == cad.GeomType.CONE:
        model = surface.Cone()
        angle = float(model.SemiAngle())
        radius, slope = float(model.RefRadius()), math.tan(angle)
        low, high = low * math.cos(angle), high * math.cos(angle)
        if not 1.e-8 < abs(slope) < 1.e6 or min(radius + low*slope, radius + high*slope) < -_EPS:
            raise ValueError('Choose a conical face lying on one nappe and away from degenerate supports.')
    else:
        model = surface.Sphere()
        radius, slope = float(model.Radius()), 0.
        low, high = radius * math.sin(low), radius * math.sin(high)
    center = cad.Vector(model.Location().Coord())
    axis = cad.Vector(model.Position().Direction().Coord())
    x_dir = cad.Vector(model.Position().XDirection().Coord())
    span = float(surface.LastUParameter() - surface.FirstUParameter())
    if (not all(math.isfinite(x) and abs(x) <= _MAX for x in (radius, low, high, *center))
            or radius < 0. or kind != cad.GeomType.CONE and radius <= _EPS or not 1.e-8 < span <= math.tau + _EPS
            or high-low <= _EPS):
        raise ValueError('The round support has degenerate or nonfinite bounds.')
    return RoundSupport(kind, center, axis, x_dir, radius, slope, low, high, span)


def axial_bounds(support, shape):
    bounds = Bnd_Box()
    local = support.plane(0.).to_local_coords(shape)
    BRepBndLib.AddOptimal_s(local.wrapped, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError('The split body has no finite bounds.')
    _, _, low, _, _, high = bounds.Get()
    if not all(math.isfinite(z) and abs(z) < _MAX for z in (low, high)) or high-low <= _EPS:
        raise ValueError('The body exceeds the exact round support range.')
    return low, high


def round_band(support, low, high):
    """Build the exact full solid band between axial station planes."""
    if not all(math.isfinite(z) and abs(z) < _MAX for z in (low, high)) or high-low <= _EPS:
        raise ValueError('The round support has no finite positive-length interval here.')
    if support.kind == cad.GeomType.SPHERE:
        radius = support.base_radius
        if low < -radius - support.tolerance or high > radius + support.tolerance:
            raise ValueError('A fixed end plane lies beyond the replacement sphere.')
        angles = [math.degrees(math.asin(min(1., max(-1., z/radius)))) for z in (low, high)]
        return cad.Solid.make_sphere(radius, support.plane(0.), *angles, 360.)
    a, b = support.radius(low), support.radius(high)
    if min(a, b) < -support.tolerance or max(a, b) > _MAX:
        raise ValueError('The replacement cone crosses its apex between the fixed end planes.')
    plane, height = support.plane(low), high-low
    if support.kind == cad.GeomType.CYLINDER:
        return cad.Solid.make_cylinder(a, height, plane)
    return cad.Solid.make_cone(max(0., a), max(0., b), height, plane)


def band_face(solid, kind):
    patches = [face for face in solid.faces() if face.geom_type == kind]
    if len(patches) != 1 or not solid.is_valid or not patches[0].is_valid:
        raise ValueError('Could not construct one valid native analytic support.')
    return patches[0]


def extend_round_split_tool(face, body):
    """Drop patch trims only; do not generate a second cone nappe."""
    model = support_of(face)
    if model.kind == cad.GeomType.SPHERE:
        interval = -model.base_radius, model.base_radius
    else:
        low, high = axial_bounds(model, body)
        margin = max(1.e-4, .05 * (high-low))
        low, high = low-margin, high+margin
        if model.kind == cad.GeomType.CONE:
            apex = -model.base_radius / model.slope
            if model.slope > 0.:
                low = max(low, apex)
            else:
                high = min(high, apex)
        interval = low, high
    return band_face(round_band(model, *interval), model.kind)
