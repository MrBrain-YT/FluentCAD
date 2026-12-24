"""Conservative managed repair of an exact rectangular planar face projection."""
from math import isclose, isfinite

import build123d as cad

from UI.model.geometry_references import GeometryWitnessNotMatched, make_reference, resolve_reference

_TOL = 2.e-7


def _strict(reference, kind):
    return (isinstance(reference, dict) and reference.get('kind') == kind and reference.get('version') == 3
            and reference.get('body_frame') is True and reference.get('track_survivors') is False)


def is_managed_rectangular_face(link):
    return (link.get('operation') == 'project' and link.get('kind') == 'face'
            and _strict(link.get('reference'), 'face'))


def _axes_sides(edges, plane):
    """Map exact axis-aligned sides to (name, increasing local direction), never enumeration order."""
    if len(edges) != 4 or any(edge.geom_type != cad.GeomType.LINE for _, edge in edges):
        raise ValueError('Choose a single rectangular planar face or projection with exactly four straight sides.')
    rows = [(key, [tuple(plane.to_local_coords(edge.position_at(t))) for t in (0., 1.)])
            for key, edge in edges]
    minimum = tuple(min(point[axis] for _, points in rows for point in points) for axis in (0, 1))
    maximum = tuple(max(point[axis] for _, points in rows for point in points) for axis in (0, 1))
    if min(maximum[i] - minimum[i] for i in (0, 1)) <= 10 * _TOL:
        raise ValueError('The projected face boundary is degenerate.')
    sides = {}
    for key, (a, b) in rows:
        if max(abs(a[2]), abs(b[2])) > _TOL:
            raise ValueError('The projected boundary is not on the sketch plane.')
        constant = [axis for axis in (0, 1) if abs(a[axis] - b[axis]) <= _TOL]
        if len(constant) != 1:
            raise ValueError('The original and replacement rectangles must be aligned with the sketch axes.')
        axis, along = constant[0], 1 - constant[0]
        low, high = sorted((a[along], b[along]))
        if abs(low - minimum[along]) > _TOL or abs(high - maximum[along]) > _TOL:
            raise ValueError('Every rectangle side must run exactly from corner to corner.')
        side = 0 if max(abs(a[axis] - minimum[axis]), abs(b[axis] - minimum[axis])) <= _TOL else 1
        expected = minimum[axis] if side == 0 else maximum[axis]
        if max(abs(a[axis] - expected), abs(b[axis] - expected)) > _TOL or (axis, side) in sides:
            raise ValueError('The projection has ambiguous rectangle sides.')
        sides[axis, side] = key, b[along] > a[along]
    return sides


def _old_sides(link, plane):
    from UI.model.sketch_links import restore_sketch_geometry

    reference, anchors = link.get('reference'), link.get('anchors')
    descriptor = reference.get('local', reference) if isinstance(reference, dict) else None
    if (not isinstance(descriptor, dict) or descriptor.get('geometry') != 'PLANE'
            or descriptor.get('boundary_edges') != 4 or not isinstance(anchors, list) or len(anchors) != 4):
        raise ValueError('The last saved projection is not from a supported four-sided planar face.')
    saved = restore_sketch_geometry(link['fallback'], plane, link['id'])
    expected = {f"{link['id']}:{i}" for i in range(4)}
    if saved.points or saved.spatial or {name for name, _ in saved.edges} != expected:
        raise ValueError('The saved face boundary does not have four persistent edge identities.')
    return _axes_sides(saved.edges, plane)


def rectangular_face_relink_available(link, plane):
    try:
        _old_sides(link, plane)
    except (ValueError, RuntimeError, KeyError, TypeError):
        return False
    return True


