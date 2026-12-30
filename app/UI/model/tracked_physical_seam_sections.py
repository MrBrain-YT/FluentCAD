"""Preserve directed native open chains across original periodic face seams.

A crossing may be split by OCCT into separate native pieces at a periodic
parameter seam. Pin all terminal physical trims AND every internal original
periodic seam; do not identify a split by an ephemeral edge number or a
geometric bounding-box sort.
"""
from copy import deepcopy
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.model.generic_section_branch_owners import _owner
from UI.model.geometry_references import GeometryReferenceBatch
from UI.model.native_section_owner_references import pin_edge
from UI.model.sketch_intersection_groups import _ordered_chains, MAX_SECTION_EDGES
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS, _identity, _live_trim_roles, validate_generic_trim_endpoints
from UI.model.tracked_physical_open_sections import OPEN_KINDS, open_section_scope

TRACKED_PHYSICAL_SEAM_SECTION = 'section_face_pair_tracked_periodic_seam'
TRACKED_PHYSICAL_SEAM_ARCHIVE = 887
PHYSICAL_SEAM_JOINS = 'physical_section_seam_joins'
PHYSICAL_SEAM_LOST = 'Restore the original physical boundaries and periodic section seam joins.'
_TOL = 2.e-6
_GAP = 8.e-6


@dataclass(frozen=True)
class SeamChain:
    terminals: tuple
    joins: tuple
    edges: tuple


def _seam_catalog(face):
    return tuple(edge for edge in face.edges()
                 if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)
                 and not BRep_Tool.Degenerated_s(edge.wrapped) and edge.is_valid)


def _records(link):
    topology, owners, joins = (link.get('section_topology'), link.get(GENERIC_TRIM_ENDPOINTS),
                               link.get(PHYSICAL_SEAM_JOINS))
    if (type(topology) is not list or type(owners) is not list or type(joins) is not list
            or not 1 <= len(topology) == len(owners) == len(joins) <= MAX_SECTION_EDGES):
        raise ValueError(PHYSICAL_SEAM_LOST)
    count = 0
    for row, seam_records in zip(topology, joins, strict=True):
        if (type(row) is not dict or set(row) != {'closed', 'types'} or row['closed'] is not False
                or type(row['types']) is not list or not 1 <= len(row['types']) <= MAX_SECTION_EDGES
                or any(type(kind) is not str or kind not in OPEN_KINDS for kind in row['types'])
                or type(seam_records) is not list or len(seam_records) != len(row['types']) - 1
                or len({_identity(record) for record in seam_records}) != len(seam_records)):
            raise ValueError(PHYSICAL_SEAM_LOST)
        count += len(row['types'])
    if count > MAX_SECTION_EDGES or not any(joins):
        raise ValueError(PHYSICAL_SEAM_LOST)
    return topology, owners, joins


def validate_physical_seam_link(link):
    topology, owners, joins = _records(link)
    refs = link.get('source_face'), link.get('target_face')
    validate_generic_trim_endpoints(owners, refs)
    if any(ref.get('track_survivors') is not False for ref in refs):
        raise ValueError(PHYSICAL_SEAM_LOST)
    # Reuse the exact native edge reference validator without pretending a
    # periodic seam is a terminal trim; pair it with the terminal witness.
    for pair, seam_records in zip(owners, joins, strict=True):
        for record in seam_records:
            validate_generic_trim_endpoints([[pair[0], record]], refs)
            if record == pair[1]:
                raise ValueError(PHYSICAL_SEAM_LOST)


def _chains(pieces, operands):
    if (len(operands) != 2 or not open_section_scope(*(item.face for item in operands), pieces)
            or len(pieces) < 2):
        raise ValueError(PHYSICAL_SEAM_LOST)
    physical = tuple(item.catalog() for item in operands)
    seams = tuple(_seam_catalog(item.face) for item in operands)
    if not any(seams):
        raise ValueError(PHYSICAL_SEAM_LOST)
    ordered, _, _ = _ordered_chains(pieces, cad.Plane.XY,
                                   allow_nested_loops=False, canonical_plane_order=False)
    if any(closed for closed, _ in ordered) or not any(len(edges) > 1 for _, edges in ordered):
        raise ValueError(PHYSICAL_SEAM_LOST)
    rows = []
    used = set()
    for _, edges in ordered:
        if any(not edge.is_valid or not math.isfinite(edge.length) or edge.length <= _GAP
               or BRep_Tool.Tolerance_s(edge.wrapped) > 5.1e-6 for edge in edges):
            raise ValueError(PHYSICAL_SEAM_LOST)
        terminals = tuple(_owner(point, physical) for point in (edges[0].position_at(0.), edges[-1].position_at(1.)))
        if terminals[0] == terminals[1] or terminals in used:
            raise ValueError(PHYSICAL_SEAM_LOST)
        used.add(terminals)
        joins = []
        for first, second in zip(edges, edges[1:]):
            a, b = first.position_at(1.), second.position_at(0.)
            if (a - b).length > _TOL or first.tangent_at(1.).dot(second.tangent_at(0.)) < 1. - 1.e-6:
                raise ValueError(PHYSICAL_SEAM_LOST)
            seam = _owner(a, seams)
            if _owner(b, seams) != seam or seam in joins:
                raise ValueError(PHYSICAL_SEAM_LOST)
            # A seam crossing at a physical trim would have ambiguous roles.
            if any(cad.Vertex(*a).distance_to(edge) <= _GAP for catalog in physical for edge in catalog):
                raise ValueError(PHYSICAL_SEAM_LOST)
            joins.append(seam)
        rows.append(SeamChain(terminals, tuple(joins), edges))
    return rows, physical, seams


