"""Exact finite reversing sketch sections with a projective station guide."""
from dataclasses import replace

import build123d as cad
import numpy as np

from UI.model.exact_affine_sketch_section import _MIN_WEIGHT, _TOL, _normal, _read_source
from UI.model.exact_reversing_sketch_section import (
    ReversingSketchBranch, _MAX_BRANCHES, _SPLINES, _driver_spans,
    _retained_pieces, _transverse_cut_events, reversing_sketch_witness,
)
from UI.model.variable_ring_loft import bernstein_product


EXACT_PROJECTIVE_REVERSING_SKETCH_SECTION = 'curtain_sketch_exact_projective_reversing_spline'
EXACT_PROJECTIVE_REVERSING_SKETCH_ARCHIVE = 857
_PROJECTIVE_ERROR = 'The finite guide needs one certified projective common-station span.'


def _certify_linear_fractional_station(guide, axis):
    """Prove the normalized station s = r*u / (1 + (r-1)*u) on the native span."""
    controls = guide.controls
    weights = controls[:, 3]
    width = guide.high - guide.low
    numerator = (controls[:, :3] @ axis - guide.low * weights) / width
    degree = len(controls) - 1
    growth = degree * float(numerator[1] * weights[0] - numerator[0] * weights[1]) / weights[0]**2
    if (not np.isfinite(growth) or not 1./16. <= growth <= 16.
            or abs(growth - 1.) <= 1.e-5 or guide.affine):
        raise ValueError(_PROJECTIVE_ERROR)
    coefficient_denominator = np.asarray(bernstein_product(weights, (1., growth)))
    residual = (np.asarray(bernstein_product(numerator, (1., growth)))
                - np.asarray(bernstein_product(weights, (0., growth))))
    if (not np.isfinite(residual).all() or min(coefficient_denominator) <= 0.
            or np.max(np.abs(residual) / coefficient_denominator) * width > _TOL * .125):
        raise ValueError(_PROJECTIVE_ERROR)
    return growth


def _station_parameterized(guide, axis):
    growth = _certify_linear_fractional_station(guide, axis)
    # Compose u = s / (r*(1-s) + s) into native homogeneous Bernstein
    # controls. A common factor r**degree can be dropped, leaving r**(-i).
    factors = np.power(growth, -np.arange(len(guide.controls), dtype=float))
    transformed = guide.controls * factors[:, None]
    transformed /= np.max(transformed[:, 3])
    weights = transformed[:, 3]
    if not np.isfinite(transformed).all() or min(weights) < _MIN_WEIGHT:
        raise ValueError(_PROJECTIVE_ERROR)
    # Check the new representation with the same absolute station metric,
    # including the small-coefficient end of a strongly weighted native span.
    stations = np.linspace(guide.low, guide.high, 2)
    predicted = np.asarray(bernstein_product(weights, stations))
    actual = np.asarray(bernstein_product(transformed[:, :3] @ axis, (1., 1.)))
    mass = np.asarray(bernstein_product(weights, (1., 1.)))
    if np.max(np.abs(actual - predicted) / mass) > _TOL * .25:
        raise ValueError(_PROJECTIVE_ERROR)
    return replace(guide, controls=transformed, affine=True)


def exact_projective_reversing_sketch_intersection(driver_edge, driver_normal, guide_edge, guide_normal):
    """Compose one non-affine projective guide with one reversing directed span.

    This separate entry point keeps the finite authored guide endpoints as
    the branch owners, with no guessing of coincident or tangential cuts.
    """
    if any(not isinstance(edge, cad.Edge) or edge.geom_type not in _SPLINES
           or edge.is_closed or not edge.is_valid for edge in (driver_edge, guide_edge)):
        raise ValueError('Select two open native sketch splines for the projective section.')
    n1, n2 = _normal(driver_normal), _normal(guide_normal)
    axis = np.cross(n1, n2)
    magnitude = float(np.linalg.norm(axis))
    if magnitude <= .01:
        raise ValueError('The reversing section requires two nonparallel sketch planes.')
    axis /= magnitude
    origin = np.asarray(tuple(driver_edge.position_at(0.)))
    driver, = _driver_spans(driver_edge, origin, n1, axis)
    guides, forward = _read_source(guide_edge, origin, n2, axis)
    if len(guides) != 1:
        raise ValueError(_PROJECTIVE_ERROR)
    guide = _station_parameterized(guides[0], axis)
    events = _transverse_cut_events(driver, axis, guide.low, guide.high, forward)
    branches = tuple(ReversingSketchBranch(edge, start, end)
                     for edge, start, end in _retained_pieces(driver, guide, events, axis, n1, n2, magnitude, origin))
    if not 1 <= len(branches) <= _MAX_BRANCHES:
        raise ValueError('The reversing section needs a bounded finite set of native branches.')
    reversing_sketch_witness(branches)
    return branches
