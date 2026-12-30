"""Coefficient-space certificates for changing an authored T-mesh.

The old and new knot vectors need not be nested. Their temporary common
refinement is only a comparison space and never becomes the saved cage.
"""
import numpy as np


_INEXACT = 'The original Form surface is not exactly representable in this T-mesh.'


def _local_basis(local, common):
    from UI.model.form_mosaic_joint_edit import _lift_delta

    # Keep the entire exterior and remove only skipped interior knots.
    # A single unit pole then represents the local five-knot function.
    old = tuple(k for k in common if k <= local[0] or k >= local[-1] or k in local)
    matches = [i for i in range(len(old) - 4) if old[i:i+5] == local]
    if len(matches) != 1:
        raise ValueError(_INEXACT)
    poles = tuple((float(i == matches[0]),) for i in range(len(old) - 4))
    return np.asarray([point[0] for point in _lift_delta(poles, old, common)])


def extraction_matrix(anchors, u, v):
    """Expand each local function in a containing tensor product basis."""
    ucache, vcache, columns = {}, {}, []
    for _, ku, kv, weight in anchors:
        if ku not in ucache:
            ucache[ku] = _local_basis(ku, u)
        if kv not in vcache:
            vcache[kv] = _local_basis(kv, v)
        columns.append(weight * np.outer(vcache[kv], ucache[ku]).ravel())
    return np.column_stack(columns)


def _union(old, new):
    return (0.,) * 4 + tuple(sorted(set(old[4:-4]) | set(new[4:-4]))) + (1.,) * 4


def lift_coefficients(rows, u, v, new_u, new_v):
    """Lift in both directions by Boehm insertion, keeping U fastest."""
    from UI.model.form_mosaic_joint_edit import _lift_delta

    first = tuple(_lift_delta(row, u, new_u) for row in rows)
    columns = tuple(_lift_delta(col, v, new_v) for col in zip(*first, strict=True))
    return np.asarray(tuple(zip(*columns, strict=True))).reshape((-1, 3))


def verify_surface(before, after):
    """Bound the XYZ error everywhere by the largest coefficient error."""
    u = _union(before.u_knots, after.u_knots)
    v = _union(before.v_knots, after.v_knots)
    old = lift_coefficients(before.native_rows, before.u_knots, before.v_knots, u, v)
    new = lift_coefficients(after.native_rows, after.u_knots, after.v_knots, u, v)
    if not np.all(np.linalg.norm(new - old, axis=1) <= 2.e-8):
        raise ValueError(_INEXACT)


def _basis(chart):
    if chart.t_mesh is not None:
        return [(a.index, a.u_knots, a.v_knots, a.weight) for a in chart.t_mesh.anchors]
    # Removing the last segment takes us back to the original regular cage.
    u, v = chart.u_knots, chart.v_knots
    return [((i, j), u[i:i+5], v[j:j+5], 1.)
            for j in range(len(v) - 4) for i in range(len(u) - 4)]


def transfer_offsets(before, offsets, after):
    """Re-express the displacement field without subtracting world positions.

    An index may denote a different vertex after an insertion. Only a pair
    of identical local knot vectors identifies an unchanged basis function.
    """
    u = _union(before.u_knots, after.u_knots)
    v = _union(before.v_knots, after.v_knots)
    source = [record for record in _basis(before) if record[0] in offsets]
    destination = _basis(after)
    by_knots = {(ku, kv): i for i, (_, ku, kv, _) in enumerate(destination)}
    moved = np.zeros((len(destination), 3))
    changed = []
    for key, ku, kv, weight in source:
        index = by_knots.get((ku, kv))
        if index is None:
            changed.append((key, ku, kv, weight))
        else:
            moved[index] = np.asarray(offsets[key]) * (weight / destination[index][3])

    if changed:
        old = extraction_matrix(changed, u, v)
        new = extraction_matrix(destination, u, v)
        field = old @ np.asarray([offsets[key] for key, *_ in changed])
        delta, _, rank, singular = np.linalg.lstsq(new, field, rcond=None)
        if rank != new.shape[1] or singular[-1] <= 1.e-8 * singular[0]:
            raise ValueError(_INEXACT)
        # Remove roundoff only relative to the displacement on each axis.
        # The residual must still pass even for a very small local edit.
        delta[abs(delta) <= 64 * np.finfo(float).eps * np.max(abs(delta), axis=0)] = 0.
        limit = np.minimum(1.e-9, 2.e-12 * np.max(abs(field), axis=0))
        if not np.all(abs(new @ delta - field) <= limit):
            raise ValueError(_INEXACT)
        moved += delta

    return {key: vector.tolist() for (key, *_), vector in zip(destination, moved, strict=True)
            if np.any(vector)}
