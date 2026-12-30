"""Directed physical trim ownership for general bounded open native sections.

The original kernel section still has to pass its checked surface witnesses.
This recipe adds persistent branch identity, not a claim that the kernel's
approximated freeform curves are exact analytic intersections.
"""
import math

import build123d as cad

from UI.model.tracked_generic_trim_sections import (
    GENERIC_TRIM_ENDPOINTS, pin_generic_trim_endpoints, restore_generic_trim_branches,
    validate_generic_trim_endpoints,
)

TRACKED_PHYSICAL_OPEN_SECTION = 'section_face_pair_tracked_open_native'
TRACKED_PHYSICAL_OPEN_ARCHIVE = 886
PHYSICAL_OPEN_LOST = 'Restore the original physical boundaries and directed native crossing branches.'
OPEN_KINDS = frozenset(('LINE', 'CIRCLE', 'ELLIPSE', 'BEZIER', 'BSPLINE'))
_FREEFORM = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE, cad.GeomType.EXTRUSION, cad.GeomType.REVOLUTION)
_GAP = 8.e-6


def open_section_scope(first, second, pieces):
    return (any(face.geom_type in _FREEFORM for face in (first, second))
            and 1 <= len(pieces) <= 16
            and all(edge.geom_type.name in OPEN_KINDS and not edge.is_closed for edge in pieces))


def valid_physical_open_layout(topology, owners):
    return (type(topology) is list and type(owners) is list
            and 1 <= len(topology) == len(owners) <= 16
            and all(type(row) is dict and set(row) == {'closed', 'types'}
                    and row['closed'] is False and type(row['types']) is list
                    and len(row['types']) == 1 and type(row['types'][0]) is str
                    and row['types'][0] in OPEN_KINDS for row in topology))


def validate_physical_open_link(link):
    owners = link.get(GENERIC_TRIM_ENDPOINTS)
    if not valid_physical_open_layout(link.get('section_topology'), owners):
        raise ValueError(PHYSICAL_OPEN_LOST)
    refs = link.get('source_face'), link.get('target_face')
    validate_generic_trim_endpoints(owners, refs)
    if any(ref.get('track_survivors') is not False for ref in refs):
        raise ValueError(PHYSICAL_OPEN_LOST)


def _independent_branches(pieces):
    """No disconnected coincident curves, touching branches or hidden joins."""
    if any(not edge.is_valid or not math.isfinite(edge.length) or edge.length <= _GAP
           or len(edge.vertices()) != 2 for edge in pieces):
        raise ValueError(PHYSICAL_OPEN_LOST)
    # Unlike a source-frame bounds sort, physical trim owners can distinguish
    # branches whose bounding boxes overlap. A native minimum-distance test
    # still requires strictly disjoint crossing curves before pinning them.
    for index, edge in enumerate(pieces):
        for other in pieces[index + 1:]:
            distance = edge.distance_to(other)
            if not math.isfinite(distance) or distance <= _GAP:
                raise ValueError(PHYSICAL_OPEN_LOST)


def _topology(edges):
    return [{'closed': False, 'types': [edge.geom_type.name]} for edge in edges]


def tracked_physical_open_geometry(link, pieces, operands, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    pieces = tuple(pieces)
    if len(operands) != 2 or not open_section_scope(*(operand.face for operand in operands), pieces):
        raise ValueError(PHYSICAL_OPEN_LOST)
    _independent_branches(pieces)
    if creating:
        owners, edges = pin_generic_trim_endpoints(pieces, operands)
        draft = {**link, 'direction_mode': TRACKED_PHYSICAL_OPEN_SECTION,
                 'section_topology': _topology(edges), GENERIC_TRIM_ENDPOINTS: owners}
        validate_physical_open_link(draft)
        link.update(direction_mode=TRACKED_PHYSICAL_OPEN_SECTION,
                    section_topology=draft['section_topology'], generic_section_trim_endpoints=owners)
    else:
        validate_physical_open_link(link)
        edges = restore_generic_trim_branches(pieces, operands, link[GENERIC_TRIM_ENDPOINTS])
        if _topology(edges) != link['section_topology']:
            raise ValueError(PHYSICAL_OPEN_LOST)
    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{index}:1", edge)
                                      for index, edge in enumerate(edges, 1)), (), spatial=True)
