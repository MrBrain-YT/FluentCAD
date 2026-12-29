"""Exact reversing section with multiple original weighted guide stations."""
from dataclasses import dataclass

import build123d as cad
import numpy as np

from UI.model.exact_affine_sketch_section import _normal, _read_source
from UI.model.exact_paired_reversing_sketch_section import (
    _paired_branches, paired_reversing_sketch_witness, valid_paired_reversing_sketch_roles,
)
from UI.model.exact_projective_reversing_sketch_section import _station_parameterized
from UI.model.exact_reversing_sketch_section import _driver_spans, _SPLINES


GUIDE_STATION_LAWS = 'guide_station_laws'
_LAW_ERROR = 'The weighted guide needs two to eight native spans and at least one certified projective station.'


@dataclass(frozen=True)
class WeightedGuideSection:
    branches: tuple
    guide_laws: tuple[str, ...]
    aligned_knots: bool = False

    def witness(self):
        roles, topology = paired_reversing_sketch_witness(self.branches, aligned_knots=self.aligned_knots)
        if not valid_piecewise_projective_witness(roles, topology, list(self.guide_laws),
                                                  aligned_knots=self.aligned_knots):
            raise ValueError(_LAW_ERROR)
        return roles, topology, list(self.guide_laws)


def _guide_station_controls(guides, forward, axis):
    if not 2 <= len(guides) <= 8 or all(span.affine for span in guides):
        raise ValueError(_LAW_ERROR)
    converted = []
    source_laws = []
    for span in guides:
        if span.affine:
            converted.append(span)
            source_laws.append('affine')
        else:
            # The certification normalizes this span in its own original
            # station interval. End stations and physical knot ownership do
            # not change even if native parameter speed changes on either side.
            converted.append(_station_parameterized(span, axis))
            source_laws.append('projective')
    if not forward:
        source_laws.reverse()
    return tuple(converted), tuple(source_laws)


def exact_piecewise_projective_sketch_intersection(driver, driver_normal, guide, guide_normal, *, aligned_knots=False):
    """Retain the physical knots and, when explicit, a certified simultaneous crossing."""
    if type(aligned_knots) is not bool:
        raise ValueError('Choose whether the weighted guide must share an authored knot.')
    if any(not isinstance(edge, cad.Edge) or not edge.is_valid or edge.is_closed
           or edge.geom_type not in _SPLINES for edge in (driver, guide)):
        raise ValueError('Select two open native sketch splines for the projective section.')
    n1, n2 = _normal(driver_normal), _normal(guide_normal)
    axis = np.cross(n1, n2)
    magnitude = float(np.linalg.norm(axis))
    if magnitude <= .01:
        raise ValueError('The reversing section requires two nonparallel sketch planes.')
    axis /= magnitude
    origin = np.asarray(tuple(driver.position_at(0.)))
    sources = _driver_spans(driver, origin, n1, axis, multiple=None)
    raw, forward = _read_source(guide, origin, n2, axis)
    normalized, laws = _guide_station_controls(raw, forward, axis)
    branches = _paired_branches(sources, normalized, forward, axis, n1, n2, magnitude, origin,
                                aligned_knots=aligned_knots)
    section = WeightedGuideSection(branches, laws, aligned_knots)
    section.witness()
    return section


def valid_piecewise_projective_witness(roles, topology, guide_laws, *, aligned_knots=False):
    """A branch path names original span pairs; the law vector pins every donor."""
    if (not isinstance(guide_laws, list) or not 2 <= len(guide_laws) <= 8
            or any(law not in ('affine', 'projective') for law in guide_laws)
            or 'projective' not in guide_laws
            or not valid_paired_reversing_sketch_roles(roles, topology, aligned_knots=aligned_knots)):
        return False
    return all(role.endswith(f'.{len(guide_laws)}') for role in roles)
