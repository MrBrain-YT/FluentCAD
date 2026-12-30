"""Body-local persistent trim witnesses for bounded generic section branches."""
from copy import deepcopy
from dataclasses import dataclass
import json
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.generic_section_branch_owners import (
    DirectedTrimRole, directed_open_branch_owners, section_trim_catalog,
)
from UI.model.geometry_references import GeometryReferenceBatch, resolve_reference
from UI.model.native_section_owner_references import donor_index, pin_edge, reference_kind


GENERIC_TRIM_ENDPOINTS = 'generic_section_trim_endpoints'
TRACKED_GENERIC_TRIM = 'section_face_pair_tracked_physical_trims'
GENERIC_TRIM_SECTION_ARCHIVE = 872
MULTI_OPENING_TRIM_SECTION_ARCHIVE = 875
DENSE_OPENING_TRIM_SECTION_ARCHIVE = 878
GENERIC_ROUND_OPENING_WITNESSES = 'generic_round_opening_witnesses'
ROUND_OPENING_TRIM_SECTION_ARCHIVE = 879
GENERIC_TRIM_PLATE_ELLIPSE = 'generic_trim_plate_ellipse'
PLATE_ELLIPSE_TRIM_ARCHIVE = 880
PLATE_ELLIPSE_ROUND_TRIM_ARCHIVE = 881
GENERIC_TRIM_LOST = 'Restore the original physical trim edges to rebuild this tracked intersection.'
_LOST = GENERIC_TRIM_LOST
_MAX_BRANCHES = 16


@dataclass(frozen=True)
class SectionOperand:
    reference: dict
    body: cad.Shape
    body_names: object
    face: cad.Face

    def catalog(self):
        fid = self.reference['feature_id']
        position = resolve_reference({**self.reference, 'track_survivors': False}, self.body,
                                     fid, tolerance=1.e-6, body_names=self.body_names)
        actual = self.body.faces()[position]
        if not actual.is_same(self.face) or reference_kind(self.reference) != self.face.geom_type.name:
            raise ValueError(_LOST)
        return section_trim_catalog(self.face)


def _identity(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False)


def validate_generic_trim_endpoints(owners, operands):
    if (type(owners) is not list or not 1 <= len(owners) <= _MAX_BRANCHES
            or not isinstance(operands, (tuple, list)) or len(operands) != 2
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face'
                   or ref.get('version') != 3 or ref.get('body_frame') is not True
                   or not isinstance(ref.get('body_id'), str) for ref in operands)):
        raise ValueError(_LOST)
    keys = set()
    for pair in owners:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError(_LOST)
        for end in pair:
            if type(end) is not dict or set(end) != {'operand', 'edge'} or type(end['operand']) is not int:
                raise ValueError(_LOST)
            operand, edge = end['operand'], end['edge']
            if (operand not in (0, 1) or not isinstance(edge, dict)
                    or edge.get('kind') != 'edge' or edge.get('track_survivors') is not False
                    or edge.get('version') != 3 or edge.get('body_frame') is not True
                    or not isinstance(edge.get('local'), dict)
                    or edge.get('body_id') != operands[operand].get('body_id')
                    or edge.get('feature_id') != operands[operand].get('feature_id')
                    or reference_kind(edge) not in ('LINE', 'CIRCLE', 'ELLIPSE', 'BSPLINE', 'BEZIER')):
                raise ValueError(_LOST)
        key = _identity(pair)
        if key in keys or pair[0] == pair[1]:
            raise ValueError(_LOST)
        keys.add(key)


