"""One exact orthogonal pair of local Form Plane edits, in a common tensor chart."""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass


FORM_PLANE_LOCAL_CROSS = 'local_cross'
FORM_PLANE_LOCAL_CROSS_ARCHIVE = 764


@dataclass(frozen=True)
class LocalFormCross:
    row: int
    column: int
    u_at: float
    v_at: float
    support_u: tuple[float, float]
    support_v: tuple[float, float]
    u_weights: tuple[float, ...]
    v_weights: tuple[float, ...]
    row_offsets: tuple
    column_offsets: tuple


def _local_sequence(raw, along, transverse, span, name):
    from UI.model.form_plane import DEGREE, MAX_SPANS, MIN_KNOT_GAP, _numbers

    if not isinstance(raw, dict) or set(raw) != {'index', 'at', 'offsets_xyz'}:
        raise ValueError('Each crossing edit needs a coarse sequence index, one knot and its refined XYZ offsets.')
    index = raw['index']
    if type(index) is not int or not 0 <= index < len(transverse) - DEGREE - 1:
        raise ValueError('Choose a valid coarse row and column for the local crossing.')
    at, = _numbers([raw['at']], 1, 1., f'crossing {name} station')
    if (not MIN_KNOT_GAP < at < 1. - MIN_KNOT_GAP or min(abs(at - value) for value in along) <= MIN_KNOT_GAP
            or len(along) - (2 * DEGREE + 1) >= MAX_SPANS):
        raise ValueError('Choose separated internal U/V knots and keep at most eight spans per direction.')
    support = transverse[index], transverse[index + DEGREE + 1]
    if support == (0., 1.):
        raise ValueError('Each crossing edit needs local support rather than spanning the whole surface.')
    values = raw['offsets_xyz']
    if not isinstance(values, (tuple, list)) or len(values) != len(along) - DEGREE:
        raise ValueError('Enter one XYZ offset for each refined crossing pole.')
    offsets = []
    for value in values:
        dx, dy, dz = _numbers(value, 3, 100000., f'crossing {name} pole XYZ offset')
        if abs(dz) > 10. * span:
            raise ValueError('The crossing pole height is outside the supported range.')
        offsets.append((dx, dy, dz))
    return index, at, support, tuple(offsets)


def _unit_lift(knots, at, length, active):
    from UI.model.form_plane import _insert_row

    scalar = tuple((1.,) if i == active else (0.,) for i in range(length))
    return tuple(value[0] for value in _insert_row(knots, scalar, at))


def _with_knot(knots, at):
    k = bisect_right(knots, at)
    return (*knots[:k], at, *knots[k:])


def refine_form_cross(spec, base, u, v, spans):
    """Lift the coarse net and superpose both changes in the original XYZ frame."""
    from UI.model.form_plane import _insert_row

    if not isinstance(spec, dict) or set(spec) != {'row', 'column'}:
        raise ValueError('A local Form crossing needs exactly one U row and one V column.')
    span = min(spans)
    row, u_at, support_v, row_offsets = _local_sequence(spec['row'], u, v, span, 'U')
    column, v_at, support_u, column_offsets = _local_sequence(spec['column'], v, u, span, 'V')

    # The independent additive fields have bases B(row,V) and B(column,U).
    # Lift those single coarse bases into the orthogonal refined vectors
    # rather than changing both arrays at a guessed shared control index.
    u_weights = _unit_lift(u, u_at, len(base[0]), column)
    v_weights = _unit_lift(v, v_at, len(base), row)
    lifted_u = tuple(_insert_row(u, poles, u_at) for poles in base)
    lifted = tuple(zip(*(_insert_row(v, poles, v_at) for poles in zip(*lifted_u, strict=True)), strict=True))
    result = tuple(tuple(tuple(value + a * row_delta + b * col_delta
                               for value, row_delta, col_delta in zip(point, row_edit, column_edit, strict=True))
                         for point, row_edit, b in zip(row_poles, row_offsets, u_weights, strict=True))
                   for row_poles, column_edit, a in zip(lifted, column_offsets, v_weights, strict=True))
    return (_with_knot(u, u_at), _with_knot(v, v_at), result,
            LocalFormCross(row, column, u_at, v_at, support_u, support_v,
                           u_weights, v_weights, row_offsets, column_offsets))


def insert_form_local_cross(args, *, row, u_at, column, v_at):
    """Start the two local refinements without changing the existing surface."""
    from UI.model.form_plane import CROSS_REFINEMENT_CONFLICTS, form_chart

    if (CROSS_REFINEMENT_CONFLICTS | {FORM_PLANE_LOCAL_CROSS}) & args.keys():
        raise ValueError('A local Form crossing needs a regular cage without any other refinement or crease.')
    source = form_chart(args)
    result = deepcopy(args)
    result[FORM_PLANE_LOCAL_CROSS] = {
        'row': {'index': row, 'at': u_at, 'offsets_xyz': [[0., 0., 0.] for _ in range(len(source.control_rows[0]) + 1)]},
        'column': {'index': column, 'at': v_at, 'offsets_xyz': [[0., 0., 0.] for _ in range(len(source.control_rows) + 1)]},
    }
    form_chart(result)
    return result


