"""Exact stretch along a curved planar spine with a certified normal rail.

Both paths consist of matching polynomial Bézier spans in one plane. At
each common parameter the guide is orthogonal to the spine; exact seams
are certified across the whole section width.
The section follows that vector in the bending plane; its out-of-plane
coordinate stays unchanged. Native tensor-product Bézier patches represent
the full motion, not a loft through sampled sections.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from scipy.integrate import quad
from scipy.optimize import brentq

from UI.model.parallel_sweep_native import BezierSpan, _cap, _native_area, _spans
from UI.model.sweep_curved_rail import _casteljau, _split_controls
from UI.model.sweep_model_rail import oriented_native_wire
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid

PLANAR_NORMAL_RAIL = 'sweep_planar_normal_rail'
PLANAR_NORMAL_RAIL_ARCHIVE = 454
_TOL = 1.e-7
_MAX_DEGREE = 7
_MAX_GUIDE_SPANS = 16
_MAX_SURFACE_PATCHES = 640
_MAX_SECTION_SPANS = 96


def validate_planar_normal_rail(args):
    if PLANAR_NORMAL_RAIL not in args:
        return False
    from UI.model.sketch_sweep import RAIL_PREFIX
    from UI.model.sweep_curved_rail import CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION
    from UI.model.sweep_model_rail import CIRCULAR_RAIL, MODEL_GUIDE_RAIL

    if (args[PLANAR_NORMAL_RAIL] is not True or args.get('rail_scaling') != 'stretch'
            or not (args.get('guide') or args.get(MODEL_GUIDE_RAIL))
            or any(key in args for key in (CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION, CIRCULAR_RAIL, RAIL_PREFIX))):
        raise ValueError('Exact Normal Rail needs one guide and Stretch without other rail modes.')
    return True


def _polynomial_chain(edges, label, origin):
    spans = _spans(edges)
    if len(spans) > _MAX_GUIDE_SPANS:
        raise ValueError(f'{label} exceeds sixteen native polynomial spans.')
    rows = []
    for span in spans:
        if len(span.poles) > _MAX_DEGREE + 1 or max(span.weights) - min(span.weights) > 1.e-10 * max(span.weights):
            raise ValueError(f'{label} must be polynomial of degree one to seven.')
        rows.append(np.asarray([tuple(point-origin) for point in span.poles]))
    return tuple(rows)


def _elevate(points, degree):
    while len(points) <= degree:
        size = len(points)
        factors = np.arange(1, size)[:, None] / size
        points = np.concatenate((points[:1], points[:-1]*factors + points[1:]*(1.-factors), points[-1:]))
    return points


def _velocity(points):
    return (len(points)-1) * np.diff(points, axis=0)


def _dot_bernstein(a, b):
    return np.sum([bernstein_product(a[:, i], b[:, i]) for i in range(a.shape[1])], axis=0)


def _cross_bernstein(a, b, axis):
    return _dot_bernstein(np.cross(axis, a), b)


def _positive(coefficients, margin, failure):
    """Bound all values of a scalar Bernstein polynomial by subdivision."""
    queue = [(np.asarray(coefficients), 0)]
    visited = 0
    while queue:
        control, depth = queue.pop()
        visited += 1
        if not np.isfinite(control).all() or min(control[0], control[-1]) <= margin:
            raise ValueError(failure)
        if np.min(control) > margin:
            continue
        if depth >= 14 or visited >= 4096:
            raise ValueError(failure)
        left, right = _split_controls(control, .5)
        queue.extend(((right, depth+1), (left, depth+1)))


@dataclass(frozen=True, slots=True)
class NormalRailSpan:
    spine: np.ndarray
    delta: np.ndarray
    stock_jacobian: np.ndarray
    stretch_jacobian: np.ndarray

    def length(self, parameter):
        derivative = _velocity(self.spine)
        distance, error = quad(lambda u: np.linalg.norm(_casteljau(derivative, u)), 0., parameter,
                               epsabs=1.e-10, epsrel=2.e-11, limit=64)
        if not math.isfinite(distance) or not math.isfinite(error) or error > 1.e-8*max(1., distance):
            raise ValueError('Could not determine the exact Normal Rail distance.')
        return distance

    def prefix(self, parameter):
        if parameter == 1.:
            return self.spine, self.delta
        spine, _ = _split_controls(self.spine, parameter)
        delta, _ = _split_controls(self.delta, parameter)
        return spine, delta


@dataclass(frozen=True, slots=True)
class NormalRailLaw:
    origin: cad.Vector
    radial: cad.Vector
    binormal: cad.Vector
    radius: float
    spans: tuple

    def prefix(self, fraction):
        """Distance is true cumulative spine arclength."""
        if type(fraction) not in (float, int) or not math.isfinite(fraction) or not 0. < fraction <= 1.:
            raise ValueError('Choose a finite Normal Rail path fraction above zero.')
        if fraction == 1.:
            return tuple((*span.prefix(1.), 1.) for span in self.spans)
        lengths = tuple(span.length(1.) for span in self.spans)
        total = math.fsum(lengths)
        target = fraction * total
        tolerance = max(1.e-10, total*1.e-11)
        result = []
        for span, length in zip(self.spans, lengths, strict=True):
            if target >= length-tolerance:
                result.append((*span.prefix(1.), 1.))
                target -= length
                if target <= tolerance:
                    break
            else:
                parameter = brentq(lambda t: span.length(t)-target, 0., 1., xtol=1.e-14)
                result.append((*span.prefix(parameter), parameter))
                break
        if not result or result[-1][2] <= 1.e-10:
            raise ValueError('Could not resolve a nondegenerate Normal Rail distance.')
        return tuple(result)

    def expected_volume(self, profile, pieces):
        area = _native_area(profile)
        mean = (profile.center(cad.CenterOf.MASS)-self.origin).dot(self.radial)/self.radius
        integrals = []
        for span, (_, _, parameter) in zip(self.spans[:len(pieces)], pieces, strict=True):
            complete = (span.stock_jacobian + mean*span.stretch_jacobian) / self.radius
            retained, _ = _split_controls(complete, parameter)
            integrals.append(parameter * float(np.mean(retained)))
        return area * math.fsum(integrals)


def normal_rail_law(profile, path, rail):
    if (not isinstance(profile, cad.Face) or not profile.is_valid or profile.geom_type != cad.GeomType.PLANE
            or not 1 <= len(path) <= _MAX_GUIDE_SPANS or not 1 <= len(rail) <= _MAX_GUIDE_SPANS
            or any(not isinstance(edge, cad.Edge) or edge.is_closed for edge in (*path, *rail))):
        raise ValueError('Exact Normal Rail needs a planar profile and two open polynomial chains.')
    directed = oriented_native_wire(profile, path, rail)
    guide_edges = tuple(directed.order_edges())
    if (guide_edges[0].position_at(0.)-directed.position_at(0.)).length > _TOL:
        guide_edges = tuple(edge.reversed() for edge in reversed(guide_edges))
    origin = path[0].position_at(0.)
    p_rows = _polynomial_chain(path, 'The Normal Rail spine', origin)
    g_rows = _polynomial_chain(guide_edges, 'The Normal Rail guide', origin)
    if len(p_rows) != len(g_rows):
        raise ValueError('The Normal Rail spine and guide must have matching span stations.')
    first = cad.Vector(*(g_rows[0][0]-p_rows[0][0]))
    tolerance = max(_TOL, 2.e-9*max(float(np.linalg.norm(row, axis=1).max()) for row in p_rows))
    if first.length <= tolerance:
        raise ValueError('The Normal Rail guide must start clear of the spine.')
    forward = path[0].tangent_at(0.).normalized()
    radial = first.normalized()
    if abs(forward.dot(radial)) > 1.e-8 or abs(profile.normal_at().dot(forward)) < 1.-1.e-8:
        raise ValueError('The Normal Rail guide and profile must share the start normal plane.')
    binormal = forward.cross(radial).normalized()
    axes = np.asarray([tuple(forward), tuple(radial), tuple(binormal)])

    # Prove global nonintersection, not just section-to-section clearance at
    # sampled stations. For each radial coordinate u, fixed physical x has
    # at most one t because F_x(t,u) increases continuously across the seams.
    # At that x, eligible u form an interval between affine ends; the
    # determinant proves F_y is increasing there. The third coordinate is fixed.
    local = cad.Plane(origin, x_dir=radial, z_dir=forward).to_local_coords(profile).bounding_box(optimal=True)
    if max(abs(local.min.Z), abs(local.max.Z)) > tolerance:
        raise ValueError('The entire Normal Rail profile must be in the starting normal plane.')
    if max(abs(local.min.X), abs(local.max.X), abs(local.min.Y), abs(local.max.Y)) > 1.e5:
        raise ValueError('The Normal Rail profile exceeds the supported geometry range.')
    spans = []
    for spine, guide in zip(p_rows, g_rows, strict=True):
        degree = max(len(spine), len(guide)) - 1
        spine, guide = _elevate(spine, degree), _elevate(guide, degree)
        delta = guide-spine
        if any(float(np.max(np.abs(points @ axes[2]))) > tolerance for points in (spine, guide)):
            raise ValueError('Exact Normal Rail needs the spine and guide in one bending plane.')
        if spans and max(np.linalg.norm(spans[-1].spine[-1]-spine[0]),
                         np.linalg.norm(spans[-1].delta[-1]-delta[0])) > _TOL:
            raise ValueError('The Normal Rail section is not continuous at a span joint.')
        velocity, delta_velocity = _velocity(spine), _velocity(delta)
        if float(np.max(np.abs(_dot_bernstein(velocity, delta)))) > 3.e-9 * max(
                1., float(np.linalg.norm(velocity, axis=1).max() * np.linalg.norm(delta, axis=1).max())):
            raise ValueError('The guide is not normal to the spine throughout matching parameters.')
        stock_j = _cross_bernstein(velocity, delta, axes[2])
        stretch_j = _cross_bernstein(delta_velocity, delta, axes[2])
        for offset in (local.min.X/first.length, local.max.X/first.length):
            _positive((velocity+offset*delta_velocity) @ axes[0], tolerance,
                      'Normal Rail section stations fold back across the spine.')
            _positive(stock_j+offset*stretch_j, tolerance,
                      'Normal Rail section stations touch or cross within the profile width.')
        spans.append(NormalRailSpan(spine, delta, stock_j, stretch_j))
    return NormalRailLaw(origin, radial, binormal, first.length, tuple(spans))


def _position(law, section_point, travel, delta):
    # Each profile coordinate is affine in the polynomial station controls,
    # so a rational section retains exactly the same weights for all t.
    relative = section_point-law.origin
    x = relative.dot(law.radial) / law.radius
    y = relative.dot(law.binormal)
    return cad.Vector(*travel) + cad.Vector(*delta)*x + law.binormal*y


def _section_patch(law, span, spine, delta):
    count_u, count_v = len(span.poles), len(spine)
    points = TColgp_Array2OfPnt(1, count_u, 1, count_v)
    weights = TColStd_Array2OfReal(1, count_u, 1, count_v)
    for i, (pole, weight) in enumerate(zip(span.poles, span.weights, strict=True), 1):
        for j, (position, normal) in enumerate(zip(spine, delta, strict=True), 1):
            points.SetValue(i, j, _position(law, pole, position, normal).to_pnt())
            weights.SetValue(i, j, weight)
    maker = BRepBuilderAPI_MakeFace(Geom_BezierSurface(points, weights), 0., 1., 0., 1., _TOL)
    if not maker.IsDone() or not cad.Face(maker.Face()).is_valid:
        raise ValueError('Could not construct the exact Normal Rail profile surface.')
    return maker.Face()


def exact_planar_normal_rail(profile, path, rail, fraction=1.):
    law = normal_rail_law(profile, path, rail)
    pieces = law.prefix(fraction)
    boundaries = [_spans(wire.order_edges()) for wire in (profile.outer_wire(), *profile.inner_wires())]
    count = sum(map(len, boundaries))
    if count > _MAX_SECTION_SPANS or count*len(pieces) > _MAX_SURFACE_PATCHES:
        raise ValueError('Exact Normal Rail exceeds the native section patch budget.')

    def cap(position, normal):
        return _cap([tuple(BezierSpan(tuple(_position(law, pole, position, normal) for pole in span.poles),
                                      span.weights) for span in loop) for loop in boundaries], cad.Vector(0, 0, 0))

    first_spine, first_delta, _ = pieces[0]
    last_spine, last_delta, _ = pieces[-1]
    start, finish = cap(first_spine[0], first_delta[0]), cap(last_spine[-1], last_delta[-1])
    area = _native_area(profile)
    last = np.linalg.norm(last_delta[-1])/law.radius
    if (abs(_native_area(start)-area) > 2.e-6*max(1., area)
            or abs(_native_area(finish)-area*last) > 2.e-6*max(1., area*last)):
        raise ValueError('Exact Normal Rail could not preserve the certified section areas.')
    sides = [_section_patch(law, span, spine, delta) for loop in boundaries for span in loop
             for spine, delta, _ in pieces]
    try:
        solid = sew_periodic_solid([*sides, start.wrapped, finish.wrapped], _TOL)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('Could not sew the exact Normal Rail profile.') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped) > 5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped) > 5.e-6 for vertex in solid.vertices())):
        raise ValueError('The Normal Rail seams exceed native geometry tolerance.')
    output = solid.translate(law.origin)
    expected = law.expected_volume(profile, pieces)
    measured = GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped, measured, 1.e-10)
    actual = measured.Mass()
    if (not output.is_valid or len(output.solids()) != 1 or not math.isfinite(actual) or actual <= 1.e-9
            or not math.isfinite(expected) or expected <= 1.e-9
            or abs(actual-expected) > 2.e-6*max(1., expected)):
        raise ValueError('The exact Normal Rail result does not match its verified volume.')
    return output