def pin_generic_trim_endpoints(pieces, operands):
    """Pin each endpoint to the original finite selected-face edge on its own solid."""
    if len(operands) != 2:
        raise ValueError(_LOST)
    catalogs = tuple(source.catalog() for source in operands)
    distinct = directed_open_branch_owners(pieces, catalogs)
    stored = []
    pinned = {}
    lookups = tuple(GeometryReferenceBatch(source.body) for source in operands)
    for branch in distinct:
        pair = []
        for number, slot in (branch.role.start, branch.role.end):
            source = operands[number]
            identity = (number, slot)
            if identity not in pinned:
                pinned[identity] = pin_edge(catalogs[number][slot], source.reference, source.body, source.body_names,
                                            lookup=lookups[number])
            pair.append({'operand': number, 'edge': deepcopy(pinned[identity])})
        stored.append(pair)
    # Catalog order is local to the kernel enumeration. Use the pinned
    # identities to select a stable initial role order instead.
    stored.sort(key=_identity)
    validate_generic_trim_endpoints(stored, tuple(item.reference for item in operands))
    return stored, restore_generic_trim_branches(pieces, operands, stored)


def restore_generic_trim_branches(pieces, operands, owners):
    """Resolve the same native trim refs and use them to order current directed branches."""
    references = tuple(source.reference for source in operands)
    validate_generic_trim_endpoints(owners, references)
    catalogs = tuple(source.catalog() for source in operands)
    expected = _live_trim_roles(operands, catalogs, owners)
    matched = directed_open_branch_owners(pieces, catalogs, expected=expected)
    return tuple(item.edge for item in matched)


def _live_trim_roles(operands, catalogs, owners):
    expected = []
    lookups = tuple(GeometryReferenceBatch(source.body) for source in operands)
    topologies = tuple(lookup.entities('edge') for lookup in lookups)
    resolved_slots = {}
    for pair in owners:
        slots = []
        for end in pair:
            number, ref = end['operand'], end['edge']
            key = number, _identity(ref)
            if key not in resolved_slots:
                source = operands[number]
                resolved = topologies[number][donor_index(ref, source.body, source.body_names, lookup=lookups[number])]
                candidates = [i for i, edge in enumerate(catalogs[number]) if resolved.is_same(edge)]
                if len(candidates) != 1:
                    raise ValueError(_LOST)
                resolved_slots[key] = (number, candidates[0])
            slots.append(resolved_slots[key])
        expected.append(DirectedTrimRole(*slots))
    return expected


def _plate_operand(first, second):
    if {first.geom_type, second.geom_type} != {cad.GeomType.CYLINDER, cad.GeomType.PLANE}:
        return None
    return 0 if first.geom_type == cad.GeomType.PLANE else 1


def tracked_trim_scope(first, second, pieces):
    """Bounded cylinder and pierced plane, supporting as many active openings as the exact branch budget permits."""
    plate_operand = _plate_operand(first, second)
    if plate_operand is None:
        return False
    plate = (first, second)[plate_operand]
    opening_count = len(plate.inner_wires())
    return (1 <= opening_count <= _MAX_BRANCHES - 2 and len(pieces) == opening_count + 2
            and all(edge.geom_type == cad.GeomType.LINE and not edge.is_closed for edge in pieces))


def tracked_trim_topology(count=3, *, ellipse=False):
    return [{'closed': False, 'types': ['ELLIPSE' if ellipse else 'LINE']} for _ in range(count)]


def valid_tracked_trim_layout(topology, owners, *, ellipse=False):
    return (isinstance(owners, list) and (2 <= len(owners) <= 6 if ellipse else 3 <= len(owners) <= _MAX_BRANCHES)
            and topology == tracked_trim_topology(len(owners), ellipse=ellipse))


def _supported_ellipse_opening(wire):
    bounds = tuple(wire.edges())
    return ((len(bounds) == 4 and all(edge.geom_type == cad.GeomType.LINE for edge in bounds))
            or (len(bounds) == 1 and bounds[0].is_closed
                and bounds[0].geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)))


