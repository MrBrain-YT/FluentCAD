"""Conservative clearance bounds for finite native Bézier and C1 B-spline paths."""
import math

import build123d as cad
from OCP.Geom import Geom_BezierCurve, Geom_BSplineCurve
from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve
from OCP.Standard import Standard_Failure
from OCP.TColStd import TColStd_Array1OfReal

from UI.model.curve_spans import native_curve


def _derivative(poles):
    order = len(poles) - 1
    return tuple((b - a) * order for a, b in zip(poles, poles[1:]))


def _multiply(vectors, scalars):
    """Bernstein coefficients of a vector polynomial times a scalar one."""
    n, m = len(vectors) - 1, len(scalars) - 1
    vectors = tuple(map(tuple, vectors))
    result = []
    for order in range(n + m + 1):
        denominator = math.comb(n + m, order)
        terms = [(vectors[i], scalars[order - i] * math.comb(n, i) * math.comb(m, order - i) / denominator)
                 for i in range(max(0, order - m), min(n, order) + 1)]
        result.append(cad.Vector(*(math.fsum(vector[j] * scale for vector, scale in terms) for j in range(3))))
    return tuple(result)


def _rational_derivative_hulls(points, weights, axis):
    # For C=N/W with positive W, use C'=Q/W² and C''=R/W³.
    # Center poles before forming Q and R to avoid cancellation after
    # a large world translation. Do not divide any sampled derivatives.
    if any(not math.isfinite(weight) or weight <= 0. for weight in weights):
        raise ValueError('The spline Pipe needs bounded positive native weights.')
    scale = max(weights)
    weights = tuple(weight / scale for weight in weights)
    lower = min(weights)
    if lower < 1.e-5:
        raise ValueError('The Bézier pipe needs bounded positive native weights.')
    numerator = tuple(point * weight for point, weight in zip(points, weights, strict=True))
    weight_rate = _derivative(weights)
    q = tuple(a - b for a, b in zip(_multiply(_derivative(numerator), weights),
                                    _multiply(numerator, weight_rate), strict=True))
    r = tuple(a - 2 * b for a, b in zip(_multiply(_derivative(q), weights),
                                        _multiply(q, weight_rate), strict=True))
    # Coefficient hulls are sufficient: W lies between lower and one on
    # the whole finite curve. Leave room for near-zero cancellation.
    slack = 1.e-12 * max(1., *(point.length for point in points)) * len(points)**2
    projections = tuple(pole.dot(axis) for pole in q)
    if not all(math.isfinite(value) for value in projections):
        raise ValueError('The Bézier pipe needs a regular forward path without a fold.')
    return min(projections) - slack, (max(pole.length for pole in r) + slack) / lower**3



def _pole_data(curve):
    indices = range(1, curve.NbPoles() + 1)
    origin = cad.Vector(curve.Pole(1))
    points = tuple(cad.Vector(curve.Pole(i)) - origin for i in indices)
    weights = tuple(curve.Weight(i) for i in indices) if curve.IsRational() else ()
    return points, weights


def _finite_bezier(edge):
    if edge.geom_type != cad.GeomType.BEZIER or edge.is_closed:
        raise ValueError('The Pipe requires one open native Bézier branch.')
    try:
        curve, first, last = native_curve(edge)
        if (not isinstance(curve, Geom_BezierCurve)
                or not 1 <= curve.Degree() <= 16 or not 0 <= first < last <= 1):
            raise ValueError('The Pipe requires one open native Bézier branch.')
        if first != 0. or last != 1.:
            curve = curve.Copy()
            curve.Segment(first, last)
        return _pole_data(curve)
    except Standard_Failure as exc:
        raise ValueError('Could not inspect the bounded native Bézier path.') from exc


def _derivative_hulls(points, weights, axis):
    if weights:
        return _rational_derivative_hulls(points, weights, axis)
    velocity = _derivative(points)
    progress = tuple(value.dot(axis) for value in velocity)
    if not all(math.isfinite(value) for value in progress):
        raise ValueError('The spline Pipe needs a regular forward path without a fold.')
    return min(progress), max((value.length for value in _derivative(velocity)), default=0.)