def _face_edges(shape, face, plane):
    from UI.model.sketch_links import _project_edge

    if face.geom_type != cad.GeomType.PLANE or abs(face.normal_at().dot(plane.z_dir)) < 1. - 1.e-9:
        raise ValueError('Pick a planar rectangular face parallel to the sketch plane.')
    if face.inner_wires():
        raise ValueError('A replacement face with holes or multiple boundaries is not supported.')
    if len(face.edges()) != 4:
        raise ValueError('Pick a rectangular face with exactly four unsplit sides.')
    all_edges = list(shape.edges())
    results = []
    for edge in face.edges():
        indices = [i for i, candidate in enumerate(all_edges) if candidate.is_same(edge)]
        if len(indices) != 1 or edge.geom_type != cad.GeomType.LINE:
            raise ValueError('The picked face must have four uniquely identifiable straight boundary edges.')
        # Use the actual solid edge orientation, as the original Project Face does.
        projected = _project_edge(all_edges[indices[0]], plane)
        if not isinstance(projected, cad.Edge):
            raise ValueError('A replacement edge would collapse to a point.')
        results.append((indices[0], projected))
    return results


def _strict_reference(source_id, shape, kind, index, names):
    reference = make_reference(source_id, shape, kind, index, names, body_frame=True)
    reference['track_survivors'] = False
    if not _strict(reference, kind) or resolve_reference(
            reference, shape, source_id, tolerance=1.e-6, body_names=names) != index:
        raise ValueError('The replacement face and every edge must have a unique body-local identity.')
    return reference


def _resolved_face_edges(link, shape, names, plane):
    source = link['source_id']
    reference = link['reference']
    face_index = resolve_reference(reference, shape, source, tolerance=1.e-6, body_names=names)
    face = list(shape.faces())[face_index]
    return face, _face_edges(shape, face, plane)


def make_rectangular_face_replacement(original, source_id, shape, face_index, names, plane):
    """Prepare the exact picked face and assign its physical boundaries the old side IDs."""
    previous = _old_sides(original, plane)
    reference = _strict_reference(source_id, shape, 'face', face_index, names)
    link = {'id': original['id'], 'operation': 'project', 'kind': 'face', 'source_id': source_id,
            'reference': reference, 'fallback': original['fallback']}
    _, edges = _resolved_face_edges(link, shape, names, plane)
    new = _axes_sides(edges, plane)
    anchors = [None] * 4
    for side, (name, orientation) in previous.items():
        index, new_orientation = new[side]
        if orientation != new_orientation:
            raise ValueError('The selected face reverses an existing boundary direction.')
        label = int(name.rsplit(':', 1)[1])
        anchors[label] = _strict_reference(source_id, shape, 'edge', index, names)
    link['anchors'] = anchors
    return link, rebuild_rectangular_face_projection(link, shape, names, plane)


def rebuild_rectangular_face_projection(link, shape, names, plane):
    from UI.model.sketch_links import LinkedSketchGeometry

    previous = _old_sides(link, plane)
    _, raw = _resolved_face_edges(link, shape, names, plane)
    matches = dict(raw)
    result = []
    for label, anchor in enumerate(link['anchors']):
        if not _strict(anchor, 'edge') or anchor.get('body_id') != link['reference'].get('body_id'):
            raise ValueError('The rectangle edge no longer belongs to the selected named body.')
        index = resolve_reference(anchor, shape, link['source_id'], tolerance=1.e-6, body_names=names)
        if index not in matches:
            raise ValueError('A referenced edge is no longer a boundary of the selected face.')
        result.append((f"{link['id']}:{label}", matches[index]))
    if _axes_sides(result, plane) != previous:
        raise ValueError('Cannot keep the original rectangle boundary identities and directions.')
    return LinkedSketchGeometry(tuple(result), ())


ROUND_FACE_RELINK = 'round_face_relink'
ROUND_FACE_RELINK_ARCHIVE = 575
ROUND_FACE_SUPPORT = 'round_face_support'
ROUND_FACE_SUPPORT_ARCHIVE = 576
ROUND_FACE_MULTI_ARCHIVE = 577
_MAX_ROUND_BOUNDARIES = 5


_CONIC_EDGES = frozenset({cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE})
_CONIC_NAMES = frozenset(kind.name for kind in _CONIC_EDGES)