def _plate_ellipse_pieces(first, second):
    """Clip the analytic full ellipse; no cylindrical rims or outer plate cuts."""
    from UI.model.exact_coaxial_round_section import _interior_on_both
    from UI.model.exact_cross_cylinder_section import _clip_ellipse
    from UI.model.exact_cylinder_plane_section import _native_ellipse
    from UI.model.exact_elliptical_face_section import _trim_intervals, validate_ellipse_support_bounds

    plate_index = _plate_operand(first, second)
    if plate_index is None:
        raise ValueError(_LOST)
    plate, wall = (first, second)[plate_index], (first, second)[1-plate_index]
    openings = tuple(plate.inner_wires())
    if (wall.inner_wires() or not 2 <= len(openings) <= 6
            or any(not _supported_ellipse_opening(wire) for wire in openings)):
        raise ValueError(_LOST)
    validate_ellipse_support_bounds((wall, plate), 100_000.)
    frame, major, minor, support = _native_ellipse(wall, plate)
    tolerance = max(support.tolerance, 2.e-6)
    whole = cad.Edge.make_ellipse(major, minor, plane=frame)
    cylinder_trim = _trim_intervals(_clip_ellipse(whole, wall, tolerance), whole, frame, major, minor, tolerance)
    if cylinder_trim != [(0., math.tau)]:
        raise ValueError(_LOST)
    pieces = _clip_ellipse(whole, plate, tolerance)
    intervals = _trim_intervals(pieces, whole, frame, major, minor, tolerance)
    if len(intervals) != len(openings):
        raise ValueError(_LOST)
    arcs = tuple(cad.Edge.make_ellipse(major, minor, plane=frame, start_angle=math.degrees(lo),
                                       end_angle=math.degrees(hi)) for lo, hi in intervals)
    if (any(not arc.is_valid or arc.is_closed or arc.length <= tolerance
            or not _interior_on_both((wall, plate), arc, tolerance) for arc in arcs)
            or not math.isclose(sum(edge.length for edge in arcs), sum(piece.length for piece in pieces),
                                abs_tol=tolerance, rel_tol=1.e-8)):
        raise ValueError(_LOST)
    return arcs


def _prove_ellipse_gap(wall, plate, hole, edges, left, right):
    """Certify the missing native ellipse span, not just shared endpoint names."""
    from UI.model.exact_coaxial_round_section import _interior_on_both
    from UI.model.exact_cross_cylinder_section import _clip_ellipse, _native_window
    from UI.model.exact_cylinder_plane_section import _native_ellipse

    frame, major, minor, support = _native_ellipse(wall, plate)
    tolerance = max(support.tolerance, 2.e-6)
    windows = sorted((*_native_window(edge, frame, major, minor, tolerance), index)
                     for index, edge in enumerate(edges))
    for lo, hi, index in windows:
        start = frame.from_local_coords((major*math.cos(lo),minor*math.sin(lo),0.))
        end = frame.from_local_coords((major*math.cos(hi),minor*math.sin(hi),0.))
        if ((edges[index].position_at(0.)-start).length > tolerance
                or (edges[index].position_at(1.)-end).length > tolerance):
            raise ValueError(_LOST)
    for i, (_, hi, index) in enumerate(windows):
        lo, _, following = windows[(i+1) % len(windows)]
        if (index, following) != (left, right):
            continue
        if i == len(windows)-1:
            lo += math.tau
        if not tolerance/minor < lo-hi < math.tau:
            raise ValueError(_LOST)
        gap = cad.Edge.make_ellipse(major, minor, plane=frame, start_angle=math.degrees(hi),
                                    end_angle=math.degrees(lo))
        cap = cad.Face(hole)
        clipped = _clip_ellipse(gap, cap, tolerance)
        if (not cap.is_valid or not gap.is_valid or not _interior_on_both((wall,cap), gap,tolerance)
                or not math.isclose(sum(piece.length for piece in clipped), gap.length,
                                    abs_tol=tolerance, rel_tol=1.e-9)):
            raise ValueError(_LOST)
        return
    raise ValueError(_LOST)


