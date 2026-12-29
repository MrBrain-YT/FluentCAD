"""One exact rim-to-material transition at an authored spline endpoint."""
import numpy as np

from UI.model.sketch_intersection_groups import END_TOLERANCE, MAX_SECTION_EDGES, SectionGroup
from UI.model.sketch_spline_elliptic_circular_rim import _directed_circle_piece, _trim
from UI.model.sketch_spline_elliptic_closest import _certify_boundary, _elliptic_source_spans, valid_elliptic_spline_witness
from UI.model.sketch_spline_elliptic_knot_rim import _half_crossing


PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_CLOSEST = 'closest_planar_elliptic_spline_endpoint_rim'
PLANAR_SPLINE_ELLIPTIC_ENDPOINT_RIM_ARCHIVE = 864
_ENDPOINT_ERROR = 'Could not certify a single circular opening at one spline endpoint.'


def _endpoint_crossings(frame, spans, direction, *, error):
    for index, rim in enumerate(frame.openings, 1):
        for number, span in enumerate(spans, 1):
            if rim.major != rim.minor:
                _certify_boundary(span.poles, np.asarray(span.weights), rim, opening=True)
                continue
            try:
                cut = _half_crossing(span, rim, index, number, direction)
            except ValueError as exc:
                raise ValueError(error) from exc
            if cut is not None:
                if cut.entering and number != len(spans) or not cut.entering and number != 1:
                    raise ValueError(error)
                yield cut


def _endpoint_cut(frame, spans, direction):
    crossing = None
    for cut in _endpoint_crossings(frame, spans, direction, error=_ENDPOINT_ERROR):
        if crossing is not None:
            raise ValueError(_ENDPOINT_ERROR)
        crossing = cut
    if crossing is None:
        raise ValueError(_ENDPOINT_ERROR)
    return crossing


def _endpoint_group(pieces, direction, error):
    if (any(not piece.is_valid or piece.length <= END_TOLERANCE
            or (piece.position_at(1.) - piece.position_at(0.)).dot(direction) <= END_TOLERANCE
            for piece in pieces)
            or any((a.position_at(1.) - b.position_at(0.)).length > END_TOLERANCE
                   for a,b in zip(pieces,pieces[1:]))):
        raise ValueError(error)
    return SectionGroup(tuple((f'section:1:{index}', edge) for index,edge in enumerate(pieces,1)),
                        ((False, tuple(edge.geom_type.name for edge in pieces)),))


def elliptic_spline_endpoint_rim_projection(source, face):
    """Only the first or last span may cross the circular trim once.

    Replace the portion over the void by its certified radial arc. The
    portion over material stays an exact parameter slice of the projected
    native span; all other spans and holes must certify clear independently.
    A case spanning an interior knot over the void needs a different witness.
    """
    frame, spans, travel = _elliptic_source_spans(source, face)
    if len(spans) >= MAX_SECTION_EDGES:
        raise ValueError('The endpoint rim needs one available native section edge.')
    direction = frame.axes.x * float(travel[0]) + frame.axes.y * float(travel[1])
    cut = _endpoint_cut(frame, spans, direction)
    rim = frame.openings[cut.opening - 1]
    arc = _directed_circle_piece(rim, cut.start, cut.end, cut.sense)
    if cut.entering:
        pieces = [*(span.edge() for span in spans[:-1]), _trim(spans[-1], 0., cut.station), arc]
    else:
        pieces = [arc, _trim(spans[0], cut.station, 1.), *(span.edge() for span in spans[1:])]
    group = _endpoint_group(pieces, direction, _ENDPOINT_ERROR)
    labels = ['projected'] * len(pieces)
    labels[-1 if cut.entering else 0] = f'opening:{cut.opening}'
    witness = {'degrees': [len(span.weights) - 1 for span in spans],
               'openings': ['circle' if item.major == item.minor else 'ellipse' for item in frame.openings],
               'opening': cut.opening, 'endpoint': 'end' if cut.entering else 'start', 'sense': int(cut.sense)}
    return group, labels, witness


def valid_elliptic_spline_endpoint_rim_witness(topology, witness, roles):
    if (not isinstance(topology,list) or len(topology) != 1
            or not isinstance(topology[0],dict) or set(topology[0]) != {'closed','types'}
            or topology[0]['closed'] is not False
            or not isinstance(witness,dict) or set(witness) != {'degrees','openings','opening','endpoint','sense'}):
        return False
    degrees,openings,opening,endpoint,sense=(witness[key] for key in ('degrees','openings','opening','endpoint','sense'))
    if (not isinstance(degrees,list) or not 1 <= len(degrees) < MAX_SECTION_EDGES
            or not isinstance(openings,list) or type(opening) is not int or not 1 <= opening <= len(openings)
            or openings[opening-1] != 'circle' or endpoint not in ('start','end')
            or type(sense) is not int or sense not in (-1,1)
            or not valid_elliptic_spline_witness([{'closed':False,'types':['BEZIER'] * len(degrees)}],
                                                {'degrees':degrees,'openings':openings})):
        return False
    native = ['BEZIER'] * (len(degrees)+1)
    expected = ['projected'] * len(native)
    position = 0 if endpoint == 'start' else -1
    native[position],expected[position]='CIRCLE',f'opening:{opening}'
    return topology[0]['types'] == native and roles == expected