def _round_roles(edges, plane):
    """Identify complete native conics by outer-wire and unambiguous hole roles."""
    from UI.model.sketch_intersection_groups import _closed_conic, _nested_conic_chains

    if not 1 <= len(edges) <= _MAX_ROUND_BOUNDARIES:
        raise ValueError('Choose a face with complete conics and no more than four holes.')
    rings = []
    for key,edge in edges:
        native = _closed_conic(edge)
        if native is None:
            raise ValueError('Each round face boundary must be one complete native circle or ellipse.')
        radial = (edge.position_at(0.) - native.center).normalized()
        normal = radial.cross(edge.tangent_at(0.)).normalized()
        alignment = normal.dot(plane.z_dir)
        if abs(plane.to_local_coords(native.center).Z) > _TOL or abs(alignment) < 1. - 1.e-9:
            raise ValueError('The round projected boundary must lie on the sketch plane.')
        rings.append((native,key,alignment > 0.))
    rings.sort(key=lambda item:item[0].area_factor,reverse=True)
    outer,key,direction = rings[0]
    holes = rings[1:]
    roles = {'outer':(key,direction)}
    for inner,key,direction in holes:
        if _nested_conic_chains([(True,(outer.edge,)),(True,(inner.edge,))]) is None:
            raise ValueError('The inner conic must be strictly inside the outer conic without touching or crossing.')
        if len(holes) == 1:
            roles['inner'] = key,direction
            break
        offset = inner.center - outer.center
        u,v = offset.dot(plane.x_dir),offset.dot(plane.y_dir)
        margin = max(10*_TOL,outer.major*1.e-6)
        if min(abs(u),abs(v)) <= margin:
            raise ValueError('Hole centers must lie in separate quadrants away from the sketch axes through the face center.')
        role = ('right' if u > 0. else 'left', 'top' if v > 0. else 'bottom')
        if role in roles:
            raise ValueError('Hole centers must lie in separate quadrants away from the sketch axes through the face center.')
        roles[role] = key,direction
    for i,(a,_,_) in enumerate(holes):
        for b,_,_ in holes[:i]:
            gap = a.edge.distance_to(b.edge)
            if not isfinite(gap) or gap <= 10*_TOL or a.contains_center(b) or b.contains_center(a):
                raise ValueError('Holes in a replacement face must be separate and must not contain each other.')
    return roles


def _old_round_roles(link, plane):
    from UI.model.sketch_links import restore_sketch_geometry

    reference, anchors = link.get('reference'), link.get('anchors')
    descriptor = reference.get('local', reference) if isinstance(reference,dict) else None
    if (not isinstance(descriptor,dict) or descriptor.get('geometry') != 'PLANE'
            or not isinstance(anchors,list) or not 1 <= len(anchors) <= _MAX_ROUND_BOUNDARIES
            or descriptor.get('boundary_edges') != len(anchors)):
        raise ValueError('The last saved projection is not a supported disk or annulus.')
    saved = restore_sketch_geometry(link['fallback'],plane,link['id'])
    if (saved.spatial or saved.points or len(saved.edges) != len(anchors)
            or {name for name,_ in saved.edges} != {f"{link['id']}:{i}" for i in range(len(anchors))}):
        raise ValueError('The saved round boundaries need persistent identities.')
    return _round_roles(saved.edges,plane)


def _named_round_body(shape, names, reference):
    candidates = list(shape.solids())
    owners = [i for i,name in enumerate(names or ()) if name == reference.get('body_id')]
    if len(owners) != 1 or owners[0] >= len(candidates):
        raise ValueError('The reviewed round face body is no longer uniquely identifiable.')
    return candidates[owners[0]]


def _cap_plane(face):
    direction = face.normal_at()
    return [*direction, direction.dot(face.center())]


def _validated_cap_plane(data):
    if (not isinstance(data,list) or len(data) != 4
            or any(type(value) not in (int,float) or not isfinite(value) or abs(value) > 1.e6 for value in data)
            or abs(cad.Vector(data[:3]).length-1.) > 1.e-9):
        raise ValueError('Invalid round face plane witness.')
    return cad.Vector(data[:3]), data[3]