def _prove_plate_ellipse_openings(operands, owners, edges, *, catalogs=None, expected=None):
    """Each active ring owns exactly two distinct endpoints on neighboring arcs."""
    plate_index = _plate_operand(*(item.face for item in operands))
    plate = operands[plate_index].face
    wall = operands[1-plate_index].face
    if catalogs is None:
        catalogs = tuple(source.catalog() for source in operands)
    if expected is None:
        expected = _live_trim_roles(operands, catalogs, owners)
    wires = tuple(plate.inner_wires())
    openings = tuple(tuple(wire.edges()) for wire in wires)
    hits = [[] for _ in openings]
    for branch, role in enumerate(expected):
        for end, (index, slot) in enumerate((role.start, role.end)):
            if index != plate_index:
                raise ValueError(_LOST)
            edge = catalogs[index][slot]
            rings = tuple(i for i, bounds in enumerate(openings) if any(edge.is_same(bound) for bound in bounds))
            if len(rings) != 1:
                raise ValueError(_LOST)
            hits[rings[0]].append((slot, branch, end))
    result = []
    for wire, ring, crossings in zip(wires, openings, hits, strict=True):
        if len(crossings) != 2:
            raise ValueError(_LOST)
        (first, i, start), (second, j, end) = crossings
        if first != second:
            if len(ring) != 4:
                raise ValueError(_LOST)
            continue
        donor = catalogs[plate_index][first]
        if (len(ring) != 1 or not donor.is_closed
                or donor.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
                or i == j or start == end
                or (edges[i].position_at(start)-edges[j].position_at(end)).length <= 2.e-6):
            raise ValueError(_LOST)
        left,right = (i,j) if start == 1 else (j,i)
        _prove_ellipse_gap(wall,plate,wire,edges,left,right)
        result.append(sorted(([i,start],[j,end])))
    return sorted(result)


def _verify_plate_ellipse_openings(link, operands, owners, edges, *, creating=False,
                                   catalogs=None, expected=None):
    pairs = _prove_plate_ellipse_openings(operands, owners, edges, catalogs=catalogs, expected=expected)
    if creating:
        if pairs:
            link[GENERIC_ROUND_OPENING_WITNESSES] = pairs
    elif pairs != link.get(GENERIC_ROUND_OPENING_WITNESSES, []):
        raise ValueError(_LOST)


def tracked_plate_ellipse_geometry(link, operands, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    pieces = _plate_ellipse_pieces(*(operand.face for operand in operands))
    if creating:
        owners, edges = pin_generic_trim_endpoints(pieces, operands)
        _verify_plate_ellipse_openings(link, operands, owners, edges, creating=True)
        link.update(direction_mode=TRACKED_GENERIC_TRIM, section_topology=tracked_trim_topology(len(owners), ellipse=True),
                    generic_section_trim_endpoints=owners, generic_trim_plate_ellipse=True)
    else:
        owners = link[GENERIC_TRIM_ENDPOINTS]
        edges = restore_generic_trim_branches(pieces, operands, owners)
        _verify_plate_ellipse_openings(link, operands, owners, edges)
    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{index}:1", edge)
                                      for index, edge in enumerate(edges, 1)), (), spatial=True)


def validate_round_opening_witnesses(link):
    """Two endpoint addresses on one original closed conic, never an ordinal hole."""
    owners = link[GENERIC_TRIM_ENDPOINTS]
    saved = link.get(GENERIC_ROUND_OPENING_WITNESSES)
    if type(saved) is not list or not 1 <= len(saved) <= len(owners) - (0 if link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True else 2):
        raise ValueError(_LOST)
    used = set()
    for pair in saved:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError(_LOST)
        roles = []
        addresses = []
        for address in pair:
            if (type(address) is not list or len(address) != 2 or any(type(i) is not int for i in address)
                    or not 0 <= address[0] < len(owners) or address[1] not in (0, 1)
                    or tuple(address) in used):
                raise ValueError(_LOST)
            used.add(tuple(address))
            addresses.append(tuple(address))
            roles.append(owners[address[0]][address[1]])
        if (addresses[0][0] == addresses[1][0] or addresses != sorted(addresses)
                or roles[0] != roles[1] or reference_kind(roles[0]['edge']) not in ('CIRCLE', 'ELLIPSE')):
            raise ValueError(_LOST)
    if saved != sorted(saved):
        raise ValueError(_LOST)
    if link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True:
        conic_addresses = {(branch,end) for branch,pair in enumerate(owners)
                           for end,owner in enumerate(pair)
                           if reference_kind(owner['edge']) in ('CIRCLE','ELLIPSE')}
        if used != conic_addresses:
            raise ValueError(_LOST)


