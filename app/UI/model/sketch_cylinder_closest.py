"""Exact rational closest-point image of an oblique straight sketch segment."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.curve_spans import make_curve_edge
from UI.model.cylindrical_surface_offset import cylindrical_rectangle


CLOSEST_SPATIAL_CYLINDER = 'closest_spatial_cylinder'
_MAX_MM = 100_000.
_DEGREE = 4


def _polynomial_to_bernstein(power, start, stop):
    """Power coefficients in t to Bernstein coefficients over [start, stop]."""
    span = stop - start
    order = len(power) - 1
    zero = power[0] * 0.
    rebased = [sum((power[k] * (math.comb(k, j) * start ** (k - j) * span ** j)
                    for k in range(j, order + 1)), zero) for j in range(order + 1)]
    return [sum((rebased[j] * (math.comb(i, j) / math.comb(order, j)) for j in range(i + 1)), zero)
            for i in range(order + 1)]


def _make_rational_edge(center, radial, tangent, axis, radius, height0, height_delta, u0, u1):
    """Numerator and denominator of the exact half-angle rational parameterization."""
    # theta is the polar angle relative to the closest point of the source's
    # radial line to the cylinder axis. u=tan(theta/2), |u|<1. The source's
    # height is height0 + height_delta*tan(theta). Multiplying by
    # W=(1-u^2)*(1+u^2) gives vector polynomials of degree four.
    p, q = radial * radius, tangent * radius
    h, dz = axis * height0, axis * height_delta
    numerator = (p + h, 2. * (q + dz), -2. * p, 2. * (dz - q), p - h)
    bezier = _polynomial_to_bernstein(numerator, u0, u1)
    poles = TColgp_Array1OfPnt(1, _DEGREE + 1)
    weights = TColStd_Array1OfReal(1, _DEGREE + 1)
    for i, weighted in enumerate(bezier):
        # The blossom of 1-u^4 gives positive Bernstein weights even when
        # the endpoints are on opposite sides of the polar reference.
        weight = 1. - u0 ** (_DEGREE - i) * u1 ** i
        if not math.isfinite(weight) or weight <= 1.e-5:
            raise ValueError('The closest-point conic support is too close to the cylinder axis.')
        pole = center + weighted / weight
        if (pole - center).length > _MAX_MM or any(not math.isfinite(c) for c in pole):
            raise ValueError('The closest-point curve exceeds the bounded cylinder range.')
        poles.SetValue(i + 1, pole.to_pnt())
        weights.SetValue(i + 1, weight)
    return make_curve_edge(Geom_BezierCurve(poles, weights))


def _entire_angle_inside(center, travel, low, high, tolerance):
    first, last = sorted((center, center + travel))
    n = math.floor((low - first) / math.tau)
    return any(first + k * math.tau >= low - tolerance and last + k * math.tau <= high + tolerance
               for k in (n - 1, n, n + 1, n + 2))


def closest_projection_of_oblique_segment(edge, face):
    """Project pointwise to a regular cylinder, without fitting/sample interpolation.

    A changing closest boundary would need multiple pieces and a distinct link
    recipe. This mode requires a single native line, arc or rational Bézier.
    """
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Oblique Closest Point requires a valid straight segment.')
    cylinder, _, full, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstVParameter(), support.LastVParameter()
    radius = cylinder.Radius()
    center = cad.Vector(cylinder.Location().Coord())
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    a, b = [edge.position_at(t) - center for t in (0., 1.)]
    z0, z1 = a.dot(axis), b.dot(axis)
    if max(a.length, b.length, radius, abs(low), abs(high)) > _MAX_MM:
        raise ValueError('The geometry exceeds the bounded cylinder range.')
    pa, pb = a - axis * z0, b - axis * z1
    direction = pb - pa
    tolerance = max(1.e-7, 1.e-9 * radius)
    if min(pa.length, pb.length) <= tolerance:
        raise ValueError('Closest Point is ambiguous on the cylinder axis.')
    # The finite axial foot is independently clamped. A piece that crosses a
    # rim is neither entirely planar nor a single smooth rational edge.
    if max(z0, z1) <= low + tolerance:
        z0 = z1 = low
    elif min(z0, z1) >= high - tolerance:
        z0 = z1 = high
    elif min(z0, z1) < low - tolerance or max(z0, z1) > high + tolerance:
        raise ValueError('The oblique closest-point curve crosses an axial rim; split the source at the rim first.')
    else:
        z0, z1 = min(high, max(low, z0)), min(high, max(low, z1))

    x_axis = cad.Vector(cylinder.Position().XDirection().Coord())
    y_axis = cad.Vector(cylinder.Position().YDirection().Coord())

    def angle(p):
        return math.atan2(p.dot(y_axis), p.dot(x_axis))

    def inside(start, travel):
        if not full and not _entire_angle_inside(start, travel, support.FirstUParameter(), support.LastUParameter(),
                                                 tolerance / radius):
            raise ValueError('The oblique closest-point curve leaves the angular sector.')

    if direction.length <= 1.e-10:
        inside(angle(pa), 0.)
        points = [center + pa.normalized() * radius + axis * height for height in (z0, z1)]
        if (points[1] - points[0]).length <= tolerance:
            raise ValueError('The segment projects to a point, not a generator.')
        return cad.Edge.make_line(*points)
    tangent = direction.normalized()
    s0, s1 = pa.dot(tangent), pb.dot(tangent)
    foot = pa - tangent * s0
    d = foot.length
    if d <= tolerance:
        if s0 * s1 <= 0. or d > 1.e-10:
            raise ValueError('Closest Point is ambiguous near the cylinder axis.')
        inside(angle(pa), 0.)
        points = [center + pa.normalized() * radius + axis * height for height in (z0, z1)]
        if (points[1] - points[0]).length <= tolerance:
            raise ValueError('The segment projects to a point, not a generator.')
        return cad.Edge.make_line(*points)
    theta0, theta1 = math.atan2(s0, d), math.atan2(s1, d)
    radial = foot.normalized()
    orientation = radial.cross(tangent).dot(axis)
    inside(angle(pa), orientation * (theta1 - theta0))

    def expected(fraction):
        angle_value = math.atan2(s0 + (s1 - s0) * fraction, d)
        vector = radial * math.cos(angle_value) + tangent * math.sin(angle_value)
        return center + vector * radius + axis * (z0 + (z1 - z0) * fraction)

    if abs(z1 - z0) <= 1.e-10:
        start, end = expected(0.), expected(1.)
        angle_middle = (theta0 + theta1) / 2.
        mid = center + axis * z0 + radius * (radial * math.cos(angle_middle) + tangent * math.sin(angle_middle))
        if (end - start).length <= tolerance:
            raise ValueError('The segment projects to a point, not an arc.')
        return cad.Edge.make_three_point_arc(start, mid, end)

    rate = (z1 - z0) / (s1 - s0)
    u0, u1 = (math.tan(t / 2.) for t in (theta0, theta1))
    result = _make_rational_edge(center, radial, tangent, axis, radius, z0 - rate * s0, rate * d, u0, u1)
    if (not result.is_valid or result.is_closed or result.length <= tolerance
            or any((result.position_at(float(i)) - expected(float(i))).length > tolerance for i in (0, 1))):
        raise ValueError('Could not construct an exact oriented closest-point curve.')
    return result


@dataclass(frozen=True, slots=True)
class CylinderAxialProjectionPiece:
    interval: tuple[float, float]
    role: str
    edge: cad.Edge


def closest_projection_across_cylinder_rims(edge, face):
    """Split an oblique segment at exact source stations of finite axial rims.

    Each branch uses the native single-interval closest construction: circular
    on a clamp plateau, rational in the axial interior. A regular cylindrical
    sector is allowed only if its angular limits do not participate. Do not
    turn a non-unique or collapsed interval into a silently shortened path.
    """
    if not isinstance(edge, cad.Edge) or edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Axial-rim Closest Point needs a valid straight segment.')
    cylinder, _, _, _, _ = cylindrical_rectangle(face)
    support = BRepAdaptor_Surface(face.wrapped, True)
    low, high = support.FirstVParameter(), support.LastVParameter()
    axis = cad.Vector(cylinder.Axis().Direction().Coord())
    center = cad.Vector(cylinder.Location().Coord())
    first, last = (edge.position_at(t) for t in (0., 1.))
    span = last - first
    z0 = (first - center).dot(axis)
    travel = span.dot(axis)
    tolerance = max(1.e-7, 1.e-9 * cylinder.Radius())
    reach = max((first - center).length, (last - center).length, abs(low), abs(high), cylinder.Radius())
    if not math.isfinite(reach) or reach > _MAX_MM:
        raise ValueError('The geometry exceeds the bounded cylinder range.')
    if abs(travel) <= tolerance:
        raise ValueError('The straight segment does not cross a finite cylinder rim.')
    from UI.model.sketch_piecewise_cylinder_closest import closest_piecewise_cylinder

    crossings = tuple((rim - z0) / travel for rim in (low, high))
    interior = tuple(station for station in crossings if 0. < station < 1.)
    if not interior:
        raise ValueError('The straight segment does not cross a finite cylinder rim.')
    stations = (0., *sorted(interior), 1.)
    if any((b - a) * abs(travel) <= tolerance for a, b in zip(stations[:-1], stations[1:], strict=True)):
        raise ValueError('The axial crossing is too close to a segment endpoint or another rim.')
    path = closest_piecewise_cylinder(edge, face)
    roles = {'inside-bottom': 'lower-rim', 'inside-middle': 'side', 'inside-top': 'upper-rim'}
    if any(piece.role not in roles for piece in path.pieces):
        raise ValueError('The oblique closest-point curve leaves the angular sector.')
    if len(path.pieces) != len(stations) - 1:
        raise ValueError('The segment projects to a point on one of the cylindrical rims.')
    output = []
    for piece, interval in zip(path.pieces, zip(stations[:-1], stations[1:], strict=True), strict=True):
        role = roles[piece.role]
        native = piece.edge
        expected = cad.GeomType.BEZIER if role == 'side' else cad.GeomType.CIRCLE
        if (native.geom_type != expected or any(abs(given - wanted) > 4.e-13
                                               for given, wanted in zip(piece.domain, interval, strict=True))):
            raise ValueError('The straight segment does not produce a nondegenerate rim-and-side path.')
        output.append(CylinderAxialProjectionPiece(interval, role, native))
    return tuple(output)
