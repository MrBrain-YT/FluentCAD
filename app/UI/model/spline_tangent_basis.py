"""Local C2 piecewise-cubic corrections for prescribed interior derivatives."""
from dataclasses import dataclass

import numpy as np
from scipy.interpolate import BSpline, PPoly


@dataclass(frozen=True)
class _DerivativeBasis:
    left: float
    right: float
    knots: tuple
    splines: tuple
    weights: np.ndarray

    def evaluate(self, positions, order=0):
        width = self.right - self.left
        t = (positions - self.left) / width
        valid = (t > 0) & (t < 1)
        values = np.zeros_like(positions, dtype=float)
        values[valid] = sum(coeff * np.nan_to_num(spline(t[valid], nu=order), nan=0.)
                            for spline, coeff in zip(self.splines, self.weights)) / width**order
        return values


def _derivative_basis(a, b, c):
    width = c - a
    middle = (b - a) / width
    # Generate shared subdivision points directly from the authored
    # interval, using identical arithmetic for adjacent active handles.
    l1, l2 = a + .25 * (b - a), a + .5 * (b - a)
    r1, r2 = b + .25 * (c - b), b + .5 * (c - b)
    knots = ((a, l1, b, r2, c), (a, l2, b, r1, c))
    splines = tuple(BSpline.basis_element((np.asarray(row) - a) / width, extrapolate=False)
                    for row in knots)
    matrix = np.asarray([[spline(middle, nu=order) for spline in splines] for order in (0, 1)])
    if not np.isfinite(matrix).all() or np.linalg.cond(matrix) > 1e10:
        raise ValueError('Adjacent fit points are too close to prescribe an interior tangent.')
    # Zero change in position, unit change in derivative with respect to the
    # native sketch parameter (not the normalised parameter of the basis).
    weights = np.linalg.solve(matrix, [0., width])
    # The original a, b and c knots are already in the partition. Use
    # their original bit patterns rather than reconstructing them through
    # normalisation, which can add a duplicate one ULP away.
    return _DerivativeBasis(a, c, (l1, l2, r1, r2), splines, weights)


def _curvature_basis(a, b, c):
    width = c - a
    breaks = (a, *(a + fraction * (b - a) for fraction in (.25, .5, .75)),
              b, *(b + fraction * (c - b) for fraction in (.25, .5, .75)), c)
    normalized = (np.asarray(breaks) - a) / width
    splines = tuple(BSpline.basis_element(normalized[i:i + 5], extrapolate=False)
                    for i in range(len(breaks) - 4))
    middle = (b - a) / width
    matrix = np.asarray([[spline(middle, nu=order) for spline in splines] for order in range(3)])
    if not np.isfinite(matrix).all() or np.linalg.cond(matrix) > 1e10:
        raise ValueError('Adjacent fit points are too close to prescribe an interior curvature.')
    try:
        weights, _, rank, _ = np.linalg.lstsq(matrix, [0., 0., width**2], rcond=1e-10)
    except np.linalg.LinAlgError as error:
        raise ValueError('Could not construct a stable curvature handle.') from error
    if rank != 3:
        raise ValueError('Could not construct a stable curvature handle.')
    return _DerivativeBasis(a, c, breaks[1:-1], splines, weights)


def signed_curvature(first, second, normal=None):
    speed = np.linalg.norm(first)
    if not np.isfinite(speed) or speed <= 1e-8:
        raise ValueError('The selected fit point has no stable tangent.')
    tangent = first / speed
    normal_to_curve = np.asarray((-tangent[1], tangent[0])) if normal is None else np.cross(normal, tangent)
    value = float(np.dot(second, normal_to_curve) / speed**2)
    if not np.isfinite(value):
        raise ValueError('The selected fit point has no stable curvature.')
    return value, normal_to_curve, float(speed)


def curve_with_interior_derivatives(base, targets, curvature_targets=(), *, normal=None):
    """Return a C2 interpolant with selected derivatives, retaining all original fit points.

    The additional polynomial breaks are internal evaluation details and are
    not new authored fit points. At each support boundary the correction and
    its first two derivatives are zero. This also isolates neighboring handles.
    """
    t = base.x
    if not targets and not curvature_targets:
        return base
    edits, breaks, seen = [], set(t), set()
    for index, value in targets:
        if type(index) is not int or not 1 <= index < len(t) - 1:
            raise ValueError('Choose an interior fit point for an interior tangent.')
        if index in seen:
            raise ValueError('Only one tangent handle can be assigned to each fit point.')
        seen.add(index)
        u = t[index]
        requested = np.asarray(value, dtype=float)
        current = base(u, 1)
        if (requested.shape != current.shape or not np.isfinite(requested).all()
                or not 1e-8 < np.linalg.norm(requested) < 1e7):
            raise ValueError('A tangent handle needs a finite, non-zero length.')
        delta = requested - current
        if np.linalg.norm(delta) <= 1e-12:
            continue
        basis = _derivative_basis(*t[index - 1:index + 2])
        breaks.update(basis.knots)
        edits.append((basis, delta))
    seen.clear()
    for index, value in curvature_targets:
        if type(index) is not int or not 1 <= index < len(t) - 1 or index in seen:
            raise ValueError('Choose a distinct interior fit point for each curvature target.')
        if type(value) not in (int, float) or not np.isfinite(value) or abs(value) > 1e4:
            raise ValueError('Use a finite signed curvature between -10000 and 10000 per mm.')
        seen.add(index)
        u = t[index:index + 1]
        first, second = (base(u, order)[0] + sum(basis.evaluate(u, order)[0] * delta for basis, delta in edits)
                         for order in (1, 2))
        current, direction, speed = signed_curvature(first, second, normal)
        if abs(value - current) <= 1e-12:
            continue
        correction = (value - current) * speed**2 * direction
        if not np.isfinite(correction).all():
            raise ValueError('This curvature needs an unsupported change in the fit spline.')
        basis = _curvature_basis(*t[index - 1:index + 2])
        breaks.update(basis.knots)
        edits.append((basis, correction))
    if not edits:
        return base
    return assemble_fit_corrections(base, sorted(breaks), edits)


