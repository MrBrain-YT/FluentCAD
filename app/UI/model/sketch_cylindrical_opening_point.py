"""Exact metric foot on a native cylindrical band or sector with one UV window."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Line

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.restore_spline_domain import _outer_only
from UI.model.sketch_cylindrical_point_projection import CylindricalPointFoot, closest_cylindrical_point


CYLINDRICAL_OPENING_NAMED_CLOSEST = 'closest_cylindrical_opening_named_point'
CYLINDRICAL_OPENING_DATUM_CLOSEST = 'closest_cylindrical_opening_datum_point'
CYLINDRICAL_OPENING_CLOSEST_MODES = (CYLINDRICAL_OPENING_NAMED_CLOSEST, CYLINDRICAL_OPENING_DATUM_CLOSEST)
CYLINDRICAL_OPENING_CLOSEST_ARCHIVE = 819

_CERTIFY_ERROR = 'Choose a cylindrical side with one strictly internal native rectangular UV opening.'
_METRIC_TOL = 2.e-7


@dataclass(frozen=True)
class CylinderWindow:
    u0: float
    u1: float
    v0: float
    v1: float

    def contains(self, u, v):
        return self.u0 < u < self.u1 and self.v0 < v < self.v1

    def ray_contact(self, u, v, eps_u, eps_v, outer_roles):
        if (u < self.u0 - eps_u or u > self.u1 + eps_u
                or v < self.v0 - eps_v or v > self.v1 + eps_v):
            return outer_roles
        angular = ('opening-start' if abs(u - self.u0) <= eps_u else
                   'opening-end' if abs(u - self.u1) <= eps_u else 'interior')
        axial = ('opening-bottom' if abs(v - self.v0) <= eps_v else
                 'opening-top' if abs(v - self.v1) <= eps_v else 'middle')
        return (angular, axial) if (angular, axial) != ('interior', 'middle') else None

    def rims(self, u, v):
        """The two bounded native generators and the two bounded circular arcs."""
        return (
            (self.u0, v, 'opening-start', 'middle'),
            (self.u1, v, 'opening-end', 'middle'),
            (u, self.v0, 'inside', 'opening-bottom'),
            (u, self.v1, 'inside', 'opening-top'),
        )


def _native_window(face, outer, wire, radius, *, radius_at=None, certify_error=_CERTIFY_ERROR, check_area=True):
    """Certify one 4-edge opening on a round support with linear radius in V."""
    native = BRepAdaptor_Surface(outer.wrapped, True)
    outer_u0, outer_u1 = native.FirstUParameter(), native.LastUParameter()
    outer_v0, outer_v1 = native.FirstVParameter(), native.LastVParameter()
    edges = tuple(wire.edges())
    if len(edges) != 4 or not wire.is_closed:
        raise ValueError(certify_error)
    epsilon_v = max(1.e-9, 32. * math.ulp(max(1., abs(outer_v0), abs(outer_v1))))
    epsilon_u = max(1.e-10, epsilon_v / radius)
    segments = []
    for edge in edges:
        pcurve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
        if (pcurve.GetType() != GeomAbs_Line or edge.is_closed
                or edge.geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)):
            raise ValueError(certify_error)
        low, high = pcurve.FirstParameter(), pcurve.LastParameter()
        if not math.isfinite(low) or not math.isfinite(high) or low >= high:
            raise ValueError(certify_error)
        a, b = pcurve.Value(low).Coord(), pcurve.Value(high).Coord()
        if not all(math.isfinite(value) for value in (*a, *b)):
            raise ValueError(certify_error)
        segments.append((edge, a, b))
    u0, v0 = (min(p[axis] for _, a, b in segments for p in (a, b)) for axis in (0, 1))
    u1, v1 = (max(p[axis] for _, a, b in segments for p in (a, b)) for axis in (0, 1))
    if (u0 <= outer_u0 + 16. * epsilon_u or u1 >= outer_u1 - 16. * epsilon_u
            or v0 <= outer_v0 + 16. * epsilon_v or v1 >= outer_v1 - 16. * epsilon_v
            or u1 - u0 <= 32. * epsilon_u or v1 - v0 <= 32. * epsilon_v):
        raise ValueError(certify_error)

    corners = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
    expected = {
        (0, 1): cad.GeomType.CIRCLE, (1, 2): cad.GeomType.LINE,
        (2, 3): cad.GeomType.CIRCLE, (0, 3): cad.GeomType.LINE,
    }

    def corner(station):
        return next((i for i, (u, v) in enumerate(corners)
                     if abs(station[0] - u) <= epsilon_u and abs(station[1] - v) <= epsilon_v), None)

    for edge, a, b in segments:
        i, j = corner(a), corner(b)
        if i is None or j is None or expected.pop(tuple(sorted((i, j))), None) != edge.geom_type:
            raise ValueError(certify_error)
        if edge.geom_type == cad.GeomType.CIRCLE:
            rim_radius = radius if radius_at is None else radius_at((a[1] + b[1]) * .5)
            if not math.isfinite(rim_radius) or rim_radius <= _METRIC_TOL:
                raise ValueError(certify_error)
            span = rim_radius * abs(b[0] - a[0])
        else:
            span = abs(b[1] - a[1])
        if not math.isclose(edge.length, span, abs_tol=_METRIC_TOL, rel_tol=1.e-9):
            raise ValueError(certify_error)
    mean_radius = radius if radius_at is None else (radius_at(v0) + radius_at(v1)) * .5
    if not math.isfinite(mean_radius) or mean_radius <= _METRIC_TOL:
        raise ValueError(certify_error)
    expected_area = mean_radius * (u1 - u0) * (v1 - v0)
    if check_area and not math.isclose(outer.area - face.area, expected_area, rel_tol=1.e-8, abs_tol=1.e-8):
        raise ValueError(certify_error)
    return native, CylinderWindow(u0, u1, v0, v1)


def cylindrical_opening_support(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.CYLINDER or not face.is_valid:
        raise ValueError(_CERTIFY_ERROR)
    holes = tuple(face.inner_wires())
    if len(holes) != 1:
        raise ValueError(_CERTIFY_ERROR)
    outer = _outer_only(face)
    cylinder, _, full, _, _ = cylindrical_rectangle(outer)
    native, window = _native_window(face, outer, holes[0], cylinder.Radius())
    return outer, native, cylinder, full, window


def _verify(face, source, foot):
    expected = (foot.point - source).length
    measured = face.distance_to(cad.Vertex(*source))
    residual = face.distance_to(cad.Vertex(*foot.point))
    if (not all(map(math.isfinite, (expected, measured, residual)))
            or abs(measured - expected) > _METRIC_TOL or residual > _METRIC_TOL):
        raise ValueError('Could not verify the metric foot on the original cylindrical opening face.')
    return foot


def closest_cylindrical_opening_point(source, face):
    """Project on actual retained material; refuse equal distinct rim minima."""
    outer, native, cylinder, _, window = cylindrical_opening_support(face)
    foot = closest_cylindrical_point(source, outer)
    if foot.role != 'inside-middle':
        return _verify(face, source, foot)
    frame = cylinder.Position()
    delta = source - cad.Vector(frame.Location().Coord())
    x, y, v = (delta.dot(cad.Vector(axis.Coord()))
               for axis in (frame.XDirection(), frame.YDirection(), frame.Direction()))
    lo = native.FirstUParameter()
    u = lo + (math.atan2(y, x) - lo) % math.tau
    if not window.contains(u, v):
        return _verify(face, source, foot)

    # In the removed rectangle the untrimmed minimizer is interior.
    # On an angular side v stays unchanged, and on an axial rim u stays
    # unchanged. Subtract the common squared radial residual analytically:
    # at large radial offsets direct squared-distance comparison can tie.
    scale = 4. * cylinder.Radius() * math.hypot(x, y)
    candidates = sorted(
        (scale * math.sin((a - u) * .5) ** 2 + (b - v) ** 2, a, b, angular, axial)
        for a, b, angular, axial in window.rims(u, v)
    )
    cost, a, b, angular, axial = candidates[0]
    tie_tolerance = max(2.e-12, 2.e-11 * cost)
    if any(other - cost <= tie_tolerance for other, _, _, _, _ in candidates[1:]):
        raise ValueError('Closest Point is ambiguous between distinct cylindrical opening boundaries.')
    return _verify(face, source, CylindricalPointFoot(cad.Vector(native.Value(a, b).Coord()), angular, axial))
