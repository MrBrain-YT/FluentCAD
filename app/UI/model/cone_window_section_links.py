"""Archived directed cone-sector donor edges for one or two original windows."""
import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.convex_surface_stitch import convex_planar_boundary
from UI.model.exact_cone_window_section import exact_cone_two_window_sections, exact_cone_window_sections
from UI.model.exact_cone_window_plate_clipped import exact_plate_clipped_cone_windows
from UI.model.native_section_owner_references import (
    donor_index, finite_point, live_witness_face, pin_edge, prove_native_endpoint, reference_kind,
)
from UI.model.sketch_conical_opening_point import conical_openings_with_wires
from UI.model.surface_body import SurfaceBody


CONE_WINDOW_SECTION = 'intersection_exact_cone_sector_window'
CONE_TWO_WINDOW_SECTION = 'intersection_exact_cone_sector_two_windows'
CONE_CLIPPED_WINDOW_SECTION = 'intersection_exact_cone_sector_window_plate_clipped'
CONE_CLIPPED_TWO_WINDOW_SECTION = 'intersection_exact_cone_sector_two_windows_plate_clipped'
CONE_WINDOW_ARCHIVE = 830
CONE_TWO_WINDOW_ARCHIVE = 831
CONE_CLIPPED_WINDOW_ARCHIVE = 832
CONE_CLIPPED_TWO_WINDOW_ARCHIVE = 833
CONE_WINDOW_SECTION_MODES = (CONE_WINDOW_SECTION,CONE_TWO_WINDOW_SECTION)
CONE_CLIPPED_WINDOW_MODES = (CONE_CLIPPED_WINDOW_SECTION,CONE_CLIPPED_TWO_WINDOW_SECTION)
CONE_WINDOW_LINK_MODES = (*CONE_WINDOW_SECTION_MODES,*CONE_CLIPPED_WINDOW_MODES)
CONE_ENDPOINT_DONORS = 'section_cone_endpoint_donors'

_RIM_ROLES = {'window-first-rim','window-last-rim'}
_SIDE_ROLES = {'window-start-rail','window-end-rail'}
_FIRST_SLOTS = ('sector-start','first-entry','first-exit')
_SECOND_SLOTS = ('second-entry','second-exit')


def _slots(mode):
    if mode in (CONE_WINDOW_SECTION,CONE_CLIPPED_WINDOW_SECTION):
        return (*_FIRST_SLOTS,'sector-end')
    if mode in (CONE_TWO_WINDOW_SECTION,CONE_CLIPPED_TWO_WINDOW_SECTION):
        return (*_FIRST_SLOTS,*_SECOND_SLOTS,'sector-end')
    raise ValueError('Choose an exact conical window section mode.')


def _cone_reference(link):
    references = (link.get('source_face'),link.get('target_face'))
    if {reference_kind(ref) for ref in references} != {'CONE','PLANE'}:
        raise ValueError('The conical ellipse section needs a cone sector and a planar plate.')
    cone = next(ref for ref in references if reference_kind(ref) == 'CONE')
    if (cone.get('version') != 3 or cone.get('body_frame') is not True
            or not isinstance(cone.get('body_id'),str) or not cone['body_id']):
        raise ValueError('The conical sector must belong to a named solid body.')
    return cone


def _plate_reference(link, cone):
    plate = link['target_face'] if cone is link['source_face'] else link['source_face']
    if (plate.get('version') != 3 or plate.get('body_frame') is not True
            or not isinstance(plate.get('body_id'),str) or not plate['body_id']
            or plate['body_id'] == cone['body_id']):
        raise ValueError('A clipped conical section needs a separate named solid plate.')
    return plate


def _endpoint_face(link, cone, role):
    return _plate_reference(link,cone) if role == 'plate-edge' else cone


def _outer_roles_valid(roles, mode):
    if mode not in CONE_CLIPPED_WINDOW_MODES:
        return roles[0] == 'sector-start' and roles[-1] == 'sector-end'
    return ('plate-edge' in (roles[0],roles[-1])
            and roles[0] in ('sector-start','plate-edge') and roles[-1] in ('sector-end','plate-edge'))