def _active_round_openings(operands, owners, edges, *, legacy_single=False, catalogs=None, expected=None):
    if len(owners) == 3 and legacy_single:
        return []  # Preserve earlier single-opening archives as authored.
    plate_index = _plate_operand(*(item.face for item in operands))
    plate = operands[plate_index].face
    if catalogs is None:
        catalogs = tuple(source.catalog() for source in operands)
    if expected is None:
        expected = _live_trim_roles(operands, catalogs, owners)
    openings = [tuple(wire.edges()) for wire in plate.inner_wires()]
    hits = [[] for _ in openings]
    for branch, role in enumerate(expected):
        for end, (index, slot) in enumerate((role.start, role.end)):
            if index != plate_index:
                continue
            edge = catalogs[index][slot]
            rings = [ring for ring, bounds in enumerate(openings)
                     if any(edge.is_same(bound) for bound in bounds)]
            if len(rings) > 1:
                raise ValueError(_LOST)
            if rings:
                hits[rings[0]].append((slot, branch, end))
    result = []
    axis = cad.Vector(BRepAdaptor_Surface(operands[1 - plate_index].face.wrapped, True)
                      .Cylinder().Axis().Direction().Coord())
    for ring, crossings in zip(openings, hits, strict=True):
        if len(crossings) != 2:
            raise ValueError(_LOST)
        (first, i, start), (second, j, end) = crossings
        if first != second:
            continue  # Existing rectangular/multi-edge ownership rule.
        donor = catalogs[plate_index][first]
        if (len(ring) != 1 or not donor.is_closed or donor.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
                or i == j):
            raise ValueError(_LOST)
        delta = edges[i].position_at(start) - edges[j].position_at(end)
        # One opening must cut exactly one generator at two distinct
        # interior points; separate rails or a tangent are not interchangeable.
        if delta.length <= 2.e-6 or delta.cross(axis).length > 2.e-7:
            raise ValueError(_LOST)
        result.append(sorted(([i,start], [j,end])))
    return sorted(result)


def _verify_active_openings(link, operands, owners, edges, *, creating=False, catalogs=None, expected=None):
    legacy_single = not creating and GENERIC_ROUND_OPENING_WITNESSES not in link
    found = _active_round_openings(operands, owners, edges, legacy_single=legacy_single,
                                   catalogs=catalogs, expected=expected)
    if creating:
        if found:
            link[GENERIC_ROUND_OPENING_WITNESSES] = found
    elif found != link.get(GENERIC_ROUND_OPENING_WITNESSES, []):
        raise ValueError(_LOST)


def tracked_trim_geometry(link, pieces, operands, *, creating):
    from UI.model.sketch_links import LinkedSketchGeometry

    if not tracked_trim_scope(*(operand.face for operand in operands), pieces):
        raise ValueError(_LOST)
    if creating:
        owners, edges = pin_generic_trim_endpoints(pieces, operands)
        _verify_active_openings(link, operands, owners, edges, creating=True)
        link.update(direction_mode=TRACKED_GENERIC_TRIM, section_topology=tracked_trim_topology(len(owners)),
                    generic_section_trim_endpoints=owners)
    else:
        owners = link[GENERIC_TRIM_ENDPOINTS]
        edges = restore_generic_trim_branches(pieces, operands, owners)
        _verify_active_openings(link, operands, owners, edges)
    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{index}:1", edge)
                                      for index, edge in enumerate(edges, 1)), (), spatial=True)


def tracked_trim_end_descriptions(link, branch):
    owners = link[GENERIC_TRIM_ENDPOINTS][branch - 1]
    return tuple(item['operand'] for item in owners)



