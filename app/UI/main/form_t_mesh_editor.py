"""Editable control net. Element identities are ordered tuples of original anchors."""

from collections import defaultdict
from math import atan2

from UI.model.form_plane import form_chart
from UI.model.form_plane_t_mesh import move_t_mesh_anchors


def cage_faces(edges):
    """Walk the left side of each directed edge in *index* space.

    The positive knot cells omit the clamped outer control strips. Following
    the actual skeleton also keeps intermediate T vertices on a face boundary
    and works for arbitrarily displaced control points.
    """
    neighbours = defaultdict(list)
    for a, b in edges:
        neighbours[a].append(b)
        neighbours[b].append(a)
    following = {}
    for (x, y), ring in neighbours.items():
        ring.sort(key=lambda point: atan2(point[1] - y, point[0] - x))
        for i, previous in enumerate(ring):
            following[previous, (x, y)] = ring[i - 1]
    faces = []
    while following:
        start = a, b = next(iter(following))
        face = []
        while True:
            face.append(a)
            a, b = b, following.pop((a, b))
            if (a, b) == start:
                break
        area = sum(x * v - y * u for (x, y), (u, v) in zip(face, face[1:] + face[:1]))
        if area > 0:  # discard the exterior walk
            i = face.index(min(face))
            faces.append(tuple(face[i:] + face[:i]))
    return tuple(sorted(faces))


def selected_anchors(elements):
    """Deduplicate shared endpoints without changing the displayed order."""
    return tuple(dict.fromkeys(key for element in elements for key in element))


def knot_at_percent(knots, percent):
    """Keep the original knot identity through an eight-decimal percentage field."""
    return next((k for k in knots if abs(k * 100. - percent) <= 5.1e-9), percent / 100.)


def split_face(chart, face, axis):
    """Bisect a positive-area cage face along an actual U or V interval."""
    u, v = chart.u_knots, chart.v_knots
    positions = [(u[i], v[j]) if axis == 'u' else (v[j], u[i]) for i, j in face]
    along, cross = zip(*positions)
    if min(along) == max(along) or min(cross) == max(cross):
        raise ValueError('Choose a face inside the knot domain.')
    return {'axis': axis, 'at': (min(cross) + max(cross)) / 2.,
            'from': min(along), 'to': max(along)}


def subdivision_lines(args, chart, selection):
    """Split all selected cells in U and V as one table of knot lines."""
    from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH
    from UI.model.form_t_repair_lines import merge_lines

    if not selection or any(len(face) < 4 for face in selection):
        raise ValueError('Select internal faces of a T-mesh.')
    lines = list(args.get(FORM_PLANE_T_MESH, {}).get('segments', []))
    for face in selection:
        lines.extend(split_face(chart, face, axis) for axis in 'uv')
    return merge_lines(lines)


def segment_for_edge(chart, segments, edge):
    (i, j), (k, m) = edge
    axis = 'u' if j == m else 'v'
    along, at = (chart.u_knots, chart.v_knots[j]) if axis == 'u' else (chart.v_knots, chart.u_knots[i])
    start, stop = (i, k) if axis == 'u' else (j, m)
    for index, item in enumerate(segments):
        if (item['axis'] == axis and item['at'] == at
                and item['from'] <= along[start] and along[stop] <= item['to']):
            return index
    return None


def transform_selection(args, elements, translation, axis='z', degrees=0., factor=1.):
    """Apply one simultaneous local similarity, then validate the whole net."""
    from UI.model.form_t_repair import move_draft

    keys = selected_anchors(elements)
    if not degrees and factor == 1.:
        return move_t_mesh_anchors(args, keys, translation)
    # Share the exact center and per-anchor changes with repair. Validating
    # after each anchor would reject some valid simultaneous rotations.
    result = move_draft(args, keys, translation, axis=axis, degrees=degrees, factor=factor)
    form_chart(result)
    return result