def _validate_donor(donor, owner, role):
    if (not isinstance(donor,dict) or donor.get('version') != 3 or donor.get('kind') != 'edge'
            or donor.get('body_frame') is not True or donor.get('track_survivors') is not False
            or any(donor.get(key) != owner.get(key) for key in ('feature_id','body_id'))):
        raise ValueError('A clipped section donor must be a strict edge on the original plate body.'
                         if role == 'plate-edge' else
                         'A conical section donor must be a strict edge on the original cone body.')
    body_frame = donor.get('local')
    expected = 'CIRCLE' if role in _RIM_ROLES else 'LINE'
    if (not isinstance(body_frame,dict) or body_frame.get('version') != 2 or body_frame.get('kind') != 'edge'
            or body_frame.get('feature_id') != owner.get('feature_id') or body_frame.get('geometry') != expected
            or not finite_point(body_frame.get('center'))):
        raise ValueError('A conical section donor has the wrong body-local native geometry.')
    vertices = body_frame.get('vertices')
    if (not isinstance(vertices,list) or len(vertices) != 2 or not all(finite_point(p) for p in vertices)
            or vertices[0] == vertices[1]):
        raise ValueError('A conical section donor requires two different finite vertices.')


def validate_cone_window_donors(link):
    cone = _cone_reference(link)
    mode = link.get('direction_mode')
    slots = _slots(mode)
    roles = link.get('section_roles')
    topology = link.get('section_topology')
    if (not isinstance(roles,list) or len(roles) != len(slots)
            or not _outer_roles_valid(roles,mode)
            or any(not isinstance(role,str) or role not in _RIM_ROLES | _SIDE_ROLES for role in roles[1:-1])
            or topology != [{'closed':False,'types':['ELLIPSE']}]*(len(slots)//2)):
        raise ValueError('Keep all directed ellipse slots on the same cone sides and window boundaries.')
    donors = link.get(CONE_ENDPOINT_DONORS)
    if not isinstance(donors,dict) or donors.keys() != set(slots):
        raise ValueError('Every cone section slot needs its reviewed native edge donor.')
    for slot,role in zip(slots,roles,strict=True):
        _validate_donor(donors[slot],_endpoint_face(link,cone,role),role)
    for i,slot in enumerate(slots):
        first = donors[slot]
        for j in range(i+1,len(slots)):
            second = donors[slots[j]]
            a,b = first['local'],second['local']
            equal = a['geometry'] == b['geometry'] and sorted(a['vertices']) == sorted(b['vertices'])
            if 'plate-edge' in (roles[i],roles[j]):
                if roles[i] == roles[j] and equal and first != second:
                    raise ValueError('Two slots on one plate edge must have the same exact donor.')
                continue
            if (i,j) in ((1,2),(3,4)) and roles[i] == roles[j]:
                if roles[i] not in _RIM_ROLES or first != second:
                    raise ValueError('Two slots on one cone rim must have the same exact donor.')
            elif equal:
                raise ValueError('Unrelated conical endpoint slots cannot share the same donor.')


def cone_window_link_geometry(link, faces, operands, *, creating):
    cone = _cone_reference(link)
    mode = link['direction_mode']
    slots = _slots(mode)
    clipped = mode in CONE_CLIPPED_WINDOW_MODES
    if clipped:
        _plate_reference(link,cone)
        arcs = exact_plate_clipped_cone_windows(*faces,count=len(slots)//2-1)
    else:
        solve = exact_cone_window_sections if mode == CONE_WINDOW_SECTION else exact_cone_two_window_sections
        arcs = solve(*faces)
    owners = [(end,edge) for arc in arcs for end,edge in ((arc.start,arc.start_edge),(arc.end,arc.end_edge))]
    roles = [role for role,_ in owners]
    topology = [{'closed':False,'types':['ELLIPSE']} for _ in arcs]
    if not creating:
        validate_cone_window_donors(link)
        if roles != link['section_roles']:
            raise ValueError('A conical section endpoint crossed onto a different original boundary.'
                             if clipped else
                             'A conical section endpoint crossed onto a different original cone boundary.')
    donors = {} if creating else link[CONE_ENDPOINT_DONORS]
    for slot,(role,edge) in zip(slots,owners,strict=True):
        owner = _endpoint_face(link,cone,role)
        shape,names = operands[int(owner is link['target_face'])]
        if creating:
            donors[slot] = pin_edge(edge,owner,shape,names)
            continue
        try:
            index = donor_index(donors[slot],shape,names)
        except ValueError as exc:
            raise ValueError('The original conical section donor edge could not be found.') from exc
        if not shape.edges()[index].is_same(edge):
            raise ValueError('A different plate edge would replace the reviewed conical endpoint donor.'
                             if role == 'plate-edge' else
                             'A different cone edge would replace the reviewed endpoint donor.')
    if creating:
        link.update({CONE_ENDPOINT_DONORS:donors,'section_roles':roles,'section_topology':topology})
        validate_cone_window_donors(link)

    from UI.model.sketch_links import LinkedSketchGeometry

    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{i}:1",arc.edge)
                                      for i,arc in enumerate(arcs,1)),(),spatial=True)

def cone_window_support_role(face, *, named_solid, mode):
    """Filter eligible supports before evaluating a proposed directed section."""
    count = len(_slots(mode)) // 2 - 1
    try:
        if face.geom_type == cad.GeomType.CONE and named_solid:
            _,_,_,full,openings = conical_openings_with_wires(face,count)
            if not full and len(openings) == count:
                return 'sector'
        if face.geom_type == cad.GeomType.PLANE and (named_solid or mode not in CONE_CLIPPED_WINDOW_MODES):
            convex_planar_boundary(SurfaceBody(face))
            return 'plate'
    except (ValueError,RuntimeError,Standard_Failure):
        return None
    return None


def resolve_cone_window_witnesses(graph, link, branch, arc):
    slots = _slots(link.get('direction_mode'))
    if (type(branch) is not int or not 1 <= branch <= len(slots)//2
            or not isinstance(arc,cad.Edge) or not arc.is_valid
            or arc.is_closed or arc.geom_type != cad.GeomType.ELLIPSE):
        raise ValueError('Select a directed ellipse arc of an exact conical window section.')
    validate_cone_window_donors(link)
    cone = _cone_reference(link)
    start = 2*(branch-1)
    witnesses = []
    for end,slot in enumerate(slots[start:start+2]):
        owner = _endpoint_face(link,cone,link['section_roles'][start+end])
        shape,names,face_edges = live_witness_face(graph,owner)
        donor = link[CONE_ENDPOINT_DONORS][slot]
        edge = shape.edges()[donor_index(donor,shape,names)]
        witnesses.append(prove_native_endpoint(edge,face_edges,arc.position_at(end)))
    return tuple(witnesses)


def check_cone_window_repair(graph, original, replacement, geometry):
    mode = original.get('direction_mode')
    if mode not in CONE_WINDOW_LINK_MODES:
        return
    if replacement.get('direction_mode') != mode:
        raise ValueError('Relink must retain the exact conical window section mode.')
    validate_cone_window_donors(original)
    validate_cone_window_donors(replacement)
    if replacement['section_roles'] != original['section_roles']:
        raise ValueError('Relink must retain every original conical endpoint role.')
    old_cone,new_cone = map(_cone_reference,(original,replacement))
    resolved = {}
    for slot,role in zip(_slots(mode),original['section_roles'],strict=True):
        old_owner = _endpoint_face(original,old_cone,role)
        new_owner = _endpoint_face(replacement,new_cone,role)
        feature = new_owner['feature_id']
        if feature not in resolved:
            resolved[feature] = live_witness_face(graph,new_owner)
        shape,names,_ = resolved[feature]
        new = replacement[CONE_ENDPOINT_DONORS][slot]
        proposed = donor_index(new,shape,names)
        if old_owner['body_id'] != new_owner['body_id']:
            continue
        old = original[CONE_ENDPOINT_DONORS][slot]
        if old['feature_id'] != feature:
            old = {**old,'feature_id':feature,'local':{**old['local'],'feature_id':feature}}
        try:
            expected = donor_index(old,shape,names)
        except ValueError as exc:
            raise ValueError('Relink cannot restore the original conical donor on this body.') from exc
        if expected != proposed:
            raise ValueError('Relink would switch a reviewed donor on the same plate body.'
                             if role == 'plate-edge' else
                             'Relink would switch a reviewed conical donor on the same body.')
    for branch,(name,arc) in enumerate(geometry.edges,1):
        if name != f"{replacement['id']}:section:{branch}:1":
            raise ValueError('Relink must review the conical arcs in their original directed order.')
        resolve_cone_window_witnesses(graph,replacement,branch,arc)