def _pin_roles(roles, catalogs, operands, lookups):
    pinned = {}
    records = []
    for operand, slot in roles:
        key = operand, slot
        if key not in pinned:
            source = operands[operand]
            pinned[key] = pin_edge(catalogs[operand][slot], source.reference, source.body, source.body_names,
                                   lookup=lookups[operand])
        records.append({'operand': operand, 'edge': deepcopy(pinned[key])})
    return records


def _topology(chains):
    return [{'closed': False, 'types': [edge.geom_type.name for edge in chain.edges]} for chain in chains]


def _match(link, pieces, operands, *, creating):
    rows, physical, seams = _chains(tuple(pieces), operands)
    if creating:
        lookups = tuple(GeometryReferenceBatch(item.body) for item in operands)
        witnesses = [(_pin_roles(row.terminals, physical, operands, lookups),
                      _pin_roles(row.joins, seams, operands, lookups)) for row in rows]
        witnesses.sort(key=lambda pair: _identity(pair[0]))
        owners, joins = map(list, zip(*witnesses, strict=True))
    else:
        validate_physical_seam_link(link)
        owners, joins = link[GENERIC_TRIM_ENDPOINTS], link[PHYSICAL_SEAM_JOINS]
    terminal_roles = _live_trim_roles(operands, physical, owners)
    found = {row.terminals: row for row in rows}
    matched = []
    if len(found) != len(terminal_roles):
        raise ValueError(PHYSICAL_SEAM_LOST)
    for role, seam_records in zip(terminal_roles, joins, strict=True):
        row = found.pop((role.start, role.end), None)
        if row is None:
            raise ValueError(PHYSICAL_SEAM_LOST)
        # Resolve one declared seam at a time; the existing native resolver
        # maps by actual edge identity and not by current explorer ordering.
        seam_roles = (_live_trim_roles(operands, seams, [[record, record]])[0].start
                      for record in seam_records)
        if row.joins != tuple(seam_roles):
            raise ValueError(PHYSICAL_SEAM_LOST)
        matched.append(row)
    if found:
        raise ValueError(PHYSICAL_SEAM_LOST)
    topology = _topology(matched)
    if creating:
        draft = {**link, 'direction_mode': TRACKED_PHYSICAL_SEAM_SECTION, 'section_topology': topology,
                 GENERIC_TRIM_ENDPOINTS: owners, PHYSICAL_SEAM_JOINS: joins}
        validate_physical_seam_link(draft)
        link.update(direction_mode=TRACKED_PHYSICAL_SEAM_SECTION, section_topology=topology,
                    generic_section_trim_endpoints=owners, physical_section_seam_joins=joins)
    elif topology != link['section_topology']:
        raise ValueError(PHYSICAL_SEAM_LOST)
    return matched, physical, seams


def tracked_physical_seam_geometry(link, pieces, operands, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    matched, _, _ = _match(link, pieces, operands, creating=creating)
    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{branch}:{piece}", edge)
                                      for branch, chain in enumerate(matched, 1)
                                      for piece, edge in enumerate(chain.edges, 1)), (), spatial=True)


def resolve_seam_chain_previews(graph, link, geometry, *, include_joins=False):
    from UI.model.project_to_surface import _resolve_section_face
    from UI.model.tracked_generic_trim_sections import SectionOperand

    validate_physical_seam_link(link)
    operands = []
    for name in ('source_face', 'target_face'):
        ref = link[name]
        feature = ref['feature_id']
        shape, names = graph.results.get(feature), graph.body_names.get(feature)
        if shape is None or names is None or graph.link_issues.get(feature):
            raise ValueError(PHYSICAL_SEAM_LOST)
        face, _ = _resolve_section_face(ref, shape, names)
        operands.append(SectionOperand(ref, shape, names, face))
    matched, physical, seams = _match(link, [edge for _, edge in geometry.edges], operands, creating=False)
    expected = tuple((f"{link['id']}:section:{branch}:{piece}", edge)
                     for branch, chain in enumerate(matched, 1)
                     for piece, edge in enumerate(chain.edges, 1))
    if len(expected) != len(geometry.edges) or any(a != b or not edge.is_same(other)
                                                   for (a, edge), (b, other) in zip(expected, geometry.edges, strict=True)):
        raise ValueError(PHYSICAL_SEAM_LOST)
    ends = tuple(tuple((point, (physical[operand][slot],))
                           for point, (operand, slot) in zip((chain.edges[0].position_at(0.),
                                                                chain.edges[-1].position_at(1.)), chain.terminals, strict=True))
                 for chain in matched)
    if not include_joins:
        return ends
    joins = tuple(tuple((edge.position_at(1.), (seams[operand][slot],))
                        for edge, (operand, slot) in zip(chain.edges[:-1], chain.joins, strict=True))
                  for chain in matched)
    return tuple(zip(ends, joins, strict=True))
