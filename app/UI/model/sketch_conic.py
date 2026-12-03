"""A conic segment represented by an exact rational quadratic spline."""
import numpy as np


CONIC_KNOTS = (0., 0., 0., 1., 1., 1.)
PARAMETERS = np.linspace(0., 1., 97)[:, None]


def conic_weight(rho):
    if not 0 < rho < 1:
        raise ValueError('Rho must be between 0 and 1.')
    return rho / (1. - rho)


def conic_weight_value(rho, expression=None):
    weight = conic_weight(rho)
    if expression:
        return f'({expression})/(1-({expression}))'
    return weight


def conic_samples(start, vertex, end, rho):
    t = PARAMETERS
    a = (1 - t)**2
    b = 2 * t * (1 - t) * conic_weight(rho)
    c = t**2
    return (a * start + b * vertex + c * end) / (a + b + c)
