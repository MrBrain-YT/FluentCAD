"""Strict body-local donors for three directed two-window sector arcs."""

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.convex_surface_stitch import convex_planar_boundary
from UI.model.exact_cylinder_two_window_section import _sector_support, exact_two_window_sector_sections
from UI.model.exact_two_window_plate_clipped_section import exact_plate_clipped_two_window_sector
from UI.model.native_section_owner_references import (
    donor_index as _donor_index, finite_point as _point, pin_edge as _pin_edge,
    live_witness_face, prove_native_endpoint, reference_kind as _reference_kind,
)
from UI.model.surface_body import SurfaceBody


TWO_WINDOW_SECTOR_SECTION = 'intersection_exact_two_window_cylinder_sector'
TWO_WINDOW_SECTOR_ARCHIVE = 828
TWO_WINDOW_PLATE_SECTION = 'intersection_exact_two_window_plate_clipped_sector'
TWO_WINDOW_PLATE_ARCHIVE = 829
TWO_WINDOW_SECTION_MODES = (TWO_WINDOW_SECTOR_SECTION, TWO_WINDOW_PLATE_SECTION)

TWO_WINDOW_DONORS = 'section_two_window_donors'
_SLOTS = ('sector-start', 'first-enter', 'first-exit', 'second-enter', 'second-exit', 'sector-end')
_WINDOW_SIDES = {'start-rail', 'end-rail', 'bottom', 'top'}


def two_window_section_support_role(face, *, named_solid):
    """Classify a finite face without constructing the intersection."""
    try:
        if face.geom_type == cad.GeomType.CYLINDER and named_solid:
            _sector_support(face)
            return 'sector'
        if face.geom_type == cad.GeomType.PLANE:
            convex_planar_boundary(SurfaceBody(face))
            return 'plate'
    except (ValueError, RuntimeError, Standard_Failure):
        return None
    return None


def _wall_reference(record):
    faces = record.get('source_face'), record.get('target_face')
    if {_reference_kind(face) for face in faces} != {'CYLINDER', 'PLANE'}:
        raise ValueError('The directed two-window section needs a cylindrical sector and a planar plate.')
    wall = next(ref for ref in faces if _reference_kind(ref) == 'CYLINDER')
    if (wall.get('version') != 3 or wall.get('body_frame') is not True
            or not isinstance(wall.get('body_id'), str) or not wall['body_id']):
        raise ValueError('The cylinder sector must belong to a named solid body.')
    return wall


def _plate_reference(record, wall):
    plate = record['target_face'] if wall is record['source_face'] else record['source_face']
    if (plate.get('version') != 3 or plate.get('body_frame') is not True
            or not isinstance(plate.get('body_id'), str) or not plate['body_id']):
        raise ValueError('A clipped two-window section needs a named solid plate.')
    return plate


def _owner_face(record, role, wall):
    return _plate_reference(record, wall) if role == 'plate-edge' else wall


def _valid_outer_roles(roles, clipped):
    if not clipped:
        return roles[0] == 'sector-start' and roles[-1] == 'sector-end'
    return (roles[0] in ('sector-start','plate-edge') and roles[-1] in ('sector-end','plate-edge')
            and 'plate-edge' in (roles[0], roles[-1]))


def validate_two_window_donors(record):
    wall = _wall_reference(record)
    roles = record.get('section_roles')
    topology = record.get('section_topology')
    if (not isinstance(roles, list) or len(roles) != 6
            or not _valid_outer_roles(roles, record.get('direction_mode') == TWO_WINDOW_PLATE_SECTION)
            or any(not isinstance(side, str) or side not in _WINDOW_SIDES for side in roles[1:-1])
            or topology != [{'closed': False, 'types': ['ELLIPSE']}] * 3):
        raise ValueError('Keep the ordered sector and window boundaries of three directed ellipse arcs.')
    donors = record.get(TWO_WINDOW_DONORS)
    if not isinstance(donors, dict) or donors.keys() != set(_SLOTS):
        raise ValueError('Every directed endpoint needs its original edge.')
    for slot, role in zip(_SLOTS, roles, strict=True):
        reference = donors[slot]
        owner = _owner_face(record, role, wall)
        if (not isinstance(reference, dict) or reference.get('version') != 3
                or reference.get('kind') != 'edge' or reference.get('body_frame') is not True
                or reference.get('track_survivors') is not False
                or any(reference.get(key) != owner.get(key) for key in ('feature_id', 'body_id'))):
            raise ValueError('Plate endpoint donors must remain strict edges on the original plate body.'
                             if role == 'plate-edge' else
                             'Endpoint donors must remain strict edges on the original cylinder body.')
        local = reference.get('local')
        expected = 'CIRCLE' if role in ('top', 'bottom') else 'LINE'
        if (not isinstance(local, dict) or local.get('version') != 2 or local.get('geometry') != expected
                or local.get('kind') != 'edge' or local.get('feature_id') != owner.get('feature_id')
                or not _point(local.get('center'))):
            raise ValueError('The exact body-local endpoint donor has the wrong geometry.')
        vertices = local.get('vertices')
        if (not isinstance(vertices, list) or len(vertices) != 2
                or not all(_point(point) for point in vertices) or vertices[0] == vertices[1]):
            raise ValueError('The exact endpoint donor must have two distinct finite vertices.')
    for i, slot in enumerate(_SLOTS):
        for j in range(i + 1, len(_SLOTS)):
            first, second = donors[slot], donors[_SLOTS[j]]
            if roles[i] == 'plate-edge' or roles[j] == 'plate-edge':
                # The two exterior slots may share one actual plate edge;
                # a separate solid's body-local coordinates cannot alias it.
                continue
            a, b = first['local'], second['local']
            same_witness = (a['geometry'] == b['geometry'] and sorted(a['vertices']) == sorted(b['vertices']))
            # Two transverse crossings of one circular rim are independent
            # slots. No other pair of slots shares a physical edge here.
            same_rim = (i, j) in ((1, 2), (3, 4)) and roles[i] == roles[j]
            if same_rim:
                if roles[i] not in ('top', 'bottom') or first != second:
                    raise ValueError('A repeated window rim must use the same exact circular donor.')
            elif same_witness:
                raise ValueError('Unrelated endpoint slots cannot share a cylinder donor edge.')


