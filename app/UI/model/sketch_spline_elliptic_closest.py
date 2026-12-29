"""Orthogonal nearest images of directed splines on finite elliptical material."""
import build123d as cad
import numpy as np

from UI.model.parallel_sweep_native import BezierSpan, _convert_edge
from UI.model.sketch_elliptic_disk_closest import EllipticDisk, MAX_ELLIPTIC_OPENINGS
from UI.model.sketch_intersection_groups import END_TOLERANCE, SectionGroup
from UI.model.sketch_spline_polygon_closest import SPLINE_KINDS, _rational_derivative
from UI.model.variable_ring_loft import bernstein_product


PLANAR_SPLINE_ELLIPTIC_CLOSEST = 'closest_planar_elliptic_spline'
PLANAR_SPLINE_ELLIPTIC_ARCHIVE = 853
ELLIPTIC_SPLINE_WITNESS = 'elliptic_spline_witness'
_MAX_SPANS = 16
_MAX_DEPTH = 32
_MAX_NODES = 1024
_EPS = np.finfo(float).eps
_UNCERTAIN = 'The exact spline projection is too close to an elliptical boundary to certify.'


def _split(values, parameter):
    work = np.array(values, copy=True)
    left, right = [work[0]], [work[-1]]
    while len(work) > 1:
        work = (1. - parameter) * work[:-1] + parameter * work[1:]
        left.append(work[0])
        right.append(work[-1])
    return np.array(left), np.array(right[::-1])


def _strictly_positive(coefficients, margin, crossing):
    """Cover the full interval by positive Bernstein hulls, not samples."""
    levels = np.asarray(coefficients, dtype=float)
    if not np.isfinite(levels).all() or not np.isfinite(margin) or margin <= 0.:
        raise ValueError(_UNCERTAIN)
    stack = [(levels, 0)]
    visited = 0
    while stack:
        values, depth = stack.pop()
        visited += 1
        if min(values[0], values[-1]) < -margin:
            raise ValueError(crossing)
        if min(values[0], values[-1]) <= margin or visited > _MAX_NODES:
            raise ValueError(_UNCERTAIN)
        if float(np.min(values)) > margin:
            continue
        if depth == _MAX_DEPTH:
            raise ValueError(_UNCERTAIN)
        first, second = _split(values, .5)
        stack.extend(((second, depth + 1), (first, depth + 1)))


def _certify_boundary(span, weights, boundary, *, opening):
    local = np.array([boundary.xy(point) for point in span]) / boundary.scales
    uv = local * weights[:, None]
    u2, v2 = (np.array(bernstein_product(axis, axis)) for axis in uv.T)
    w2 = np.array(bernstein_product(weights, weights))
    # Positive weights let us remove the rational denominator without
    # changing sign. Scale the roundoff margin to the original terms,
    # including near-canceling conic coefficients, rather than the result.
    margin = 512. * _EPS * max(1., float(np.max(np.abs(u2) + np.abs(v2) + w2)))
    _strictly_positive(
        u2 + v2 - w2 if opening else w2 - u2 - v2, margin,
        'The orthogonal spline enters an opening.' if opening else
        'The orthogonal spline leaves the outer elliptical rim.',
    )


def _elliptic_source_spans(source, face):
    if (source.geom_type not in SPLINE_KINDS or not source.is_valid
            or source.is_closed or source.length <= END_TOLERANCE):
        raise ValueError('Choose a nondegenerate open native spline for elliptical Closest Point.')
    frame = EllipticDisk.from_face(face, pierced=bool(face.inner_wires()), allow_elliptic=True)
    spans = _convert_edge(source)
    if len(spans) > _MAX_SPANS:
        raise ValueError('The elliptical spline projection supports at most sixteen source spans.')
    first = frame.xy(spans[0].poles[0])
    last = frame.xy(spans[-1].poles[-1])
    travel = last - first
    chord = float(np.linalg.norm(travel))
    if not np.isfinite(chord) or chord <= END_TOLERANCE:
        raise ValueError('The projected spline has no distinct directed endpoints.')
    projected = []
    direction = travel / chord
    for span in spans:
        uv = np.array([frame.xy(point) for point in span.poles])
        weights = np.array(span.weights)
        if (len(weights) > 9 or not np.isfinite(uv).all()
                or np.max(np.abs(uv)) > 1.e5 or np.min(weights) < 1.e-6):
            raise ValueError('Elliptical spline projection needs bounded positive weights and degree at most eight.')
        along = (uv - first) @ direction
        speed = _rational_derivative(along * weights, weights)
        try:
            _strictly_positive(speed, 512. * _EPS * max(1., float(np.max(np.abs(along)))),
                               'The projected spline reverses its directed station.')
        except ValueError as exc:
            raise ValueError('Cannot certify a strictly increasing projected spline station.') from exc
        poles = tuple(frame.point(point) for point in uv)
        _certify_boundary(poles, weights, frame, opening=False)
        projected.append(BezierSpan(poles, span.weights))
    return frame, projected, direction


def elliptic_spline_projection(source, face):
    """Retain directed native Béziers only when every orthogonal foot is material.

    This mode does not construct closest paths clamped to trimming rims.
    The whole projected chain must have a single strictly increasing station;
    this rules out collapses, loops and nonadjacent span intersections.
    """
    frame, spans, _ = _elliptic_source_spans(source, face)
    edges, degrees = [], []
    for span in spans:
        poles = span.poles
        for opening in frame.openings:
            _certify_boundary(poles, np.asarray(span.weights), opening, opening=True)
        edge = span.edge()
        if (not edge.is_valid or edge.length <= END_TOLERANCE
                or (edge.position_at(0.) - poles[0]).length > END_TOLERANCE
                or (edge.position_at(1.) - poles[-1]).length > END_TOLERANCE
                or (edges and (edge.position_at(0.) - edges[-1].position_at(1.)).length > END_TOLERANCE)):
            raise ValueError('The projected spline did not retain a valid connected native chain.')
        edges.append(edge)
        degrees.append(len(span.weights) - 1)
    group = SectionGroup(tuple((f'section:1:{i}', edge) for i, edge in enumerate(edges, 1)),
                         ((False, tuple(edge.geom_type.name for edge in edges)),))
    witness = {'degrees': degrees,
               'openings': ['circle' if opening.major == opening.minor else 'ellipse'
                            for opening in frame.openings]}
    return group, witness


def nearest_spline_on_elliptic_face(source, face):
    return elliptic_spline_projection(source, face)[0]


def valid_elliptic_spline_witness(topology, witness):
    if (len(topology) != 1 or topology[0]['closed'] or not isinstance(witness, dict)
            or set(witness) != {'degrees', 'openings'}):
        return False
    degrees, openings = witness['degrees'], witness['openings']
    return (isinstance(degrees, list) and 1 <= len(degrees) <= _MAX_SPANS
            and all(type(value) is int and 1 <= value <= 8 for value in degrees)
            and topology[0]['types'] == ['BEZIER'] * len(degrees)
            and isinstance(openings, list) and len(openings) <= MAX_ELLIPTIC_OPENINGS
            and all(value in ('circle', 'ellipse') for value in openings))


def is_elliptic_spline_support(face):
    if face.geom_type != cad.GeomType.PLANE:
        return False
    edges = face.outer_wire().edges()
    return len(edges) == 1 and edges[0].geom_type == cad.GeomType.ELLIPSE
