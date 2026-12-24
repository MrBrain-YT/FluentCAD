"""One checked crossing of a finite conic and a native spatial spline edge."""

import math

import build123d as cad
import numpy as np

from scipy.optimize import brentq
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.spline_edge_plane_point import SPLINE_POINT_EDGES, _canonical_spline_hits, _point_on_span
from UI.model.sweep_curved_rail import _casteljau, _split_controls
from UI.model.variable_ring_loft import bernstein_product


POINT_CONIC_SPLINE = 'point_native_conic_spline'
CONIC_SPLINE_POINT_ARCHIVE = 601
_CONICS = frozenset((cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE))
_UNSTABLE = 'The selected conic and spline have an overlapping or uncertain contact.'
_DEGREE = 8
_MAX_SPANS = 24


def _quadratic_numerator(u, v, weights):
    # For rational P = (U/W,V/W), support membership is
    # U² + V² − W² = 0. Keep the true native positive denominator
    # and multiply Bernstein polynomials, never fit sampled points.
    return (np.asarray(bernstein_product(u * weights, u * weights))
            + bernstein_product(v * weights, v * weights)
            - bernstein_product(weights, weights))


def _transverse_roots(numerator, uncertainty):
    """Isolate only certified transverse roots; never merge close stations."""
    magnitude = float(np.max(np.abs(numerator)))
    if not math.isfinite(magnitude) or magnitude <= uncertainty:
        raise ValueError(_UNSTABLE)
    degree = len(numerator) - 1
    stack = [(0., 1., numerator, 0)]
    visited = 0
    while stack:
        lo, hi, controls, depth = stack.pop()
        visited += 1
        if visited > 2048:
            raise ValueError(_UNSTABLE)
        # Bernstein's convex hull excludes a zero over the entire interval.
        if np.min(controls) > uncertainty or np.max(controls) < -uncertainty:
            continue
        derivative = degree * np.diff(controls)
        threshold = max(uncertainty * 8., magnitude * (hi - lo) * 3.e-9)
        if np.min(derivative) > threshold or np.max(derivative) < -threshold:
            # The derivative hull has a single nonzero sign: one crossing
            # with opposing certified endpoints, or none with equal signs.
            a, b = controls[0], controls[-1]
            if abs(a) <= uncertainty:
                if lo != 0. or abs(b) <= uncertainty:
                    raise ValueError(_UNSTABLE)
                yield 0.
            elif abs(b) <= uncertainty:
                if hi != 1.:
                    raise ValueError(_UNSTABLE)
                yield 1.
            elif (a < 0.) != (b < 0.):
                delta = brentq(lambda t: float(_casteljau(controls, t)), 0., 1., xtol=5.e-15)
                station = lo + (hi - lo) * delta
                if not lo < station < hi or abs(_casteljau(numerator, station)) > uncertainty:
                    raise ValueError(_UNSTABLE)
                yield station
            continue
        if depth >= 27:
            raise ValueError(_UNSTABLE)
        # Never partition on an uncertain zero. Sample only to choose a
        # numerically safe partition, not to determine how many roots exist.
        station = max((.5, 1. / 3., 2. / 3.), key=lambda t: abs(_casteljau(controls, t)))
        left, right = _split_controls(controls, station)
        if abs(left[-1]) <= uncertainty * 4.:
            raise ValueError(_UNSTABLE)
        middle = lo + (hi - lo) * station
        stack.extend(((middle, hi, right, depth + 1), (lo, middle, left, depth + 1)))


def _within_conic_trim(angle, lo, hi):
    # Native traversal may be reversed and its unwrapped trim may cross 2π.
    tolerance = max(2.e-10, 32. * math.ulp(max(abs(lo), abs(hi))))
    return (math.ceil((lo - angle - tolerance) / math.tau)
            <= math.floor((hi - angle + tolerance) / math.tau))