def _safe_radius(speed, change):
    if not math.isfinite(speed) or speed <= 1.e-7:
        raise ValueError('The spline Pipe needs a regular forward path without a fold.')
    if not math.isfinite(change):
        raise ValueError('The spline Pipe needs a finite curvature bound.')
    if change == 0.:
        return math.inf
    # Bernstein derivative poles give a whole-domain lower speed m
    # (via chord projection) and an upper acceleration M. If two normal
    # radius-r disks met, their parameter gap d would satisfy m*d <= 2*r.
    # Projection onto the first unit tangent gives separation at least
    # m*d - M*d*d/2, but the normal disk could bridge at most r*M*d/m.
    # Contradiction for r < m*m/(2*M). Leave a roundoff margin as well.
    return .45 * speed * (speed / change)


def certified_bezier_pipe_radius(edge):
    points, weights = _finite_bezier(edge)
    chord = points[-1]
    if not math.isfinite(chord.length) or chord.length <= 1.e-7:
        raise ValueError('The Bézier pipe needs a regular forward path without a fold.')
    return _safe_radius(*_derivative_hulls(points, weights, chord.normalized()))


def _open_periodic_copy(curve, first, last):
    period = curve.Period()
    width = last - first
    if not math.isfinite(period) or period <= 0. or not 1.e-9 < width < period - 1.e-9:
        raise ValueError('A periodic Pipe path needs a strictly open finite trim shorter than one period.')
    # Segment a private native copy for homogeneous Bernstein analysis.
    # The original edge (its topology, poles, period, and direction) is
    # still used for actual path construction and the saved sketch link.
    finite = curve.Copy()
    tolerance = min(1.e-10, width * 1.e-8)
    finite.Segment(first, last, tolerance)
    if (finite.IsPeriodic() or finite.Degree() != curve.Degree() or finite.NbKnots() > 64
            or abs(finite.FirstParameter() - first) > tolerance
            or abs(finite.LastParameter() - last) > tolerance):
        raise ValueError('Could not retain the exact bounded periodic Pipe interval.')
    return finite


def _finite_bspline_arcs(edge):
    if edge.geom_type != cad.GeomType.BSPLINE or edge.is_closed:
        raise ValueError('The Pipe requires one open native C1 B-spline branch.')
    try:
        curve, first, last = native_curve(edge)
        width = last - first
        if (not isinstance(curve, Geom_BSplineCurve) or not 1 <= curve.Degree() <= 16
                or not math.isfinite(width) or width <= 1.e-9 or curve.NbKnots() > 64):
            raise ValueError('The Pipe requires one open native C1 B-spline branch.')
        if curve.IsPeriodic():
            curve = _open_periodic_copy(curve, first, last)
        if any(first < curve.Knot(i) < last and curve.Multiplicity(i) >= curve.Degree()
               for i in range(1, curve.NbKnots() + 1)):
            raise ValueError('The B-spline pipe needs C1 continuity at every interior knot.')
        tolerance = min(1.e-10, width * 1.e-8)
        converter = GeomConvert_BSplineCurveToBezierCurve(curve, first, last, tolerance)
        size = converter.NbArcs()
        if not 1 <= size <= 32:
            raise ValueError('The B-spline pipe supports up to 32 native spans.')
        values = TColStd_Array1OfReal(1, size + 1)
        converter.Knots(values)
        knots = tuple(values)
        if abs(knots[0] - first) > tolerance or abs(knots[-1] - last) > tolerance:
            raise ValueError('Could not retain the finite B-spline parameter interval.')
        arcs = tuple((converter.Arc(i), (b - a) / width)
                     for i, (a, b) in enumerate(zip(knots, knots[1:]), 1))
        if any(not math.isfinite(span) or span <= 1.e-8 for _, span in arcs):
            raise ValueError('The B-spline pipe has an indistinguishable native span.')
        chord = cad.Vector(curve.Value(last)) - cad.Vector(curve.Value(first))
    except Standard_Failure as exc:
        raise ValueError('Could not inspect the bounded native B-spline path.') from exc
    return arcs, chord


def certified_bspline_pipe_radius(edge):
    arcs, chord = _finite_bspline_arcs(edge)
    if not math.isfinite(chord.length) or chord.length <= 1.e-7:
        raise ValueError('The B-spline pipe needs a regular forward path without a fold.')
    axis = chord.normalized()
    speeds, changes = [], []
    for arc, span in arcs:
        points, weights = _pole_data(arc)
        speed, change = _derivative_hulls(points, weights, axis)
        # Each extracted Bézier arc uses [0,1]. Convert its bounds to
        # the same normalized parameter of the original finite path.
        speeds.append(speed / span)
        changes.append(change / span**2)
    # Native C1 knots make the derivative continuous. The worst bound on
    # every open span therefore controls the full interval as well.
    return _safe_radius(min(speeds), max(changes))