def _round_face_index(link, shape, names):
    reference = link['reference']
    try:
        return resolve_reference(reference,shape,link['source_id'],tolerance=1.e-6,body_names=names)
    except GeometryWitnessNotMatched:
        if ROUND_FACE_SUPPORT not in link:
            raise
    # An eccentric hole shifts the face centroid after a resize. Retain
    # the cap only on the same named body, unchanged topology and fixed
    # local support plane. Never choose by distance or traversal order.
    from UI.model.geometry_references import _topology

    body = _named_round_body(shape,names,reference)
    local = body.located(cad.Location())
    descriptor = reference['local']
    expected, offset = _validated_cap_plane(link[ROUND_FACE_SUPPORT])
    if _topology(local) != descriptor['topology']:
        raise ValueError('The reviewed round face body changed topology.')
    matches = []
    for i, face in enumerate(local.faces()):
        if face.geom_type != cad.GeomType.PLANE or len(face.edges()) != descriptor['boundary_edges']:
            continue
        if ((face.normal_at()-expected).length <= 1.e-9
                and isclose(face.center().dot(expected),offset,abs_tol=_TOL,rel_tol=0.)):
            matches.append(i)
    if len(matches) != 1:
        raise ValueError('The local support plane no longer identifies one round face.')
    face = body.faces()[matches[0]]
    matches = [i for i,candidate in enumerate(shape.faces()) if candidate.is_same(face)]
    if len(matches) != 1:
        raise ValueError('The round face is missing or shared ambiguously.')
    return matches[0]


def _round_face_edges(link, shape, names, plane):
    from UI.model.sketch_links import _project_edge

    face_index = _round_face_index(link,shape,names)
    face = shape.faces()[face_index]
    if face.geom_type != cad.GeomType.PLANE or abs(face.normal_at().dot(plane.z_dir)) < 1. - 1.e-9:
        raise ValueError('Pick a planar round face parallel to the sketch plane.')
    inner = face.inner_wires()
    wires = [face.outer_wire(), *inner]
    if len(wires) > _MAX_ROUND_BOUNDARIES or any(len(wire.edges()) != 1 for wire in wires):
        raise ValueError('Pick a planar face with unsplit conics and at most four holes.')
    all_edges = shape.edges()
    matches = []
    for wire in wires:
        edge, = wire.edges()
        indices = [i for i, candidate in enumerate(all_edges) if candidate.is_same(edge)]
        if len(indices) != 1 or edge.geom_type not in _CONIC_EDGES or not edge.is_closed:
            raise ValueError('Each round face boundary needs a uniquely identifiable complete circle or ellipse.')
        index, = indices
        projected = _project_edge(all_edges[index], plane)
        if not isinstance(projected,cad.Edge):
            raise ValueError('A round face boundary collapsed instead of projecting.')
        matches.append((index, projected))
    roles = _round_roles(matches,plane)
    if roles['outer'][0] != matches[0][0]:
        raise ValueError('The projected conics do not preserve the outer and inner wire roles.')
    return dict(matches), roles


def is_managed_round_face(link):
    return (link.get(ROUND_FACE_RELINK) is True and link.get('operation') == 'project'
            and link.get('kind') == 'face' and _strict(link.get('reference'),'face'))


