"""Cached exact and conservative envelopes for the Design selection volume."""
from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, pi, sin, tau, ulp

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Ellipse
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Torus
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


def _subshapes(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def _finite_range(lo, hi):
    return lo <= hi and all(isfinite(x) and not Precision.IsInfinite_s(x) for x in (lo, hi))


def _trig(a, b, lo, hi):
    """Enclose a cos(t) + b sin(t) using endpoints and analytic extrema."""
    amplitude = hypot(a, b)
    width = hi - lo
    if width >= tau or max(abs(lo), abs(hi)) > 1e6:
        return -amplitude, amplitude
    begin = a * cos(lo) + b * sin(lo)
    end = a * cos(hi) + b * sin(hi)
    phase = atan2(b, a)
    low = -amplitude if (phase + pi - lo) % tau <= width else min(begin, end)
    high = amplitude if (phase - lo) % tau <= width else max(begin, end)
    return low, high


def _product(a, b):
    corners = tuple(x * y for x in a for y in b)
    return min(corners), max(corners)


def _numeric_range(low, high, *scale):
    guard = 16 * ulp(max(abs(value) for value in (low, high, *scale)))
    return low - guard, high + guard


def _curve_ranges(edge):
    c = BRepAdaptor_Curve(edge)
    lo, hi = c.FirstParameter(), c.LastParameter()
    if not _finite_range(lo, hi):
        return None
    kind = c.GetType()
    if kind == GeomAbs_Line:
        return tuple(_numeric_range(min(pair), max(pair), lo, hi)
                     for pair in zip(c.Value(lo).Coord(), c.Value(hi).Coord()))
    if kind == GeomAbs_Circle:
        circle = c.Circle()
        axes, r1, r2 = circle.Position(), circle.Radius(), circle.Radius()
    elif kind == GeomAbs_Ellipse:
        ellipse = c.Ellipse()
        axes, r1, r2 = ellipse.Position(), ellipse.MajorRadius(), ellipse.MinorRadius()
    else:
        return None
    result = []
    for center, x, y in zip(axes.Location().Coord(), axes.XDirection().Coord(), axes.YDirection().Coord()):
        low, high = _trig(r1 * x, r2 * y, lo, hi)
        result.append(_numeric_range(center + low, center + high, center, r1, r2))
    return tuple(result)


def _surface_ranges(surface, kind):
    u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
    v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
    if not (_finite_range(u0, u1) and _finite_range(v0, v1)):
        return None
    origin_scale = 0.
    if kind == GeomAbs_Cylinder:
        cylinder = surface.Cylinder()
        axes = cylinder.Position()
        radial = (cylinder.Radius(),) * 2
        axial = v0, v1
    elif kind == GeomAbs_Cone:
        cone = surface.Cone()
        axes = cone.Position()
        angle = cone.SemiAngle()
        origin_scale = max(abs(cone.RefRadius()), abs(v0), abs(v1))
        radial = tuple(cone.RefRadius() + v * sin(angle) for v in (v0, v1))
        axial = tuple(v * cos(angle) for v in (v0, v1))
    elif kind in (GeomAbs_Sphere, GeomAbs_Torus):
        shape = surface.Sphere() if kind == GeomAbs_Sphere else surface.Torus()
        axes = shape.Position()
        major, minor = (0., shape.Radius()) if kind == GeomAbs_Sphere else (shape.MajorRadius(), shape.MinorRadius())
        radial = tuple(major + value for value in _trig(minor, 0., v0, v1))
        axial = _trig(0., minor, v0, v1)
    else:
        return None
    # Separating radial/axial contributions can overestimate the trim, but
    # the interval sum contains every point even when its terms correlate.
    result = []
    for center, x, y, z in zip(axes.Location().Coord(), axes.XDirection().Coord(),
                               axes.YDirection().Coord(), axes.Direction().Coord()):
        r0, r1 = _product(radial, _trig(x, y, u0, u1))
        z0, z1 = sorted(value * z for value in axial)
        result.append(_numeric_range(center + r0 + z0, center + r1 + z1,
                                     center, r0, r1, z0, z1, origin_scale))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class SolidEnvelope:
    min: tuple[float, float, float]
    max: tuple[float, float, float]

    @classmethod
    def of(cls, body):
        bound = body.bounding_box()
        return cls(tuple(bound.min), tuple(bound.max))

    @classmethod
    def conservative(cls, body):
        """Proven analytic hull, or None to use the established exact path."""
        solid = body.wrapped
        if (TopExp_Explorer(solid, TopAbs_EDGE, TopAbs_FACE).More()
                or TopExp_Explorer(solid, TopAbs_VERTEX, TopAbs_EDGE).More()):
            return None
        lower, upper = [float('inf')] * 3, [-float('inf')] * 3
        tolerance = 4 * Precision.Confusion_s()

        def include(ranges):
            for i, (lo, hi) in enumerate(ranges):
                lower[i] = min(lower[i], lo)
                upper[i] = max(upper[i], hi)

        for raw_face in _subshapes(solid, TopAbs_FACE):
            face = TopoDS.Face_s(raw_face)
            if not BRep_Tool.IsGeometric_s(face):
                return None
            tolerance = max(tolerance, BRep_Tool.Tolerance_s(face))
            surface = BRepAdaptor_Surface(face, True)
            kind = surface.GetType()
            if kind == GeomAbs_Plane:
                # A bounded planar face is contained by its boundary's AABB.
                # Use native 3D analytic curves, not the display triangles.
                has_boundary = False
                for raw_edge in _subshapes(face, TopAbs_EDGE):
                    edge = TopoDS.Edge_s(raw_edge)
                    if BRep_Tool.Degenerated_s(edge):
                        continue
                    if not BRep_Tool.IsGeometric_s(edge) or (ranges := _curve_ranges(edge)) is None:
                        return None
                    tolerance = max(tolerance, BRep_Tool.Tolerance_s(edge))
                    include(ranges)
                    has_boundary = True
                if not has_boundary:
                    return None
            else:
                ranges = _surface_ranges(surface, kind)
                if ranges is None:
                    return None  # No sampling of splines or unknown surfaces.
                include(ranges)

        if not all(_finite_range(lo, hi) for lo, hi in zip(lower, upper)):
            return None
        # Cover native evaluation/shape tolerance and floating arithmetic
        # roundoff before using the envelope to prove a query decision.
        return cls(tuple(x - max(tolerance, 16 * ulp(x)) for x in lower),
                   tuple(x + max(tolerance, 16 * ulp(x)) for x in upper))


class VolumeBoundaryBounds:
    """One canonical part, no visibility, region, or selection results cached."""

    def __init__(self):
        self.revision = 0
        self.clear()

    def clear(self):
        self.revision += 1
        self._part = None
        self._solids = ()
        self._broad = {}
        self._exact = {}

    def exact(self, index, revision):
        if revision != self.revision:
            raise ValueError('The visible solids changed. Reopen Select by Boundary.')
        if index not in self._exact:
            self._exact[index] = SolidEnvelope.of(self._solids[index])
        return self._exact[index]

    def visible(self, part, hidden):
        if self._part is not part:
            self.clear()
            self._part = part
            self._solids = tuple(part.solids())
        records = []
        for index, body in enumerate(self._solids):
            if index in hidden:
                continue
            envelope = self._broad.get(index)
            if envelope is None:
                try:
                    envelope = SolidEnvelope.conservative(body)
                except (ValueError, RuntimeError):
                    envelope = None
                if envelope is None:
                    envelope = self.exact(index, self.revision)
                self._broad[index] = envelope
            records.append((index, body, envelope))
        return tuple(records)
