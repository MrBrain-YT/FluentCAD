"""Unique native closest paths for splines wholly over one circular opening."""
from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup
from UI.model.sketch_spline_elliptic_circular_rim import _angular_interval, _circle_level, _directed_circle_piece
from UI.model.sketch_spline_elliptic_closest import (
    _MAX_SPANS, _elliptic_source_spans, _strictly_positive, valid_elliptic_spline_witness,
)


PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_CLOSEST = 'closest_planar_elliptic_spline_inside_rim'
PLANAR_SPLINE_ELLIPTIC_INSIDE_RIM_ARCHIVE = 863
_INSIDE_ERROR = 'The complete spline must stay strictly over one circular opening.'
_DIRECTION_ERROR = 'The closest rim path must have one increasing directed station.'


def _inside_circle(frame, spans):
    match = None
    for number, rim in enumerate(frame.openings, 1):
        if rim.major != rim.minor:
            continue
        levels = [_circle_level(span, rim) for span in spans]
        try:
            for _, _, level, margin in levels:
                _strictly_positive(-level, margin, _INSIDE_ERROR)
        except ValueError:
            continue
        if match is not None:
            raise ValueError(_INSIDE_ERROR)
        match = number, rim, levels
    if match is None:
        raise ValueError(_INSIDE_ERROR)
    return match


def _interior_arcs(levels, rim, direction):
    edges = []
    sense = None
    for controls, weights, _, margin in levels:
        # Unique nearest feet on the circular boundary are radial. Certify
        # that the ray moves strictly one way inside a common open half-
        # plane. Same orientation on successive native spans plus the shared
        # endpoints rules out folded, repeated or overlapping rim arcs.
        try:
            a, b, sign = _angular_interval(controls, weights, direction, rim, 0., 1., margin)
            physical = _directed_circle_piece(rim, a, b, sign)
        except ValueError as exc:
            raise ValueError(_DIRECTION_ERROR) from exc
        if (sense is not None and sign != sense or not physical.is_valid
                or physical.length <= END_TOLERANCE
                or (physical.position_at(1.) - physical.position_at(0.)).dot(direction) <= END_TOLERANCE
                or edges and (edges[-1].position_at(1.) - physical.position_at(0.)).length > END_TOLERANCE):
            raise ValueError(_DIRECTION_ERROR)
        sense = sign
        edges.append(physical)
    return edges, int(sense)


def elliptic_spline_inside_rim_projection(source, face):
    """Keep one exact circular arc for each original directed native span.

    Outside material, the nearest points are constrained to the trimming
    rim. For an interior point of a circular hole its unique radial foot
    minimizes planar Euclidean distance. Its spatial height contributes
    the same squared term for all points of the face and cannot change
    that minimizer. An elliptical opening is intentionally not accepted.
    """
    frame, spans, travel = _elliptic_source_spans(source, face)
    opening, rim, levels = _inside_circle(frame, spans)
    direction = frame.axes.x * float(travel[0]) + frame.axes.y * float(travel[1])
    edges, sense = _interior_arcs(levels, rim, direction)
    group = SectionGroup(tuple((f'section:1:{index}', edge) for index, edge in enumerate(edges, 1)),
                         ((False, tuple(edge.geom_type.name for edge in edges)),))
    witness = {'degrees': [len(span.weights) - 1 for span in spans],
               'openings': ['circle' if item.major == item.minor else 'ellipse' for item in frame.openings],
               'opening': opening, 'sense': sense}
    return group, [f'opening:{opening}'] * len(edges), witness


def valid_elliptic_spline_inside_rim_witness(topology, witness, roles):
    if (not isinstance(topology, list) or len(topology) != 1
            or not isinstance(topology[0], dict) or set(topology[0]) != {'closed', 'types'}
            or topology[0]['closed'] is not False
            or not isinstance(witness, dict) or set(witness) != {'degrees', 'openings', 'opening', 'sense'}):
        return False
    degrees, openings, opening, sense = (witness[key] for key in ('degrees', 'openings', 'opening', 'sense'))
    return (isinstance(degrees, list) and 1 <= len(degrees) <= _MAX_SPANS and isinstance(openings, list)
            and type(opening) is int and 1 <= opening <= len(openings) and openings[opening - 1] == 'circle'
            and type(sense) is int and sense in (-1, 1)
            and valid_elliptic_spline_witness([{'closed': False, 'types': ['BEZIER'] * len(degrees)}],
                                              {'degrees': degrees, 'openings': openings})
            and topology[0]['types'] == ['CIRCLE'] * len(degrees)
            and roles == [f'opening:{opening}'] * len(degrees))
