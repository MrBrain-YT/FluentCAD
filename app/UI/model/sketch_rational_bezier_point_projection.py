"""Certified nearest point on a complete positive-weight native Bézier face."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BezierSurface, Geom_RectangularTrimmedSurface
from OCP.Standard import Standard_Failure

from UI.model.sketch_bezier_point_projection import (
    BezierPointFoot, _FACE_TOLERANCE, _LIMIT_MM, _UNIT_BOX, _UV_EDGE,
    _check_boundaries, _derivative, _elevate, _minimum, _native_poles, _native_uv, _tensor_dot, _value,
)
from UI.model.sketch_planar_point_projection import native_datum_source_point

RATIONAL_BEZIER_NAMED_POINT_CLOSEST = 'closest_rational_bezier_named_point'
RATIONAL_BEZIER_DATUM_POINT_CLOSEST = 'closest_rational_bezier_datum_point'
RATIONAL_BEZIER_POINT_MODES = (RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RATIONAL_BEZIER_DATUM_POINT_CLOSEST)
RATIONAL_BEZIER_POINT_ARCHIVE = 781
RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST = 'closest_rectangular_rational_bezier_named_point'
RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST = 'closest_rectangular_rational_bezier_datum_point'
RECTANGULAR_RATIONAL_BEZIER_POINT_MODES = (
    RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
)
RECTANGULAR_RATIONAL_BEZIER_POINT_ARCHIVE = 782

_DOMAIN = 'Choose a full positive-weight Bézier face with four native parameter boundaries.'
_RECTANGULAR_DOMAIN = 'Choose a proper positive-weight Bézier subtrim with four native parameter boundaries.'
_UNCERTIFIED = 'Could not certify a unique nearest point on the selected weighted Bézier face.'
_WITNESS = 'Could not verify the closest point on the native weighted Bézier face.'
_WEIGHT_RATIO_LIMIT = 16.
_DEGREE_LIMIT = 3
_ISOLATION_REACH = 6.


def _rational_chart(face, error):
    if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.BEZIER
            or not math.isfinite(face.area) or face.area <= _FACE_TOLERANCE**2):
        raise ValueError(error)
    chart = BRep_Tool.Surface_s(face.wrapped)
    while isinstance(chart, Geom_RectangularTrimmedSurface):
        chart = chart.BasisSurface()
    if (not isinstance(chart, Geom_BezierSurface) or not (chart.IsURational() or chart.IsVRational())
            or chart.IsUClosed() or chart.IsVClosed()
            or not 1 <= chart.UDegree() <= _DEGREE_LIMIT or not 1 <= chart.VDegree() <= _DEGREE_LIMIT):
        raise ValueError(error)
    return chart


def _control_weights(chart, error):
    w = np.array([[chart.Weight(i+1, j+1) for j in range(chart.NbVPoles())]
                  for i in range(chart.NbUPoles())], dtype=float)
    if not np.isfinite(w).all() or float(w.max()) <= 0.:
        raise ValueError(error)
    w /= w.max()
    if float(w.min()) < 1./_WEIGHT_RATIO_LIMIT:
        raise ValueError(error)
    return w[..., None]


def rational_bezier_point_domain(face):
    chart = _rational_chart(face, _DOMAIN)
    actual = BRepTools.UVBounds_s(face.wrapped)
    if any(not math.isfinite(value) or abs(value-wanted) > _UV_EDGE
           for value, wanted in zip(actual, _UNIT_BOX, strict=True)):
        raise ValueError(_DOMAIN)
    _check_boundaries(face, _UNIT_BOX, _DOMAIN)
    return chart, _native_poles(chart), _control_weights(chart, _DOMAIN)


def rectangular_rational_bezier_point_domain(face):
    chart = _rational_chart(face, _RECTANGULAR_DOMAIN)
    trim = tuple(BRepTools.UVBounds_s(face.wrapped))
    if (any(not math.isfinite(value) or value < 0. or value > 1. for value in trim)
            or any(upper-lower <= 16.*_UV_EDGE for lower, upper in zip(trim[::2], trim[1::2], strict=True))
            or all(abs(value-wanted) <= _UV_EDGE for value, wanted in zip(trim, _UNIT_BOX, strict=True))):
        raise ValueError(_RECTANGULAR_DOMAIN)
    _check_boundaries(face, trim, _RECTANGULAR_DOMAIN)
    _native_poles(chart)
    _control_weights(chart, _RECTANGULAR_DOMAIN)
    try:
        local = chart.Copy()
        local.Segment(*trim)
    except Standard_Failure as exc:
        raise ValueError(_RECTANGULAR_DOMAIN) from exc
    degrees = (chart.UDegree(), chart.VDegree())
    if local.Bounds() != _UNIT_BOX or (local.UDegree(), local.VDegree()) != degrees:
        raise ValueError(_RECTANGULAR_DOMAIN)
    poles = _native_poles(local)
    weights = _control_weights(local, _RECTANGULAR_DOMAIN)
    homogeneous = poles * weights
    # Check the kernel's homogeneous restriction on the original chart
    # at enough tensor nodes for a cross-multiplied rational difference.
    # The metric certificate is then applied only to this bounded net.
    for u in np.linspace(0., 1., 2*degrees[0]+1):
        for v in np.linspace(0., 1., 2*degrees[1]+1):
            uv = (u, v)
            original = np.asarray(chart.Value(*_native_uv(uv, trim)).Coord())
            expected = _value(homogeneous, uv)/_value(weights, uv)[0]
            error = float(np.linalg.norm(original - expected))
            if not math.isfinite(error) or error > _FACE_TOLERANCE*.1:
                raise ValueError(_RECTANGULAR_DOMAIN)
    return chart, poles, weights, trim


def _scalar_product(first, second):
    return _tensor_dot(first[..., None], second[..., None])


def _multiply(*factors):
    value = factors[0]
    for factor in factors[1:]:
        value = _scalar_product(value, factor)
    return value


def _max_norm(net):
    return float(np.linalg.norm(net, axis=2).max())


@dataclass(frozen=True)
class _RationalMetric:
    weighted_residual: np.ndarray
    weight: np.ndarray
    d_residual: tuple[np.ndarray, np.ndarray]
    d_weight: tuple[np.ndarray, np.ndarray]
    dd_residual: tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]
    dd_weight: tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]

    @classmethod
    def from_nets(cls, residual, weight):
        numerator = residual * weight

        def derivatives(net):
            first = tuple(_derivative(net, axis) for axis in (0, 1))
            second = tuple(tuple(_derivative(d, axis) for axis in (0, 1)) for d in first)
            return first, second

        d, dd = derivatives(numerator)
        w, ww = derivatives(weight)
        return cls(numerator, weight, d, w, dd, ww)

    def _value_and_first(self, uv):
        w, = _value(self.weight, uv)
        residual = _value(self.weighted_residual, uv) / w
        weights = np.array([_value(net, uv)[0] for net in self.d_weight])
        partials = np.stack([(_value(net, uv)-residual*wd)/w
                             for net, wd in zip(self.d_residual, weights, strict=True)])
        return residual, partials, w, weights

    def objective(self, uv):
        r, gradient, _, _ = self._value_and_first(uv)
        return .5*float(r@r), gradient@r

    def hessian(self, uv):
        r, d, w, wd = self._value_and_first(uv)
        h = d@d.T
        for i, j in ((0, 0), (0, 1), (1, 1)):
            wd2, = _value(self.dd_weight[i][j], uv)
            value = (_value(self.dd_residual[i][j], uv) - wd2*r - wd[i]*d[j] - wd[j]*d[i]) / w
            h[i, j] += r@value
            h[j, i] = h[i, j]
        return h

    def positivity_margin(self):
        # For residual T/W, multiply the Hessian by W**4. The
        # resulting polynomial must be uniformly positive, not only
        # at sampled UV coordinates or the optimiser's final point.
        t, w = self.weighted_residual, self.weight[..., 0]
        d, wd = self.d_residual, tuple(net[..., 0] for net in self.d_weight)
        squared = _tensor_dot(t, t)
        cross = tuple(_tensor_dot(t, derivative) for derivative in d)
        shape = tuple(4*(n-1)+1 for n in w.shape)
        h = np.empty((*shape, 2, 2))
        largest_term = 1.
        for i, j in ((0, 0), (0, 1), (1, 1)):
            terms = (
                _multiply(w, w, _tensor_dot(d[i], d[j])),
                _multiply(w, w, _tensor_dot(t, self.dd_residual[i][j])),
                -2.*_multiply(w, wd[i], cross[j]),
                -2.*_multiply(w, wd[j], cross[i]),
                -_multiply(w, self.dd_weight[i][j][..., 0], squared),
                3.*_multiply(wd[i], wd[j], squared),
            )
            largest_term = max(largest_term, *(float(np.max(np.abs(term))) for term in terms))
            numerator = sum((_elevate(term, shape) for term in terms), start=np.zeros(shape))
            h[:, :, i, j] = h[:, :, j, i] = numerator
        # Track the largest term before cancellation. A positive
        # denominator lies within the convex hull of its control weights.
        error = 65_536.*np.finfo(float).eps*largest_term
        eigenvalue = float(np.min(np.linalg.eigvalsh(h)))
        if not math.isfinite(eigenvalue) or eigenvalue <= 16.*error:
            raise ValueError(_UNCERTIFIED)
        return (eigenvalue-error)/float(np.max(w))**4

    def speed_bound(self):
        low, high = float(self.weight.min()), float(self.weight.max())
        residual = _max_norm(self.weighted_residual)
        return sum((_max_norm(d)*high + residual*float(np.max(np.abs(dw)))) / low**2
                   for d, dw in zip(self.d_residual, self.d_weight, strict=True))


def _certified_local_foot(source, poles, weights):
    residual = poles - np.asarray(tuple(source), dtype=float)
    scale = max(1., float(np.max(np.abs(residual))))
    metric = _RationalMetric.from_nets(residual/scale, weights)
    try:
        try:
            uv = _minimum(metric, metric.positivity_margin(), scale)
        except (ValueError, RuntimeError, np.linalg.LinAlgError):
            span = float(np.linalg.norm(np.ptp(poles.reshape(-1, 3), axis=0)))
            if span <= _FACE_TOLERANCE or scale > _ISOLATION_REACH*span:
                raise  # The subdivision proof is bounded to local queries.
            from UI.model.rational_bezier_isolated_minimum import certify_isolated_rational_minimum

            uv = certify_isolated_rational_minimum(metric, scale).uv
    except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
        raise ValueError(_UNCERTIFIED) from exc
    return uv, source + cad.Vector(metric._value_and_first(uv)[0]*scale)


def _rational_bezier_foot(source, face, domain):
    if native_datum_source_point(source) is None or max(map(abs, source)) > _LIMIT_MM:
        raise ValueError('Choose a finite standalone point for the Bézier projection.')
    chart, poles, weights, bounds = domain(face)
    uv, evaluated = _certified_local_foot(source, poles, weights)
    native = _native_uv(uv, bounds)
    point = cad.Vector(chart.Value(*native).Coord())
    on_face, measured = (face.distance_to(cad.Vertex(*p)) for p in (point, source))
    if (not all(math.isfinite(value) for value in (on_face, measured)) or on_face > _FACE_TOLERANCE
            or (evaluated-point).length > _FACE_TOLERANCE
            or abs((source-point).length-measured) > _FACE_TOLERANCE):
        raise ValueError(_WITNESS)
    roles = tuple(label for value, low, high in zip(uv, ('u-min', 'v-min'), ('u-max', 'v-max'), strict=True)
                  if (label := low if value == 0. else high if value == 1. else None))
    return BezierPointFoot(point, native, '/'.join(roles) or 'rational-bezier-interior')


def _full_face(face):
    return (*rational_bezier_point_domain(face), _UNIT_BOX)


def closest_rational_bezier_point(source, face):
    return _rational_bezier_foot(source, face, _full_face)


def closest_rectangular_rational_bezier_point(source, face):
    return _rational_bezier_foot(source, face, rectangular_rational_bezier_point_domain)
