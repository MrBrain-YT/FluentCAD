"""Fixed diagonal contraction witness for normalized Form cage maps."""
import math

import numpy as np


METRIC_CEILING = 16.
_SOLVER_TARGET = .84
_ROUNDING_SLACK = 1.e-10
_METRIC_UNAVAILABLE = 'No positive weighted cage metric was certified for this proposal.'


def validated_cage_metric(values, dimension):
    if (not isinstance(values, (list, tuple)) or len(values) != dimension
            or any(type(value) not in (int, float) or not 1. <= value <= METRIC_CEILING for value in values)
            or min(values) != 1.):
        raise ValueError('The weighted cage metric must have positive normalized weights.')
    return tuple(map(float, values))


def weighted_derivative_bounds(envelope, metric):
    """Bound each normalized derivative row in a fixed weighted infinity norm."""
    return tuple(math.fsum(float(term)*target/current for term,target in zip(row,metric,strict=True))
                 + _ROUNDING_SLACK for row,current in zip(envelope,metric,strict=True))


def propose_cage_metric(envelope):
    matrix = np.asarray(envelope, dtype=float)
    if (matrix.shape not in ((2,2),(3,3)) or not np.all(np.isfinite(matrix))
            or float(matrix.min()) < 0.):
        raise ValueError(_METRIC_UNAVAILABLE)
    n = matrix.shape[0]
    try:
        witness = np.linalg.solve(np.eye(n)-matrix/_SOLVER_TARGET,np.ones(n))
    except np.linalg.LinAlgError as error:
        raise ValueError(_METRIC_UNAVAILABLE) from error
    if not np.all(np.isfinite(witness)) or float(witness.min()) <= 0.:
        raise ValueError(_METRIC_UNAVAILABLE)
    witness /= witness.min()
    if float(witness.max()) > METRIC_CEILING:
        raise ValueError(_METRIC_UNAVAILABLE)
    return validated_cage_metric(witness.tolist(),n)