def resolve_two_window_witnesses(graph, link, branch, arc):
    """Prove both archived donors independently against their own live face."""
    if (link.get('direction_mode') not in TWO_WINDOW_SECTION_MODES or type(branch) is not int or not 1 <= branch <= 3
            or not isinstance(arc, cad.Edge) or not arc.is_valid
            or arc.is_closed or arc.geom_type != cad.GeomType.ELLIPSE):
        raise ValueError('Select a directed ellipse arc of an exact two-window section.')
    validate_two_window_donors(link)
    wall = _wall_reference(link)
    start = 2 * branch - 2
    slots = _SLOTS[start:start + 2]
    selected_roles = link['section_roles'][start:start + 2]
    owners = {}
    witnesses = []
    for t,(slot,role) in enumerate(zip(slots,selected_roles,strict=True)):
        owner = _owner_face(link,role,wall)
        feature = owner['feature_id']
        if feature not in owners:
            owners[feature] = live_witness_face(graph,owner)
        shape, names, face_edges = owners[feature]
        donor = link[TWO_WINDOW_DONORS][slot]
        edge = shape.edges()[_donor_index(donor, shape, names)]
        witnesses.append(prove_native_endpoint(edge,face_edges,arc.position_at(t)))
    return tuple(witnesses)


def two_window_link_geometry(link, faces, operands, *, creating):
    wall = _wall_reference(link)
    if link['direction_mode'] == TWO_WINDOW_PLATE_SECTION:
        _plate_reference(link, wall)
        parts = exact_plate_clipped_two_window_sector(*faces)
        ends = [(end.role.boundary, end.edge) for part in parts for end in (part.start, part.end)]
    else:
        parts = exact_two_window_sector_sections(*faces)
        ends = [endpoint for part in parts for endpoint in
                ((part.start.boundary,part.start_edge),(part.end.boundary,part.end_edge))]
    roles = [role for role, _ in ends]
    topology = [{'closed': False, 'types': ['ELLIPSE']} for _ in parts]
    if not creating:
        validate_two_window_donors(link)
        if roles != link['section_roles']:
            raise ValueError('A section endpoint crossed onto a different original boundary.'
                             if link['direction_mode'] == TWO_WINDOW_PLATE_SECTION else
                             'A section endpoint crossed onto a different original cylinder boundary.')
    donors = {} if creating else link[TWO_WINDOW_DONORS]
    for slot,(role,edge) in zip(_SLOTS,ends,strict=True):
        owner = _owner_face(link,role,wall)
        shape, names = operands[int(owner is link['target_face'])]
        if creating:
            donors[slot] = _pin_edge(edge,owner,shape,names)
            continue
        try:
            index = _donor_index(donors[slot], shape, names)
        except ValueError as exc:
            raise ValueError('An original cylindrical section donor edge is missing.') from exc
        if not shape.edges()[index].is_same(edge):
            raise ValueError('A different plate edge would replace a reviewed endpoint donor.'
                             if role == 'plate-edge' else
                             'A different cylinder edge would replace a reviewed endpoint donor.')
    if creating:
        link.update({TWO_WINDOW_DONORS:donors,'section_roles':roles,'section_topology':topology})
        validate_two_window_donors(link)

    from UI.model.sketch_links import LinkedSketchGeometry

    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{i}:1", part.edge)
                                      for i, part in enumerate(parts, 1)), (), spatial=True)


def check_two_window_section_repair(graph, original, replacement):
    """Keep the original directed donors on any deliberately retained body."""
    mode = original.get('direction_mode')
    if mode not in TWO_WINDOW_SECTION_MODES:
        return
    if replacement.get('direction_mode') != mode:
        raise ValueError('Relink must retain the exact two-window sector section mode.')
    validate_two_window_donors(original)
    validate_two_window_donors(replacement)
    roles = original['section_roles']
    if replacement['section_roles'] != roles:
        raise ValueError('Relink must preserve all original directed cylinder boundary roles.')
    old_wall, new_wall = _wall_reference(original), _wall_reference(replacement)
    old, new = original[TWO_WINDOW_DONORS], replacement[TWO_WINDOW_DONORS]
    for slot,role in zip(_SLOTS,roles,strict=True):
        old_owner = _owner_face(original,role,old_wall)
        new_owner = _owner_face(replacement,role,new_wall)
        feature = new_owner['feature_id']
        shape, names = graph.results.get(feature), graph.body_names.get(feature)
        if shape is None or names is None:
            raise ValueError('A selected section body is no longer available for repair.')
        if old_owner['body_id'] != new_owner['body_id']:
            # The replacement body supplies independent native witnesses.
            continue
        previous = old[slot]
        if previous['feature_id'] != feature:
            previous = {**previous, 'feature_id': feature, 'local': {**previous['local'], 'feature_id': feature}}
        try:
            expected = _donor_index(previous, shape, names)
            proposed = _donor_index(new[slot], shape, names)
        except ValueError as exc:
            raise ValueError('Relink cannot restore the original donor on this body.') from exc
        if expected != proposed:
            raise ValueError('Relink would switch a reviewed plate donor on the same body.'
                             if role == 'plate-edge' else
                             'Relink would switch a reviewed cylinder donor on the same body.')
