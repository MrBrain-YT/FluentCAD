"""Finite line-section stations for native UV conic and linear spline trims."""
import math

from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.GeomAbs import GeomAbs_Line
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt2d

from UI.model.spline_projection_openings import _native_closed_ellipse, _oriented_uv_polygon, native_opening_wires


EXACT_OPENED_AFFINE_CURTAIN = 'intersection_exact_opened_affine_spline'
EXACT_OPENED_WEIGHTED_CURTAIN = 'intersection_exact_opened_weighted_spline'
EXACT_OPENED_CURTAIN_MODES = (EXACT_OPENED_AFFINE_CURTAIN, EXACT_OPENED_WEIGHTED_CURTAIN)
EXACT_OPENED_CURTAIN_ARCHIVE = 447
_MAX_STATIONS = 33
_MAX_BRANCHES = 16
_AMBIGUOUS = 'The exact section tangentially touches or follows a spline trim opening.'
_UNSUPPORTED = 'Exact section needs native straight or fully conic opening boundaries along the cut.'


def _cross(a, b):
    return a[0]*b[1] - a[1]*b[0]


def _difference(a, b):
    return a[0]-b[0], a[1]-b[1]


def _dot(a, b):
    return math.fsum(x*y for x, y in zip(a, b, strict=True))


def _position(base, direction, time):
    return tuple(x + time*y for x, y in zip(base, direction, strict=True))


def _ellipse_roots(ellipse, p, q, lo, hi, eps):
    def normalize(point, vector=False):
        delta = point if vector else _difference(point, ellipse.center)
        return tuple(_dot(delta, axis)/radius for axis, radius in zip(ellipse.axes, ellipse.radii, strict=True))

    x, v = normalize(p), normalize(q, vector=True)
    square = _dot(v, v)
    if not math.isfinite(square) or square <= 1.e-14:
        raise ValueError(_AMBIGUOUS)
    center = -_dot(x, v)/square
    distance = _cross(x, v)/math.sqrt(square)
    left = 1. - distance**2
    geometric_margin = 4.*ellipse.padding/min(ellipse.radii)
    if left < -geometric_margin:
        return ()
    if left <= geometric_margin:
        if lo-eps <= center <= hi+eps:
            raise ValueError(_AMBIGUOUS)
        return ()
    half = math.sqrt(left/square)
    return tuple(t for t in (center-half, center+half) if lo-eps <= t <= hi+eps)


def _line_roots(polygon, p, q, lo, hi, padding, eps):
    qnorm = math.hypot(*q)
    square = qnorm*qnorm
    results = []
    for a, b in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
        s = _difference(b, a)
        u = _difference(a, p)
        denom = _cross(q, s)
        if abs(denom) <= 1.e-12*qnorm*math.hypot(*s):
            if abs(_cross(u, q)) <= padding*qnorm:
                interval = sorted((_dot(u, q)/square, _dot(_difference(b, p), q)/square))
                if min(interval[1], hi)+eps >= max(interval[0], lo):
                    raise ValueError(_AMBIGUOUS)
            continue
        t = _cross(u, s)/denom
        if not lo-eps <= t <= hi+eps:
            continue
        fraction = _cross(u, q)/denom
        near = padding/math.hypot(*s)
        if -near <= fraction <= near or 1.-near <= fraction <= 1.+near:
            # Sides at a vertex share an event but may touch or cross;
            # decline the ambiguous feature instead of inventing a branch.
            raise ValueError(_AMBIGUOUS)
        if near < fraction < 1.-near:
            results.append(t)
    return tuple(results)


def cut_opened_chart_intervals(face, support, p, q, lo, hi):
    """Classify cells between all algebraically bounded trim crossings.

    The classifier only decides material parity between consecutive
    crossings. It is not a sampler used to find curve branches.
    """
    direction = _difference(q, p)
    length = math.hypot(*direction)
    if not math.isfinite(length) or length <= 1.e-10:
        raise ValueError(_AMBIGUOUS)
    active_ends = (_position(p, direction, lo), _position(p, direction, hi))
    cuts = [lo, hi]
    padding, wires = native_opening_wires(face, support)
    eps = max(1.e-10, padding/length)
    for bounds, curves in wires:
        if bounds.separates(active_ends):
            continue
        ellipse = _native_closed_ellipse(curves[0], bounds, padding) if len(curves) == 1 else None
        if ellipse is not None:
            events = _ellipse_roots(ellipse, p, direction, lo, hi, eps)
        elif 3 <= len(curves) <= 16 and all(curve.GetType() == GeomAbs_Line for curve in curves):
            polygon = _oriented_uv_polygon(curves, padding*.125)
            if polygon is None:
                raise ValueError(_UNSUPPORTED)
            events = _line_roots(polygon, p, direction, lo, hi, padding, eps)
        else:
            raise ValueError(_UNSUPPORTED)
        for t in events:
            if abs(t-lo) <= eps or abs(t-hi) <= eps:
                raise ValueError(_AMBIGUOUS)
            cuts.append(t)
        if len(cuts) > _MAX_STATIONS:
            raise ValueError('The exact spline section crosses too many trim boundaries.')
    cuts.sort()
    result = []
    for a, b in zip(cuts[:-1], cuts[1:], strict=True):
        if b-a <= 4.*eps:
            raise ValueError(_AMBIGUOUS)
        point = gp_Pnt2d(*_position(p, direction, (a+b)*.5))
        side = BRepClass_FaceClassifier(face.wrapped, point, padding).State()
        if side == TopAbs_IN:
            result.append((a, b))
        elif side != TopAbs_OUT:
            raise ValueError(_AMBIGUOUS)
    if not 1 <= len(result) <= _MAX_BRANCHES:
        raise ValueError('The exact section needs one to sixteen finite material branches.')
    return tuple(result)
