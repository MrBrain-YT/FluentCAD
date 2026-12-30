"""Directed closest-point paths with circular rims at both source ends."""

import numpy as np
from UI.model.sketch_intersection_groups import END_TOLERANCE, MAX_SECTION_EDGES
from UI.model.sketch_spline_elliptic_circular_rim import (
    _angular_interval, _circle_level, _crossings, _directed_circle_piece,
)
from UI.model.sketch_spline_elliptic_closest import (
    _certify_boundary, _elliptic_source_spans, valid_elliptic_spline_witness,
)
from UI.model.sketch_spline_elliptic_endpoint_rim import _endpoint_crossings, _endpoint_group
from UI.model.sketch_spline_elliptic_knot_rim import _Crossing
from UI.model.sketch_spline_elliptic_multi_rim import _Station, _clear_sections


PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST = 'closest_planar_elliptic_spline_two_endpoint_rims'
PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE = 865
PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_CLOSEST = 'closest_planar_elliptic_spline_shared_endpoint_rim'
PLANAR_SPLINE_ELLIPTIC_SHARED_ENDPOINT_RIM_ARCHIVE = 869
_TWO_ENDPOINT_ERROR = 'The two spline endpoints need different circular openings with material between them.'


_SHARED_ENDPOINT_ERROR = 'The spline must exit and reenter one circular opening with strictly clear material between the terminal arcs.'


def _single_span_shared_cuts(frame, span, direction, error):
    """Certify two simple roots around one strict positive radial maximum."""
    pair = None
    for index, rim in enumerate(frame.openings, 1):
        try:
            _certify_boundary(span.poles, np.asarray(span.weights), rim, opening=True)
        except ValueError as exc:
            if pair is not None or rim.major != rim.minor:
                raise ValueError(error) from exc
        else:
            continue
        try:
            controls, weights, level, margin = _circle_level(span, rim)
            # Negative level makes the clear material between the two roots
            # the strict minimum of a convex homogeneous polynomial.
            lo, hi = _crossings(-level, margin)
            first, exit_point, first_sense = _angular_interval(controls, weights, direction, rim, 0., lo, margin)
            entry_point, last, last_sense = _angular_interval(controls, weights, direction, rim, hi, 1., margin)
            if any(abs(np.linalg.norm(point) - 1.) * rim.major > END_TOLERANCE
                   for point in (exit_point, entry_point)):
                raise ValueError(error)
            pair = (_Crossing(1, index, False, lo, first, exit_point, first_sense),
                    _Crossing(1, index, True, hi, entry_point, last, last_sense))
        except ValueError as exc:
            raise ValueError(error) from exc
    if pair is None:
        raise ValueError(error)
    return pair


def _paired_cuts(frame, spans, direction, *, shared_opening, error):
    if shared_opening and len(spans) == 1:
        return _single_span_shared_cuts(frame, spans[0], direction, error)
    endpoints = {}
    for cut in _endpoint_crossings(frame, spans, direction, error=error):
        if cut.entering in endpoints:
            raise ValueError(error)
        endpoints[cut.entering] = cut
    if len(endpoints) != 2:
        raise ValueError(error)
    start, end = endpoints[False], endpoints[True]
    if ((start.opening == end.opening) != shared_opening
            or (shared_opening and start.span >= end.span)):
        raise ValueError(error)
    return start, end

def elliptic_spline_two_endpoint_rims_projection(source, face):
    """Preserve exactly the first exit, last entry, and every span between.

    Separate circles are proven contained and disjoint by the face reader.
    Each opening is checked against every native span, so a hidden later
    visit is not silently left inside the intervening material path. Both
    crossings can be on a single span, but the strict gap between them
    must remain. Then the two rim images have distinct directed owners.
    """
    return _two_endpoint_projection(source, face, shared_opening=False, error=_TWO_ENDPOINT_ERROR)


def elliptic_spline_shared_endpoint_rim_projection(source, face):
    """Keep distinct first/last radial images on the same circular boundary.

    The source must have a verified material interval between its exit and
    return. Crossings on the same original span need a strict homogeneous
    radial maximum; the terminal boundary arcs may never touch.
    """
    return _two_endpoint_projection(source, face, shared_opening=True, error=_SHARED_ENDPOINT_ERROR)


def _two_endpoint_projection(source, face, *, shared_opening, error):
    frame,spans,travel=_elliptic_source_spans(source,face)
    if len(spans)+2 > MAX_SECTION_EDGES:
        raise ValueError('Two terminal rims need two available native section edges.')
    direction=frame.axes.x*float(travel[0])+frame.axes.y*float(travel[1])
    start,end=_paired_cuts(frame,spans,direction,shared_opening=shared_opening,error=error)
    try:
        material=_clear_sections(spans,_Station(start.span,start.station),_Station(end.span,end.station))
        arcs=[_directed_circle_piece(frame.openings[cut.opening-1],cut.start,cut.end,cut.sense)
              for cut in (start,end)]
    except ValueError as exc:
        raise ValueError(error) from exc
    if shared_opening and arcs[0].distance_to(arcs[1]) <= END_TOLERANCE:
        raise ValueError(error)
    group=_endpoint_group([arcs[0],*material,arcs[1]],direction,error)
    witness={'degrees':[len(span.weights)-1 for span in spans],
             'openings':['circle' if item.major==item.minor else 'ellipse' for item in frame.openings],
             'ends':[[cut.opening,int(cut.sense)] for cut in (start,end)]}
    return group,[f'opening:{start.opening}',*(['projected']*len(material)),f'opening:{end.opening}'],witness


def valid_elliptic_spline_two_endpoint_rims_witness(topology, witness, roles):
    return _valid_two_endpoint_witness(topology, witness, roles, shared_opening=False)


def valid_elliptic_spline_shared_endpoint_rim_witness(topology, witness, roles):
    return _valid_two_endpoint_witness(topology, witness, roles, shared_opening=True)


def _valid_two_endpoint_witness(topology, witness, roles, *, shared_opening):
    if (not isinstance(topology,list) or len(topology)!=1
            or not isinstance(topology[0],dict) or set(topology[0])!={'closed','types'}
            or topology[0]['closed'] is not False
            or not isinstance(witness,dict) or set(witness)!={'degrees','openings','ends'}):
        return False
    degrees,openings,ends=(witness[key] for key in ('degrees','openings','ends'))
    if (not isinstance(degrees,list) or not 1<=len(degrees)<=MAX_SECTION_EDGES-2
            or not isinstance(openings,list) or not isinstance(ends,list) or len(ends)!=2
            or not valid_elliptic_spline_witness([{'closed':False,'types':['BEZIER']*len(degrees)}],
                                                {'degrees':degrees,'openings':openings})):
        return False
    owners=[]
    for end in ends:
        if not isinstance(end,list) or len(end)!=2:
            return False
        owner,sense=end
        if (type(owner) is not int or not 1<=owner<=len(openings) or openings[owner-1]!='circle'
                or type(sense) is not int or sense not in (-1,1)):
            return False
        owners.append(owner)
    if (owners[0] == owners[1]) != shared_opening:
        return False
    return (topology[0]['types']==['CIRCLE',*(['BEZIER']*len(degrees)),'CIRCLE']
            and roles==[f'opening:{owners[0]}',*(['projected']*len(degrees)),f'opening:{owners[1]}'])