def set_form_cross_pole(args, axis, index, offset):
    """Replace one authored offset, proving both contributions together."""
    from UI.model.form_plane import _numbers, form_chart

    if axis not in ('row', 'column') or FORM_PLANE_LOCAL_CROSS not in args:
        raise ValueError('Choose a refined crossing row or column.')
    source = form_chart(args)
    info = source.local_cross
    values = info.row_offsets if axis == 'row' else info.column_offsets
    if type(index) is not int or not 0 <= index < len(values):
        raise ValueError('Choose a crossing control pole from the selected sequence.')
    edit = list(_numbers(offset, 3, 100000., 'crossing pole XYZ offset'))
    result = deepcopy(args)
    offsets = list(result[FORM_PLANE_LOCAL_CROSS][axis]['offsets_xyz'])
    offsets[index] = edit
    result[FORM_PLANE_LOCAL_CROSS][axis]['offsets_xyz'] = offsets
    form_chart(result)
    return result



def form_cross_pair_displacement(args, *, row_pole, row_delta, column_pole, column_delta):
    """Prepare an affine move of both poles in the unchanged support frame."""
    from UI.model.form_plane import _numbers, form_chart

    source = form_chart(args)
    if source.local_cross is None:
        raise ValueError('Insert a local Form crossing before moving a pair of its poles.')
    edits = []
    for axis, index, delta, offsets in (
        ('row', row_pole, row_delta, source.local_cross.row_offsets),
        ('column', column_pole, column_delta, source.local_cross.column_offsets),
    ):
        if type(index) is not int or not 0 <= index < len(offsets):
            raise ValueError(f'Choose a valid refined crossing {axis} pole.')
        vector = _numbers(delta, 3, 100000., f'crossing {axis} pole XYZ displacement')
        edits.append((axis, index, offsets[index], vector))
    if not any(step for _, _, _, vector in edits for step in vector):
        raise ValueError('Enter an XYZ displacement for at least one of the selected poles.')
    original = deepcopy(args)

    def draft(fraction, *, column_fraction=None):
        fractions = (fraction, fraction if column_fraction is None else column_fraction)
        if any(type(value) not in (int, float) or not 0. <= value <= 1. for value in fractions):
            raise ValueError('Choose a finite row and column movement fraction from zero to one.')
        result = deepcopy(original)
        for (axis, index, initial, vector), factor in zip(edits, fractions, strict=True):
            sequence = result[FORM_PLANE_LOCAL_CROSS][axis]
            offsets = list(sequence['offsets_xyz'])
            offsets[index] = [value + factor * step for value, step in zip(initial, vector, strict=True)]
            sequence['offsets_xyz'] = offsets
        return result

    return source, draft


def move_form_cross_pair(args, *, row_pole, row_delta, column_pole, column_delta):
    """Accept both displacements only if their final combined field is certified."""
    from UI.model.form_plane import form_chart

    _, draft = form_cross_pair_displacement(args, row_pole=row_pole, row_delta=row_delta,
                                           column_pole=column_pole, column_delta=column_delta)
    proposal = draft(1.)
    form_chart(proposal)
    return proposal

def supports_form_local_cross(args):
    from UI.model.form_plane import CROSS_REFINEMENT_CONFLICTS, DEGREE, MAX_SPANS, form_chart

    if not isinstance(args, dict) or CROSS_REFINEMENT_CONFLICTS & args.keys():
        return False
    if FORM_PLANE_LOCAL_CROSS in args:
        return True
    try:
        chart = form_chart(args)
    except (ValueError, RuntimeError):
        return False
    u, v = chart.u_knots, chart.v_knots
    return (len(u) - 2*DEGREE - 1 < MAX_SPANS and len(v) - 2*DEGREE - 1 < MAX_SPANS
            and u[DEGREE + 1] < 1. and v[DEGREE + 1] < 1.)


def form_cross_edges(args, mode):
    """Eligible coarse segments; their authored fractions are checked separately."""
    from UI.model.form_plane import DEGREE, form_chart

    if mode not in ('u_edge', 'v_edge'):
        raise ValueError('Choose an original U or V control edge.')
    if FORM_PLANE_LOCAL_CROSS in args or not supports_form_local_cross(args):
        return ()
    chart = form_chart(args)
    height, width = len(chart.control_rows), len(chart.control_rows[0])
    if mode == 'u_edge':
        return tuple((j, i) for j in range(height) if (chart.v_knots[j], chart.v_knots[j+DEGREE+1]) != (0., 1.)
                     for i in range(width - 1))
    return tuple((j, i) for j in range(height - 1) for i in range(width)
                 if (chart.u_knots[i], chart.u_knots[i+DEGREE+1]) != (0., 1.))


def insert_form_local_cross_edges(args, u_edge, v_edge, u_fraction, v_fraction):
    """Interpret both edge clicks against the same immutable original coarse cage."""
    from UI.model.form_plane import (
        FORM_PLANE_LOCAL_COLUMN, insert_form_local_column_edge, insert_form_local_edge,
    )

    if not all(isinstance(edge, (tuple, list)) and len(edge) == 2 and all(type(i) is int for i in edge)
               for edge in (u_edge, v_edge)):
        raise ValueError('Choose one original U edge and one original V edge.')
    if tuple(u_edge) not in form_cross_edges(args, 'u_edge') or tuple(v_edge) not in form_cross_edges(args, 'v_edge'):
        raise ValueError('Both crossing edges need local support on the same regular cage.')
    row_edit, row_anchor = insert_form_local_edge(args, *u_edge, 'u_edge', u_fraction, insertion='exact')
    col_edit, col_anchor = insert_form_local_column_edge(args, *v_edge, 'v_edge', v_fraction)
    row, col = row_edit['local_row'], col_edit[FORM_PLANE_LOCAL_COLUMN]
    result = insert_form_local_cross(args, row=row['row'], u_at=row['at'], column=col['column'], v_at=col['at'])
    return result, (row_anchor[1], col_anchor)