def tracked_round_opening_descriptions(link, branch):
    """Describe the saved joined pair, not the current explorer hole order."""
    if GENERIC_ROUND_OPENING_WITNESSES not in link:
        return ()
    validate_round_opening_witnesses(link)
    if type(branch) is not int or not 1 <= branch <= len(link[GENERIC_TRIM_ENDPOINTS]):
        raise ValueError(_LOST)
    result = [None, None]
    for opening, pair in enumerate(link[GENERIC_ROUND_OPENING_WITNESSES], 1):
        for row, end in pair:
            if row == branch - 1:
                owner = link[GENERIC_TRIM_ENDPOINTS][row][end]
                result[end] = opening, reference_kind(owner['edge'])
    return tuple(result)

def resolve_tracked_trim_previews(graph, link, geometry):
    """Prove and return the complete ordered set of trimmed branch witnesses once."""
    from UI.model.project_to_surface import _resolve_section_face

    from UI.model.tracked_physical_open_sections import (
        TRACKED_PHYSICAL_OPEN_SECTION, valid_physical_open_layout, validate_physical_open_link,
    )

    from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION, resolve_seam_chain_previews

    if link.get('direction_mode') == TRACKED_PHYSICAL_SEAM_SECTION:
        return resolve_seam_chain_previews(graph, link, geometry)
    owners = link.get(GENERIC_TRIM_ENDPOINTS)
    from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION, validate_revolution_section_link
    exact_revolution = link.get('direction_mode') == EXACT_REVOLUTION_PLANE_SECTION
    if exact_revolution:
        validate_revolution_section_link(link)
    physical = exact_revolution or link.get('direction_mode') == TRACKED_PHYSICAL_OPEN_SECTION
    if physical:
        validate_physical_open_link(link)
    valid = (valid_physical_open_layout(link.get('section_topology'), owners) if physical else
             link.get('direction_mode') == TRACKED_GENERIC_TRIM and
             valid_tracked_trim_layout(link.get('section_topology'), owners,
                                      ellipse=link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True))
    if not valid or len(geometry.edges) != len(owners):
        raise ValueError('Choose an active tracked trim branch.')
    operands = []
    for name in ('source_face', 'target_face'):
        ref = link[name]
        feature = ref['feature_id']
        shape, names = graph.results.get(feature), graph.body_names.get(feature)
        if shape is None or names is None or graph.link_issues.get(feature):
            raise ValueError(_LOST)
        face, _ = _resolve_section_face(ref, shape, names)
        operands.append(SectionOperand(ref, shape, names, face))
    validate_generic_trim_endpoints(owners, tuple(item.reference for item in operands))
    catalogs = tuple(source.catalog() for source in operands)
    expected = _live_trim_roles(operands, catalogs, owners)
    if any(key != f"{link['id']}:section:{index}:1" for index, (key, _) in enumerate(geometry.edges, 1)):
        raise ValueError(_LOST)
    matched = directed_open_branch_owners((edge for _, edge in geometry.edges), catalogs, expected=expected)
    if any(not item.edge.is_same(edge) for item, (_, edge) in zip(matched, geometry.edges, strict=True)):
        raise ValueError(_LOST)
    if physical:
        if [item.edge.geom_type.name for item in matched] != [row['types'][0] for row in link['section_topology']]:
            raise ValueError(_LOST)
    elif link.get(GENERIC_TRIM_PLATE_ELLIPSE) is True:
        _verify_plate_ellipse_openings(link, operands, owners, tuple(item.edge for item in matched),
                                       catalogs=catalogs, expected=expected)
    else:
        _verify_active_openings(link, operands, owners, tuple(item.edge for item in matched),
                                catalogs=catalogs, expected=expected)
    return tuple(tuple((item.edge.position_at(t), (catalogs[operand][slot],))
                       for t, (operand, slot) in enumerate((item.role.start, item.role.end)))
                 for item in matched)


def resolve_tracked_trim_preview(graph, link, branch, geometry):
    """Expose the selected directed owners, only after the whole preview is proved."""
    owners = link.get(GENERIC_TRIM_ENDPOINTS, ())
    if type(branch) is not int or not isinstance(owners, list) or not 1 <= branch <= len(owners):
        raise ValueError('Choose an active tracked trim branch.')
    return resolve_tracked_trim_previews(graph, link, geometry)[branch - 1]
