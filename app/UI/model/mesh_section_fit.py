"""Fit editable native curves to an ordered mesh section."""
from dataclasses import dataclass
import math

import numpy as np

from UI.model.document_mesh_cylinder import _fit_circle


@dataclass(frozen=True)
class SectionCurveFit:
    kind: str
    points: tuple
    preview: np.ndarray
    deviation: float
    radius: float | None = None
    knots: tuple[float, ...] = ()


def section_interval(path, first, last, *, alternate=False):
    path = np.asarray(path, dtype=float)
    if path.ndim != 2 or path.shape[1] != 2 or len(path) < 2 or not np.isfinite(path).all():
        raise ValueError('Choose a valid mesh section contour.')
    closed = np.array_equal(path[0], path[-1])
    count = len(path) - int(closed)
    if (type(first) is not int or type(last) is not int or not 0 <= first < count
            or not 0 <= last < count or first == last or not closed and first > last):
        raise ValueError('Choose different interval endpoints in contour order.')
    if type(alternate) is not bool or alternate and not closed:
        raise ValueError('The other side is available only on a closed section contour.')
    if alternate:
        first,last=last,first
    span=path[first:last+1] if first<last else np.vstack((path[first:-1],path[:last+1]))
    return span[::-1] if alternate else span


def _arc_fit(samples, length, eps):
    """Fit the circle center on the endpoints' perpendicular bisector."""
    a, b = samples[0], samples[-1]
    axis = (b - a) / length
    normal = np.array((-axis[1], axis[0]))
    # Normalize around the endpoint midpoint; a far-from-origin contour
    # should fit as well as an equivalent contour near the world origin.
    rel = (samples - a) / length - axis / 2.
    height = rel @ normal
    rhs = np.einsum('ij,ij->i', rel, rel) - .25
    usable = np.flatnonzero(np.abs(height[1:-1]) > max(eps / length, 1.e-9)) + 1
    if not len(usable):
        raise ValueError('Choose three non-collinear points for the arc fit.')
    # An algebraic seed uses every sample, but review actual radial
    # deviation (including the insides of chords) before picking a fit.
    values = height[usable]
    least_squares = float(np.dot(values, rhs[usable]) / (2. * np.dot(values, values)))
    probe = int(usable[np.argmin(np.abs(usable - len(samples) // 2))])
    through_point = float(rhs[probe] / (2. * height[probe]))
    # Do not let an unusually offset middle vertex dictate the result.
    # Retain its exact circle as a candidate, then compare bounded trials
    # between it and the endpoint-constrained all-samples estimate.
    candidates = (least_squares, through_point,
                  *np.linspace(least_squares, through_point, 9)[1:-1])
    step = np.diff(rel, axis=0)
    squared_steps = np.einsum('ij,ij->i', step, step)
    if np.any(squared_steps <= (eps / length) ** 2):
        raise ValueError('The selected contour does not follow one circular arc.')
    best = None
    for offset in candidates:
        if not math.isfinite(offset) or abs(offset) > 1.e8:
            continue
        center = offset * normal
        radial = rel - center
        radii = np.linalg.norm(radial, axis=1)
        radius = math.hypot(.5, offset)
        if np.any(radii <= eps / length):
            continue
        theta = np.unwrap(np.arctan2(radial[:, 1], radial[:, 0]))
        turns = np.diff(theta)
        sweep = theta[-1] - theta[0]
        if (not 1.e-8 < abs(sweep) < math.tau - 1.e-8
                or np.any(turns * np.sign(sweep) <= 1.e-8) or np.any(np.abs(turns) >= math.pi - 1.e-8)):
            continue
        t = np.clip(-np.einsum('ij,ij->i', radial[:-1], step) / squared_steps, 0., 1.)
        minima = np.linalg.norm(radial[:-1] + t[:, None] * step, axis=1)
        error = length * max(float(np.max(np.abs(radii - radius))), float(radius - minima.min()))
        if math.isfinite(error) and (best is None or error < best[0]):
            best = error, center, radius, theta[0], theta[-1]
    if best is None:
        raise ValueError('The selected contour does not follow one circular arc.')
    error, center, radius, start, end = best
    angles = np.linspace(start, end, 97)
    preview = a + length * (axis / 2. + center + radius * np.column_stack((np.cos(angles), np.sin(angles))))
    preview[0], preview[-1] = a, b
    return (a, b, preview[len(preview) // 2]), preview, error


def _closed_circle_fit(path, tolerance):
    samples = np.asarray(path, dtype=float)
    if (samples.ndim != 2 or samples.shape[1] != 2 or not 5 <= len(samples) <= 129
            or not np.isfinite(samples).all() or not np.array_equal(samples[0], samples[-1])):
        raise ValueError('Choose a closed section contour with at least four distinct vertices.')
    eps = max(1.e-10, 64. * np.spacing(max(1., float(np.max(np.abs(samples))))))
    try:
        center, _, _, _ = _fit_circle(samples[:-1])
    except ValueError as exc:
        raise ValueError('The selected contour does not follow one full circle.') from exc

    radial = samples - center
    step = np.diff(radial, axis=0)
    squared_steps = np.einsum('ij,ij->i', step, step)
    radii = np.linalg.norm(radial, axis=1)
    if np.any(radii <= eps) or np.any(squared_steps <= eps * eps):
        raise ValueError('The selected contour does not follow one full circle.')
    angles = np.unwrap(np.arctan2(radial[:, 1], radial[:, 0]))
    turns = np.diff(angles)
    sweep = angles[-1] - angles[0]
    if (not math.isclose(abs(sweep), math.tau, rel_tol=0., abs_tol=1.e-8)
            or np.any(turns * np.sign(sweep) <= 1.e-8) or np.any(np.abs(turns) >= math.pi - 1.e-8)):
        raise ValueError('The selected contour does not follow one full circle.')

    # For the fitted center, all radial deviations lie within the chord
    # extremes. The midpoint between those radii minimizes maximum error.
    t = np.clip(-np.einsum('ij,ij->i', radial[:-1], step) / squared_steps, 0., 1.)
    r_min = float(np.linalg.norm(radial[:-1] + t[:, None] * step, axis=1).min())
    r_max = float(radii.max())
    radius, error = (r_min + r_max) / 2., (r_max - r_min) / 2.
    if not math.isfinite(radius) or r_min <= eps or radius <= eps:
        raise ValueError('The selected contour does not follow one full circle.')
    if error > tolerance + eps:
        raise ValueError('The section fit exceeds the selected tolerance.')
    theta = np.linspace(angles[0], angles[-1], 97)
    preview = center + radius * np.column_stack((np.cos(theta), np.sin(theta)))
    preview[-1] = preview[0]
    return SectionCurveFit('circle', (tuple(map(float, center)),), preview, error, radius)


def fit_mesh_section_curve(path, first, last, kind, tolerance, *, alternate=False):
    if (kind not in ('line', 'arc', 'circle', 'spline') or type(tolerance) not in (int, float)
            or not math.isfinite(tolerance) or not 0 < tolerance <= 1000.):
        raise ValueError('Choose a line, arc, circle or spline and a positive fit tolerance.')
    if type(alternate) is not bool:
        raise ValueError('Choose a valid side of the section contour.')
    if kind == 'circle':
        if alternate:
            raise ValueError('A full circle does not have a second contour interval.')
        return _closed_circle_fit(path,tolerance)
    samples=section_interval(path,first,last,alternate=alternate)
    if kind == 'spline':
        from UI.model.mesh_section_spline import section_spline
        points, knots, preview, deviation = section_spline(samples, tolerance)
        return SectionCurveFit(kind, points, preview, deviation, knots=knots)
    a, b = samples[0], samples[-1]
    eps = max(1.e-10, 64. * np.spacing(max(1., float(np.max(np.abs(samples))))))
    chord = b - a
    length = float(np.linalg.norm(chord))
    if length <= eps:
        raise ValueError('The selected interval has coincident endpoints.')
    if kind == 'line':
        axis = chord / length
        direction = (samples - a) @ axis
        if np.any(np.diff(direction) < -eps) or direction.min() < -eps or direction.max() > length + eps:
            raise ValueError('The selected contour doubles back along the fitted line.')
        normal = (-axis[1], axis[0])
        error = float(np.abs((samples - a) @ normal).max())
        points = (a, b)
        preview = np.asarray(points)
    else:
        if len(samples) < 3:
            raise ValueError('An arc fit needs at least three contour vertices.')
        points, preview, error = _arc_fit(samples, length, eps)
    if not math.isfinite(error) or error > tolerance + eps:
        raise ValueError('The section fit exceeds the selected tolerance.')
    return SectionCurveFit(kind, tuple(tuple(map(float, item)) for item in points), preview, error)


MAX_SECTION_FITS = 24


@dataclass(frozen=True)
class SectionFitRequest:
    contour: int
    first: int
    last: int
    kind: str
    tolerance: float
    alternate: bool=False


@dataclass(frozen=True)
class SectionFitEntry:
    request: SectionFitRequest
    fit: SectionCurveFit


def _fit_edges(path, request):
    if request.kind == 'circle':
        return frozenset(range(len(path) - 1))
    first,last=(request.last,request.first) if request.alternate else (request.first,request.last)
    if first < last:
        return frozenset(range(first, last))
    # A wrapped interval crosses the seam but cannot cover the full loop.
    return frozenset((*range(first, len(path) - 1), *range(last)))


def fit_mesh_section_batch(paths, requests):
    """Fit a bounded set against one section, with no duplicate source edges."""
    requests = tuple(requests)
    if not 1 <= len(requests) <= MAX_SECTION_FITS:
        raise ValueError('Choose between 1 and 24 section fits.')
    covered = {}
    result = []
    for request in requests:
        if (not isinstance(request, SectionFitRequest) or type(request.contour) is not int
                or not 0 <= request.contour < len(paths)):
            raise ValueError('Choose a valid mesh section contour.')
        path = paths[request.contour]
        fit=fit_mesh_section_curve(path,request.first,request.last,request.kind,request.tolerance,
                                   alternate=request.alternate)
        edges = _fit_edges(path, request)
        prior = covered.setdefault(request.contour, set())
        if prior.intersection(edges):
            raise ValueError('Section fits may share endpoints, but not contour edges.')
        prior.update(edges)
        result.append(SectionFitEntry(request, fit))
    return tuple(result)