def _span_stations(relative, xy, weights, normal, tolerance):
    heights = np.array([vector.dot(normal) for vector in relative])
    if not np.isfinite(heights).all():
        raise ValueError(_UNSTABLE)
    if np.max(np.abs(heights)) <= tolerance:
        u, v = xy.T
        numerator = _quadratic_numerator(u, v, weights)
        # Work in the natural round-curve coordinates, with a roundoff
        # allowance for the real control polygon rather than fitted samples.
        uncertainty = max(8.e-13, 64. * math.ulp(max(1., float(np.max(np.abs(xy))) ** 2)))
        return True, _transverse_roots(numerator, uncertainty)
    # A noncoplanar span can hit the actual conic only where it crosses
    # the conic plane. Positivity of W means this is a linear Bernstein
    # numerator in homogeneous space. No surface or curve extrapolation.
    if min(heights) > tolerance or max(heights) < -tolerance:
        return False, ()
    heights *= weights
    uncertainty = max(tolerance * float(min(weights)), 64. * math.ulp(float(np.max(np.abs(heights)))))
    return False, _transverse_roots(heights, uncertainty)


def _spline_crossings(spans, center, x, y, normal, major, minor, interval, tolerance):
    radial_tolerance = tolerance / minor
    for index, span in enumerate(spans):
        relative = tuple(point - center for point in span.poles)
        xy = np.array([(vector.dot(x) / major, vector.dot(y) / minor) for vector in relative])
        weights = np.asarray(span.weights)
        if (not np.isfinite(xy).all() or np.max(np.abs(xy)) > 1.e4
                or len(weights) > _DEGREE + 1 or min(weights) < 1.e-3):
            raise ValueError('The selected spline exceeds the conic intersection bounds.')
        coplanar, stations = _span_stations(relative, xy, weights, normal, tolerance)
        for t in stations:
            point = _point_on_span(span, t)
            offset = point - center
            px, py = offset.dot(x) / major, offset.dot(y) / minor
            if abs(offset.dot(normal)) > tolerance:
                raise ValueError(_UNSTABLE)
            radial = abs(math.hypot(px, py) - 1.)
            if not coplanar and radial > 16. * radial_tolerance:
                continue  # A genuine plane crossing, not a conic crossing.
            if radial > 8. * radial_tolerance:
                raise ValueError(_UNSTABLE)
            if _within_conic_trim(math.atan2(py, px), *interval):
                yield index, t, point

def point_through_conic_and_native_spline(first, second):
    from UI.model.construction_geometry import _conic_curve_and_frame

    if isinstance(first, cad.Edge) and first.geom_type in SPLINE_POINT_EDGES:
        first, second = second, first
    if (not isinstance(first, cad.Edge) or first.geom_type not in _CONICS or not first.is_valid
            or not isinstance(second, cad.Edge) or second.geom_type not in SPLINE_POINT_EDGES or not second.is_valid):
        raise ValueError('Select one circular or elliptical edge and one finite Bézier or B-spline edge.')
    try:
        spans = _convert_edge(second)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('Could not retain the selected finite native spline edge.') from exc
    if len(spans) > _MAX_SPANS:
        raise ValueError('The selected spline exceeds the conic intersection bounds.')
    curve, frame, major, minor = _conic_curve_and_frame(first)
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    if (not all(math.isfinite(value) for value in (lo, hi, major, minor)) or abs(lo) > 1.e4 or abs(hi) > 1.e4
            or not 1.e-10 < hi - lo <= math.tau + 1.e-8 or not 1.e-7 < minor <= major):
        raise ValueError('The selected conic edge has no stable parameter range.')
    center = cad.Vector(frame.Location().Coord())
    x, y, normal = (cad.Vector(direction.Coord()) for direction in
                    (frame.XDirection(), frame.YDirection(), frame.Direction()))
    extent = max(abs(value) for point in (center, *(pole for span in spans for pole in span.poles)) for value in point)
    tolerance = max(1.e-9, 48. * math.ulp(max(extent, major)))
    if not math.isfinite(tolerance) or tolerance / minor > 1.e-6:
        raise ValueError('The selected spline exceeds the conic intersection bounds.')
    crossings = _spline_crossings(spans, center, x, y, normal, major, minor, (lo, hi), tolerance)
    hits = _canonical_spline_hits(second, len(spans), crossings, tolerance)
    if not hits:
        raise ValueError('The selected conic and spline do not meet on their finite edges.')
    if len(hits) != 1:
        raise ValueError('The selected conic and spline meet at more than one station.')
    point = hits[0][2]
    vertex = cad.Vertex(point)
    if max(first.distance_to(vertex), second.distance_to(vertex)) > max(1.e-7, 2. * tolerance):
        raise ValueError('Could not verify the intersection on both selected finite edges.')
    return point
