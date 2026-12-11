"""Conservative managed repair of an exact rectangular planar face projection."""
import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference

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
