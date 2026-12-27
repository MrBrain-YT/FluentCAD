"""Certified metric point projection on full and native rectangular polynomial Bézier patches."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.Standard import Standard_Failure
from OCP.Geom import Geom_BezierSurface, Geom_RectangularTrimmedSurface
from scipy.optimize import brentq, minimize

from UI.model.parametric_surface_extension import _trim_edges
from UI.model.sketch_planar_point_projection import native_datum_source_point

BEZIER_NAMED_POINT_CLOSEST = 'closest_bezier_named_point'
BEZIER_DATUM_POINT_CLOSEST = 'closest_bezier_datum_point'
BEZIER_POINT_MODES = (BEZIER_NAMED_POINT_CLOSEST, BEZIER_DATUM_POINT_CLOSEST)
BEZIER_POINT_ARCHIVE = 776
RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST = 'closest_rectangular_bezier_named_point'
RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST = 'closest_rectangular_bezier_datum_point'
RECTANGULAR_BEZIER_POINT_MODES = (RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST, RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST)
RECTANGULAR_BEZIER_POINT_ARCHIVE = 777

_UNIT_BOX = (0., 1., 0., 1.)
_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7
_UV_EDGE = 2.e-12
_DOMAIN = 'Choose a full nonrational Bézier face with four native parameter boundaries.'
_RECTANGULAR_DOMAIN = 'Choose a proper nonrational Bézier subtrim with four native parameter boundaries.'
_UNCERTIFIED = 'Could not certify a unique nearest point on the selected Bézier face.'


@dataclass(frozen=True)
class BezierPointFoot:
    point: cad.Vector
    uv: tuple[float, float]
    role: str


def _native_chart(face, domain_error):
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.BEZIER
            or not math.isfinite(face.area) or face.area <= _FACE_TOLERANCE**2):
        raise ValueError(domain_error)
    chart = BRep_Tool.Surface_s(face.wrapped)
    while isinstance(chart, Geom_RectangularTrimmedSurface):
        chart = chart.BasisSurface()
    if (not isinstance(chart, Geom_BezierSurface) or chart.IsURational() or chart.IsVRational()
            or chart.IsUClosed() or chart.IsVClosed()
            or not 1 <= chart.UDegree() <= 4 or not 1 <= chart.VDegree() <= 4):
        raise ValueError(domain_error)
    return chart


def _check_boundaries(face, trim, domain_error, *, wire=None):
    try:
        _trim_edges(face, trim, _UV_EDGE, wire=wire)
    except (ValueError, Standard_Failure) as exc:
        raise ValueError(domain_error) from exc


def _native_poles(chart):
    poles = np.array([[chart.Pole(i+1, j+1).Coord() for j in range(chart.NbVPoles())]
                     for i in range(chart.NbUPoles())], dtype=float)
    if not np.isfinite(poles).all() or np.max(np.abs(poles)) > _LIMIT_MM:
        raise ValueError('The selected Bézier face is outside the certified projection range.')
    return poles


def bezier_point_domain(face):
    chart = _native_chart(face, _DOMAIN)
    actual = BRepTools.UVBounds_s(face.wrapped)
    if any(not math.isfinite(value) or abs(value-wanted) > _UV_EDGE
           for value, wanted in zip(actual, _UNIT_BOX, strict=True)):
        raise ValueError(_DOMAIN)
    _check_boundaries(face, _UNIT_BOX, _DOMAIN)
    return chart, _native_poles(chart)


def _native_uv(uv, bounds):
    return tuple(lower if x == 0. else upper if x == 1. else lower+(upper-lower)*x
                 for x, lower, upper in zip(uv, bounds[::2], bounds[1::2], strict=True))


def rectangular_bezier_point_domain(face):
    chart = _native_chart(face, _RECTANGULAR_DOMAIN)
    trim = tuple(BRepTools.UVBounds_s(face.wrapped))
    if (any(not math.isfinite(value) or value < 0. or value > 1. for value in trim)
            or any(upper-lower <= 16.*_UV_EDGE for lower, upper in zip(trim[::2], trim[1::2], strict=True))
            or all(abs(value-wanted) <= _UV_EDGE for value, wanted in zip(trim, _UNIT_BOX, strict=True))):
        raise ValueError(_RECTANGULAR_DOMAIN)
    _check_boundaries(face, trim, _RECTANGULAR_DOMAIN)
    _native_poles(chart)
    try:
        local = chart.Copy()
        local.Segment(*trim)
    except Standard_Failure as exc:
        raise ValueError(_RECTANGULAR_DOMAIN) from exc
    if local.Bounds() != _UNIT_BOX or (local.UDegree(), local.VDegree()) != (chart.UDegree(), chart.VDegree()):
        raise ValueError(_RECTANGULAR_DOMAIN)
    poles = _native_poles(local)
    # Segment is an exact polynomial restriction. Verify its parameter
    # orientation independently at a unisolvent tensor grid of both degrees.
    for u in np.linspace(0., 1., local.NbUPoles()):
        for v in np.linspace(0., 1., local.NbVPoles()):
            expected = np.asarray(chart.Value(*_native_uv((u, v), trim)).Coord())
            error = float(np.linalg.norm(expected-_value(poles, (u, v))))
            if not math.isfinite(error) or error > _FACE_TOLERANCE*.1:
                raise ValueError(_RECTANGULAR_DOMAIN)
    return chart, poles, trim


def _derivative(net, axis):
    degree = net.shape[axis]-1
    if degree:
        return degree*np.diff(net, axis=axis)
    return np.zeros_like(net)


def _product_weights(a, b):
    return np.array([[math.comb(a, i)*math.comb(b, j)/math.comb(a+b, i+j)
                      for j in range(b+1)] for i in range(a+1)])


def _tensor_dot(first, second):
    p, q = (size-1 for size in first.shape[:2])
    s, t = (size-1 for size in second.shape[:2])
    weight_u, weight_v = _product_weights(p, s), _product_weights(q, t)
    result = np.zeros((p+s+1, q+t+1))
    for i, j in np.ndindex(first.shape[:2]):
        products = np.einsum('klc,c->kl', second, first[i, j])
        result[i:i+s+1, j:j+t+1] += weight_u[i, :, None]*weight_v[j, None, :]*products
    return result


def _elevate(net, shape):
    for axis, target in enumerate(shape):
        coefficients = np.moveaxis(net, axis, 0)
        while len(coefficients) < target:
            degree = len(coefficients)
            result = np.empty((degree+1, *coefficients.shape[1:]))
            result[0], result[-1] = coefficients[0], coefficients[-1]
            weights = np.arange(1, degree, dtype=float)/degree
            result[1:-1] = weights[:, None]*coefficients[:-1]+(1.-weights[:, None])*coefficients[1:]
            coefficients = result
        net = np.moveaxis(coefficients, 0, axis)
    return net


def _basis(n, u):
    return np.array([math.comb(n-1, i)*u**i*(1.-u)**(n-1-i) for i in range(n)])


def _value(net, uv):
    weights = tuple(_basis(n, coordinate) for n, coordinate in zip(net.shape[:2], uv, strict=True))
    return np.einsum('i,j,ijk->k', *weights, net)


@dataclass(frozen=True)
class _Metric:
    residual: np.ndarray
    du: np.ndarray
    dv: np.ndarray
    duu: np.ndarray
    duv: np.ndarray
    dvv: np.ndarray

    @classmethod
    def from_net(cls, residual):
        du, dv = _derivative(residual, 0), _derivative(residual, 1)
        return cls(residual, du, dv, _derivative(du, 0), _derivative(du, 1), _derivative(dv, 1))

    def objective(self, uv):
        d, u, v = (_value(net, uv) for net in (self.residual, self.du, self.dv))
        return .5*float(d@d), np.array([d@u, d@v])

    def hessian(self, uv):
        d, u, v, uu, cross, vv = (_value(net, uv) for net in (
            self.residual, self.du, self.dv, self.duu, self.duv, self.dvv))
        mixed = u@v + d@cross
        return np.array([[u@u + d@uu, mixed], [mixed, v@v + d@vv]])

    def positivity_margin(self):
        shape = tuple(2*n-1 for n in self.residual.shape[:2])
        hessian = np.empty((*shape, 2, 2))
        for i, j, first, second, derivative in (
            (0, 0, self.du, self.du, self.duu),
            (0, 1, self.du, self.dv, self.duv),
            (1, 1, self.dv, self.dv, self.dvv),
        ):
            value = _elevate(_tensor_dot(first, second), shape)
            value += _elevate(_tensor_dot(self.residual, derivative), shape)
            hessian[:, :, i, j] = hessian[:, :, j, i] = value
        # The tensor Bernstein basis is nonnegative and sums to one.
        # Elevating to the same degrees makes the Hessian a convex
        # combination of the coefficient matrices, not of sampled values.
        # Reserve a margin for float operations and near-singular inputs.
        error = 4096.*np.finfo(float).eps*max(1., float(np.max(np.abs(hessian))))
        margin = float(np.min(np.linalg.eigvalsh(hessian)))-error
        if not math.isfinite(margin) or margin <= 16.*error:
            raise ValueError(_UNCERTIFIED)
        return margin

    def speed_bound(self):
        return sum(float(np.linalg.norm(net, axis=2).max()) for net in (self.du, self.dv))


def _edge_minimum(metric, axis, side):
    moving = 1-axis

    def at(value):
        return (side, value) if axis == 0 else (value, side)

    def gradient(value):
        return metric.objective(at(value))[1][moving]

    if gradient(0.) >= 0.:
        return at(0.)
    if gradient(1.) <= 0.:
        return at(1.)
    return at(brentq(gradient, 0., 1., xtol=2.e-15, rtol=2.e-14))


def _kkt_error(metric, uv):
    _, gradient = metric.objective(uv)
    residual = [min(0., value) if coord == 0. else max(0., value) if coord == 1. else value
                for coord, value in zip(uv, gradient, strict=True)]
    return float(np.linalg.norm(residual))


def _snap_box(uv):
    return tuple(0. if x <= _UV_EDGE else 1. if x >= 1.-_UV_EDGE else float(x) for x in uv)


def _polish(metric, uv):
    # L-BFGS-B may stop on function-value convergence before the strict
    # world-space residual does. Refine analytically and keep only steps
    # that reduce the KKT error; verification still decides acceptance.
    uv = _snap_box(uv)
    for _ in range(12):
        _, gradient = metric.objective(uv)
        free = [axis for axis, (x, g) in enumerate(zip(uv, gradient, strict=True))
                if 0. < x < 1. or (x == 0. and g < 0.) or (x == 1. and g > 0.)]
        before = _kkt_error(metric, uv)
        if not free or before <= 2.e-15:
            break
        direction = np.zeros(2)
        direction[free] = np.linalg.solve(metric.hessian(uv)[np.ix_(free, free)], -gradient[free])
        for half in range(12):
            candidate = _snap_box(np.clip(np.asarray(uv)+direction*(.5**half), 0., 1.))
            if _kkt_error(metric, candidate) < before:
                uv = candidate
                break
        else:
            break
    return uv


def _minimum(metric, margin, scale):
    trial = minimize(metric.objective, [.5, .5], jac=True, method='L-BFGS-B', bounds=((0., 1.), (0., 1.)),
                     options={'ftol': 1.e-15, 'gtol': 1.e-14, 'maxiter': 120})
    candidates = [_edge_minimum(metric, axis, side) for axis in (0, 1) for side in (0., 1.)]
    if np.isfinite(trial.x).all() and all(0. <= value <= 1. for value in trial.x):
        candidates.append(_polish(metric, trial.x))
    # Strong monotonicity on the box bounds the parameter error by the
    # projected KKT residual / certified lower eigenvalue. Convert it to
    # a world-space error budget before allowing the point to leave here.
    limit = _FACE_TOLERANCE*.2
    world_scale = metric.speed_bound()*scale
    verified = [uv for uv in candidates if _kkt_error(metric, uv)*world_scale <= limit*margin]
    if not verified:
        raise ValueError(_UNCERTIFIED)
    return min(verified, key=lambda uv: metric.objective(uv)[0])


def _bezier_foot(source, face, domain):
    if native_datum_source_point(source) is None or max(map(abs, source)) > _LIMIT_MM:
        raise ValueError('Choose a finite standalone point for the Bézier projection.')
    chart, poles, bounds = domain(face)
    residual = poles - np.asarray(tuple(source), dtype=float)
    scale = max(1., float(np.max(np.abs(residual))))
    metric = _Metric.from_net(residual/scale)
    uv = _minimum(metric, metric.positivity_margin(), scale)
    native = _native_uv(uv, bounds)
    point = cad.Vector(chart.Value(*native).Coord())
    evaluated = source + cad.Vector(_value(metric.residual, uv)*scale)
    witness = face.distance_to(cad.Vertex(*point))
    measured = face.distance_to(cad.Vertex(*source))
    if (not all(math.isfinite(value) for value in (witness, measured)) or witness > _FACE_TOLERANCE
            or (evaluated-point).length > _FACE_TOLERANCE
            or abs((source-point).length-measured) > _FACE_TOLERANCE):
        raise ValueError('Could not verify the closest point on the native Bézier face.')
    roles = tuple(label for value, lower, upper in zip(uv, ('u-min', 'v-min'), ('u-max', 'v-max'), strict=True)
                  if (label := lower if value == 0. else upper if value == 1. else None))
    return BezierPointFoot(point, native, '/'.join(roles) or 'bezier-interior')

def _full_domain(face):
    return (*bezier_point_domain(face), _UNIT_BOX)


def closest_bezier_point(source, face):
    return _bezier_foot(source, face, _full_domain)


def closest_rectangular_bezier_point(source, face):
    return _bezier_foot(source, face, rectangular_bezier_point_domain)
