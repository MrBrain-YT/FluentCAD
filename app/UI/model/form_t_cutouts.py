"""Persistent internal contours in the UV space of an editable T-mesh."""
from copy import deepcopy
import math

from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH, T_MESH_HOLES


def edit_cutouts(args, holes):
    """Replace all contours transactionally. Removing the last one restores the B72 recipe."""
    from UI.model.form_plane import form_chart
    from UI.model.form_t_trim import validate_holes

    if not isinstance(args, dict) or FORM_PLANE_T_MESH not in args:
        raise ValueError('Insert a partial T-mesh line first.')
    result = deepcopy(args)
    clean = validate_holes(holes)
    if clean:
        result[T_MESH_HOLES] = clean
    else:
        result.pop(T_MESH_HOLES, None)
    form_chart(result)
    return result


def selected_contours(chart, faces):
    """Walk the external boundary of selected original cells, cancelling shared edges.

    A long side facing multiple cells contains all intervening T-junctions.
    Use original knot indices until all internal edges have been removed.
    """
    if not faces or chart.t_mesh is None:
        raise ValueError('Select internal faces of a T-mesh.')
    pending = set()
    edges = {tuple(sorted(pair)) for pair in chart.t_mesh.edges}
    for face in faces:
        if len(face) < 4 or len(set(face)) != len(face):
            raise ValueError('Select internal faces of a T-mesh.')
        for a, b in zip(face, face[1:] + face[:1]):
            if (tuple(sorted((a, b))) not in edges or (a, b) in pending
                    or not (0 < chart.u_knots[a[0]] < 1 and 0 < chart.v_knots[a[1]] < 1)):
                raise ValueError('Keep cutouts strictly inside the knot domain.')
            if (b, a) in pending:
                pending.remove((b, a))
            else:
                pending.add((a, b))
    links = dict(pending)
    if not links or len(links) != len(pending) or set(links) != set(links.values()):
        raise ValueError('Selected regions must not touch only at a corner.')
    rings = []
    while links:
        first = key = min(links)
        loop = []
        while True:
            loop.append(key)
            key = links.pop(key)
            if key == first:
                break
        ring = []
        for i, (x, y) in enumerate(loop):
            left, right = loop[i - 1], loop[(i + 1) % len(loop)]
            if left[0] != right[0] and left[1] != right[1]:
                ring.append([chart.u_knots[x], chart.v_knots[y]])
        rings.append(ring)
    return rings


def matching_trims(original, candidate):
    """Check all actual wires, including UV traces, separately from the tensor basis."""
    from UI.model.form_t_trim import _inspect

    _, original_pose, expected = _inspect(original)
    _, actual_pose, found = _inspect(candidate)
    return (expected == found and original_pose.IsEqual(actual_pose)
            and math.isclose(original.area, candidate.area, rel_tol=1.e-10, abs_tol=1.e-10))
