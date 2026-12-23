"""Local C2 spline corrections that wrap the authored periodic seam."""
from dataclasses import dataclass
import numpy as np

from UI.model.spline_tangent_basis import _curvature_basis, _derivative_basis, assemble_fit_corrections, signed_curvature


@dataclass(frozen=True)
class _WrappedBasis:
    basis: object
    period: float

    def evaluate(self, positions, order=0):
        return sum(self.basis.evaluate(positions + sign*self.period, order) for sign in (-1., 0., 1.))


def _periodic_breaks(original, additions):
    # Shifted compact-support knots may differ by a few ULPs from the
    # equivalent direct station. Prefer original authored bit values.
    start, end = original[0], original[-1]
    period = end - start
    threshold = 64. * np.finfo(float).eps * max(1., period)
    protected = list(original)
    extra = []
    for knot in sorted(additions):
        canonical = (knot-start) % period + start
        if any(abs(canonical - value) <= threshold for value in protected):
            continue
        if not extra or abs(canonical-extra[-1]) > threshold:
            extra.append(canonical)
    # After wrap, inputs may no longer be sorted. Stable exact anchors
    # are already preserved; coalesce only duplicate internal knots.
    result = []
    for value in sorted((*protected, *extra)):
        if not result or value-result[-1] > threshold:
            result.append(value)
    if not all(value in result for value in protected):
        raise ValueError('Periodic spline handle knots are too close to preserve the authored stations.')
    return result


def curve_with_periodic_tangents(base, targets):
    return curve_with_periodic_derivatives(base, targets)


def curve_with_periodic_derivatives(base, targets=(), curvatures=(), *, normal=None):
    """Fit any named station, including the seam, without moving fit points."""
    values, curvature_values = tuple(targets), tuple(curvatures)
    if not values and not curvature_values:
        return base
    knots = base.x
    period = float(knots[-1] - knots[0])
    if len(knots) < 4 or not np.isfinite(period) or period <= 1.e-9 or base.extrapolate != 'periodic':
        raise ValueError('Choose a native periodic fit spline for this tangent.')
    seen, edits, additions = set(), [], []
    for index, wanted in values:
        if type(index) is not int or not 0 <= index < len(knots) - 1 or index in seen:
            raise ValueError('Choose a distinct authored periodic fit point.')
        seen.add(index)
        reference = base(knots[index], 1)
        vector = np.asarray(wanted, dtype=float)
        if (vector.shape != reference.shape or not np.isfinite(vector).all()
                or not 1.e-8 < np.linalg.norm(vector) < 1.e7):
            raise ValueError('A tangent handle needs a finite, non-zero length.')
        delta = vector - reference
        if np.linalg.norm(delta) <= 1.e-12:
            continue
        lower = knots[index-1] if index else knots[-2] - period
        basis = _derivative_basis(lower, knots[index], knots[index+1])
        additions.extend(basis.knots)
        edits.append((_WrappedBasis(basis, period), delta))
    seen.clear()
    for index, wanted in curvature_values:
        if (type(index) is not int or not 0 <= index < len(knots)-1 or index in seen
                or type(wanted) not in (int, float) or not np.isfinite(wanted) or abs(wanted) > 1.e4):
            raise ValueError('Choose a finite signed curvature at one authored periodic fit point.')
        seen.add(index)
        state = knots[index:index+1]
        first, second = (base(state, order)[0] + sum(basis.evaluate(state, order)[0]*delta for basis, delta in edits)
                         for order in (1,2))
        actual, direction, speed = signed_curvature(first, second, normal)
        if abs(wanted-actual) <= 1.e-12:
            continue
        change = (wanted-actual)*speed**2*direction
        if not np.isfinite(change).all():
            raise ValueError('The periodic curvature needs an unsupported derivative change.')
        lower = knots[index-1] if index else knots[-2]-period
        basis = _curvature_basis(lower, knots[index], knots[index+1])
        additions.extend(basis.knots)
        edits.append((_WrappedBasis(basis, period), change))
    if not edits:
        return base
    return assemble_fit_corrections(base, _periodic_breaks(knots, additions), edits, periodic=True)