def validate_round_face_relink(link):
    if ROUND_FACE_RELINK not in link and ROUND_FACE_SUPPORT not in link:
        return
    anchors = link.get('anchors')
    if (not is_managed_round_face(link) or not isinstance(anchors,list) or not 1 <= len(anchors) <= _MAX_ROUND_BOUNDARIES
            or not isinstance(link.get('fallback'),dict)
            or any(not _strict(anchor,'edge') or anchor.get('body_id') != link['reference'].get('body_id')
                   or anchor.get('feature_id') != link.get('source_id')
                   or not isinstance(local := anchor.get('local'),dict) or local.get('geometry') not in _CONIC_NAMES
                   or local.get('version') != 2 or local.get('kind') != 'edge'
                   for anchor in anchors)
            or any(anchor == prior for i,anchor in enumerate(anchors) for prior in anchors[:i])):
        raise ValueError('Invalid managed round face projection.')
    if len(anchors) > 2 and ROUND_FACE_SUPPORT not in link:
        raise ValueError('The reviewed holes require a body-local support plane.')
    if ROUND_FACE_SUPPORT in link:
        direction,_ = _validated_cap_plane(link[ROUND_FACE_SUPPORT])
        face = link['reference'].get('local')
        if (not isinstance(face,dict) or face.get('geometry') != 'PLANE'
                or not isinstance(face.get('topology'),dict) or face.get('boundary_edges') != len(anchors)
                or not isinstance(normal := face.get('normal'),list)):
            raise ValueError('Invalid round face plane witness.')
        normal,_ = _validated_cap_plane([*normal,0.])
        if (direction-normal).length > 1.e-9:
            raise ValueError('Invalid round face plane witness.')


def make_round_face_replacement(original, source_id, shape, face_index, names, plane):
    previous = _old_round_roles(original, plane)
    reference = _strict_reference(source_id,shape,'face',face_index,names)
    link = {'id':original['id'], 'operation':'project', 'kind':'face', 'source_id':source_id,
            'reference':reference, 'fallback':original['fallback'], ROUND_FACE_RELINK:True}
    _, roles = _round_face_edges(link,shape,names,plane)
    if roles.keys() != previous.keys():
        raise ValueError('Relink must preserve the original boundary count and each geometric hole role.')
    anchors = [None]*len(previous)
    for role,(name,direction) in previous.items():
        index,new_direction = roles[role]
        if direction != new_direction:
            raise ValueError('The selected face reverses an existing circular boundary direction.')
        anchors[int(name.rsplit(':',1)[1])] = _strict_reference(source_id,shape,'edge',index,names)
    link['anchors'] = anchors
    body = _named_round_body(shape,names,reference)
    target = shape.faces()[face_index]
    selected, = [i for i,face in enumerate(body.faces()) if face.is_same(target)]
    link[ROUND_FACE_SUPPORT] = _cap_plane(body.located(cad.Location()).faces()[selected])
    return link,rebuild_round_face_projection(link,shape,names,plane)


def rebuild_round_face_projection(link, shape, names, plane):
    from UI.model.sketch_links import LinkedSketchGeometry

    validate_round_face_relink(link)
    previous = _old_round_roles(link,plane)
    raw, roles = _round_face_edges(link,shape,names,plane)
    if roles.keys() != previous.keys():
        raise ValueError('The selected face no longer has the same round boundaries.')
    edges = []
    for role, (label,direction) in previous.items():
        index,new_direction = roles[role]
        anchor = link['anchors'][int(label.rsplit(':',1)[1])]
        try:
            witnessed = resolve_reference(anchor,shape,link['source_id'],tolerance=1.e-6,body_names=names)
        except GeometryWitnessNotMatched:
            if len(roles) > 2 and role != 'outer':
                raise
            # A changed radius can move the seam relative to the body bounds.
            # Only the already identified face's proven inner/outer wire role
            # can replace that witness, never a nearby edge or an ambiguous match.
            witnessed = index
        if (witnessed != index or direction != new_direction
                or raw[index].geom_type.name != anchor['local']['geometry']):
            raise ValueError('Cannot preserve the original round boundary identities and directions.')
        edges.append((label,raw[index]))
    if _round_roles(edges,plane) != previous:
        raise ValueError('Cannot preserve the original round boundary identities and directions.')
    return LinkedSketchGeometry(tuple(edges), ())


def reviewed_face_relink_available(link, plane):
    if rectangular_face_relink_available(link,plane):
        return True
    try:
        _old_round_roles(link,plane)
    except (ValueError,RuntimeError,KeyError,TypeError):
        return False
    return True


def make_reviewed_face_replacement(original, source_id, shape, face_index, names, plane):
    builder = (make_rectangular_face_replacement if rectangular_face_relink_available(original,plane)
               else make_round_face_replacement)
    return builder(original,source_id,shape,face_index,names,plane)
