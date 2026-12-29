"""Directed closest-point paths with distinct circular rims at both source ends."""
from UI.model.sketch_intersection_groups import MAX_SECTION_EDGES
from UI.model.sketch_spline_elliptic_circular_rim import _directed_circle_piece
from UI.model.sketch_spline_elliptic_closest import _elliptic_source_spans, valid_elliptic_spline_witness
from UI.model.sketch_spline_elliptic_endpoint_rim import _endpoint_crossings, _endpoint_group
from UI.model.sketch_spline_elliptic_multi_rim import _Station, _clear_sections


PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_CLOSEST = 'closest_planar_elliptic_spline_two_endpoint_rims'
PLANAR_SPLINE_ELLIPTIC_TWO_ENDPOINT_RIMS_ARCHIVE = 865
_TWO_ENDPOINT_ERROR = 'The two spline endpoints need different circular openings with material between them.'


def _paired_cuts(frame, spans, direction):
    endpoints = {}
    for cut in _endpoint_crossings(frame,spans,direction,error=_TWO_ENDPOINT_ERROR):
        if cut.entering in endpoints:
            raise ValueError(_TWO_ENDPOINT_ERROR)
        endpoints[cut.entering] = cut
    if len(endpoints) != 2 or endpoints[False].opening == endpoints[True].opening:
        raise ValueError(_TWO_ENDPOINT_ERROR)
    return endpoints[False],endpoints[True]


def elliptic_spline_two_endpoint_rims_projection(source, face):
    """Preserve exactly the first exit, last entry, and every span between.

    Separate circles are proven contained and disjoint by the face reader.
    Each opening is checked against every native span, so a hidden later
    visit is not silently left inside the intervening material path. Both
    crossings can be on a single span, but the strict gap between them
    must remain. Then the two rim images have distinct directed owners.
    """
    frame,spans,travel=_elliptic_source_spans(source,face)
    if len(spans)+2 > MAX_SECTION_EDGES:
        raise ValueError('Two terminal rims need two available native section edges.')
    direction=frame.axes.x*float(travel[0])+frame.axes.y*float(travel[1])
    start,end=_paired_cuts(frame,spans,direction)
    try:
        material=_clear_sections(spans,_Station(start.span,start.station),_Station(end.span,end.station))
        arcs=[_directed_circle_piece(frame.openings[cut.opening-1],cut.start,cut.end,cut.sense)
              for cut in (start,end)]
    except ValueError as exc:
        raise ValueError(_TWO_ENDPOINT_ERROR) from exc
    group=_endpoint_group([arcs[0],*material,arcs[1]],direction,_TWO_ENDPOINT_ERROR)
    witness={'degrees':[len(span.weights)-1 for span in spans],
             'openings':['circle' if item.major==item.minor else 'ellipse' for item in frame.openings],
             'ends':[[cut.opening,int(cut.sense)] for cut in (start,end)]}
    return group,[f'opening:{start.opening}',*(['projected']*len(material)),f'opening:{end.opening}'],witness


def valid_elliptic_spline_two_endpoint_rims_witness(topology, witness, roles):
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
                or type(sense) is not int or sense not in (-1,1) or owner in owners):
            return False
        owners.append(owner)
    return (topology[0]['types']==['CIRCLE',*(['BEZIER']*len(degrees)),'CIRCLE']
            and roles==[f'opening:{owners[0]}',*(['projected']*len(degrees)),f'opening:{owners[1]}'])