def assemble_fit_corrections(base, breaks, edits, *, periodic=False):
    """Compose the exact piecewise cubic derivative contributions."""
    knots = np.asarray(breaks, dtype=float)
    if len(knots) < 2 or np.any(np.diff(knots) <= 1.e-12):
        raise ValueError('Fit handle knots cannot be resolved uniquely.')
    starts = knots[:-1]
    mids = (starts + knots[1:]) / 2
    coeffs = []
    for order, scale in ((3, 6), (2, 2), (1, 1), (0, 1)):
        positions = mids if order == 3 else starts
        coefficient = base(positions, order)
        for basis, delta in edits:
            coefficient += basis.evaluate(positions, order)[:, None] * delta
        coeffs.append(coefficient / scale)
    curve = PPoly(np.asarray(coeffs), knots, extrapolate=False)
    _validate_regular(curve)
    if periodic:
        for order in range(3):
            first, last = curve(knots[0], order), curve(knots[-1], order)
            if not np.allclose(first, last, rtol=1.e-10, atol=1.e-8):
                raise ValueError('The periodic fit handle would break native seam continuity.')
        curve.extrapolate = 'periodic'
    return curve


def _validate_regular(curve):
    # A C2 interpolant can still contain a cusp if speed reaches zero.
    # Minimise the squared quadratic derivative over each cubic interval.
    for index, width in enumerate(np.diff(curve.x)):
        coefficients = np.asarray((curve.c[2, index], 2. * width * curve.c[1, index],
                                   3. * width**2 * curve.c[0, index]))
        squared_speed = np.zeros(5)
        for column in coefficients.T:
            product = np.polynomial.polynomial.polymul(column, column)
            squared_speed[:len(product)] += product
        try:
            roots = np.polynomial.polynomial.polyroots(np.polynomial.polynomial.polyder(squared_speed))
        except np.linalg.LinAlgError as error:
            raise ValueError('Could not verify that the edited fit spline is regular.') from error
        locations = [0., 1., *(float(r.real) for r in roots if abs(r.imag) < 1e-8 and 0. < r.real < 1.)]
        speeds = [np.linalg.norm(np.polynomial.polynomial.polyval(t, coefficients)) for t in locations]
        if not all(np.isfinite(speeds)) or min(speeds) <= 1e-8:
            raise ValueError('This edit would create a cusp in the fit spline.')


def cubic_fit_edges(curve, authored_knots):
    """Build one exact OCC edge per authored span, irrespective of internal breaks."""
    from OCP.Standard import Standard_Failure

    try:
        yield from _cubic_fit_edges(curve, authored_knots)
    except Standard_Failure as error:
        raise ValueError('Could not represent the edited fit spline as a smooth CAD curve.') from error


def _cubic_fit_edges(curve, authored_knots):
    import build123d as cad
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.Geom import Geom_BSplineCurve
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
    from OCP.gp import gp_Pnt

    for start, end in zip(authored_knots, authored_knots[1:]):
        if not start < end:
            raise ValueError('Fit spline parameters must increase strictly.')
        breaks = [start, *curve.x[(curve.x > start) & (curve.x < end)], end]
        segments = []
        for a, b in zip(breaks, breaks[1:]):
            p, q = curve(a), curve(b)
            dt = (b - a) / 3.
            controls = (p, p + dt * curve(a, 1), q - dt * curve(b, 1), q)
            segments.extend(controls if not segments else controls[1:])
        if len(breaks) == 2:
            yield cad.Edge.make_bezier(*map(tuple, segments))
            continue
        poles = TColgp_Array1OfPnt(1, len(segments))
        for index, pole in enumerate(segments, 1):
            poles.SetValue(index, gp_Pnt(*map(float, pole)))
        knots = TColStd_Array1OfReal(1, len(breaks))
        multiplicities = TColStd_Array1OfInteger(1, len(breaks))
        for index, knot in enumerate(breaks, 1):
            knots.SetValue(index, float(knot))
            multiplicities.SetValue(index, 4 if index in (1, len(breaks)) else 3)
        exact = Geom_BSplineCurve(poles, knots, multiplicities, 3, False)
        # Polynomial segments were constructed from one C2 curve; express that
        # continuity natively too, so curvature sampling need not split there.
        for index in range(2, len(breaks)):
            if not exact.RemoveKnot(index, 1, 1e-8):
                raise ValueError('Could not represent the fit tangent as one smooth CAD span.')
        yield cad.Edge(BRepBuilderAPI_MakeEdge(exact).Edge())
