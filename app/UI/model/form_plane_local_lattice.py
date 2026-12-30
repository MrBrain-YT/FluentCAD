"""Independent original U rows and V columns with exact additive local edits."""

from copy import deepcopy
from dataclasses import dataclass
from math import fsum, isfinite

from UI.model.form_plane_cross_refinement import _local_sequence, _with_knot


FORM_PLANE_LOCAL_LATTICE = 'local_lattice'
FORM_PLANE_LOCAL_LATTICE_ARCHIVE = 871
FORM_PLANE_DOUBLE_COLUMN_ARCHIVE = 877
FORM_PLANE_EXTENDED_LATTICE_ARCHIVE = 885


@dataclass(frozen=True, slots=True)
class LocalLatticeField:
    sequence: int
    station: float
    support: tuple[float, float]
    offsets: tuple


@dataclass(frozen=True, slots=True)
class LocalFormLattice:
    rows: tuple[LocalLatticeField, ...]
    column: LocalLatticeField
    second_column: LocalLatticeField | None = None
    extra_columns: tuple[LocalLatticeField, ...] = ()

    @property
    def columns(self):
        return (self.column,) + ((self.second_column,) if self.second_column is not None else ()) + self.extra_columns


def _lift(knots, poles, stations):
    from UI.model.form_plane import _insert_row

    for station in stations:
        poles = _insert_row(knots, poles, station)
        knots = _with_knot(knots, station)
    return knots, poles


def _basis(knots, count, source, stations):
    scalar = tuple((1.,) if i == source else (0.,) for i in range(count))
    return tuple(value[0] for value in _lift(knots, scalar, stations)[1])


def _field(record, along, across, size, axis):
    return LocalLatticeField(*_local_sequence(record, along, across, size, axis))


def refine_form_lattice(spec, base, u, v, size):
    """Lift coarse geometry and three independent local fields to exact common knots."""
    from UI.model.form_plane import DEGREE, MAX_SPANS, MIN_KNOT_GAP

    if (not isinstance(spec, dict) or not {'rows', 'column'} <= spec.keys()
            or spec.keys() - {'rows', 'column', 'second_column', 'extra_rows', 'extra_columns'}
            or not isinstance(raw := spec['rows'], (list, tuple)) or len(raw) != 2):
        raise ValueError('A local Form lattice needs two original U rows and one original V column.')
    extras = []
    for key in ('extra_rows', 'extra_columns'):
        records = spec.get(key, ())
        if (key in spec and (not isinstance(records, (list, tuple)) or not 1 <= len(records) <= MAX_SPANS)):
            raise ValueError('Choose a finite set of original local lattice sequences.')
        extras.append(tuple(records))
    if extras[1] and 'second_column' not in spec:
        raise ValueError('Insert the second original V column before extending the lattice.')
    rows = tuple(_field(item, u, v, min(size), 'U') for item in (*raw, *extras[0]))
    columns = tuple(_field(item, v, u, min(size), 'V')
                    for item in (spec['column'], *((spec['second_column'],) if 'second_column' in spec else ()), *extras[1]))
    if len({field.sequence for field in columns}) != len(columns):
        raise ValueError('Choose two different original V columns.' if len(columns) == 2 else
                         'Choose distinct original V columns.')
    if len({field.sequence for field in rows}) != len(rows):
        raise ValueError('Choose two different U rows in their original cage order.' if len(rows) == 2 else
                         'Choose distinct original U rows.')
    if rows[0].sequence >= rows[1].sequence:
        raise ValueError('Choose two different U rows in their original cage order.')
    u_insertions = tuple(sorted(field.station for field in rows))
    v_insertions = tuple(sorted(field.station for field in columns))
    for axis, knots, stations in (('U', u, u_insertions), ('V', v, v_insertions)):
        if (any(b - a <= MIN_KNOT_GAP for a, b in zip(stations, stations[1:]))
                or len(knots) - (2 * DEGREE + 1) + len(stations) > MAX_SPANS):
            if len(stations) == 2:
                raise ValueError(f'Separate both {axis} insertions and keep at most eight native {axis} spans.')
            raise ValueError(f'Separate all {axis} insertions and keep at most eight native {axis} spans.')

    native_u, native_v = u, v
    for station in u_insertions:
        native_u = _with_knot(native_u, station)
    for station in v_insertions:
        native_v = _with_knot(native_v, station)
    first = tuple(_lift(u, poles, u_insertions)[1] for poles in base)
    lifted = tuple(zip(*(_lift(v, poles, v_insertions)[1] for poles in zip(*first, strict=True)), strict=True))
    row_weights = tuple(_basis(v, len(base), field.sequence, v_insertions) for field in rows)
    offset_rows = tuple(_lift(_with_knot(u, field.station), field.offsets,
                              tuple(at for at in u_insertions if at != field.station))[1] for field in rows)
    column_weights = tuple(_basis(u, len(base[0]), field.sequence, u_insertions) for field in columns)
    offset_columns = tuple(_lift(_with_knot(v, field.station), field.offsets,
                                 tuple(at for at in v_insertions if at != field.station))[1] for field in columns)
    native = tuple(
        tuple(tuple(fsum((value, *(weight[j] * offsets[i][coord]
                                   for weight, offsets in zip(row_weights, offset_rows, strict=True)),
                          *(weight[i] * offsets[j][coord]
                            for weight, offsets in zip(column_weights, offset_columns, strict=True))))
                    for coord, value in enumerate(point))
              for i, point in enumerate(row))
        for j, row in enumerate(lifted)
    )
    return native_u, native_v, native, LocalFormLattice(rows, columns[0], columns[1] if len(columns) >= 2 else None, columns[2:])


def insert_form_local_lattice(args, *, rows, column, v_at, second_column=None):
    """Start an exact no-op lattice from a regular editable chart."""
    from UI.model.form_plane import LATTICE_REFINEMENT_CONFLICTS, form_chart

    if (LATTICE_REFINEMENT_CONFLICTS | {FORM_PLANE_LOCAL_LATTICE}) & args.keys():
        raise ValueError('A local Form lattice needs an unrefined Form Plane without creases or extensions.')
    source = form_chart(args)
    height, width = len(source.control_rows), len(source.control_rows[0])
    result = deepcopy(args)
    result[FORM_PLANE_LOCAL_LATTICE] = {
        'rows': [{'index': index, 'at': station, 'offsets_xyz': [[0., 0., 0.] for _ in range(width + 1)]}
                 for index, station in rows],
        'column': {'index': column, 'at': v_at, 'offsets_xyz': [[0., 0., 0.] for _ in range(height + 1)]},
    }
    if second_column is not None:
        index, station = second_column
        result[FORM_PLANE_LOCAL_LATTICE]['second_column'] = {
            'index': index, 'at': station, 'offsets_xyz': [[0., 0., 0.] for _ in range(height + 1)]}
    form_chart(result)
    return result


def remaining_lattice_columns(args):
    """Offer a different original control column, not one from the derived tensor."""
    from UI.model.form_plane import DEGREE, MAX_SPANS, _knots, form_chart

    chart = form_chart(args)
    record = chart.local_lattice
    if record is None or record.second_column is not None or len(chart.v_knots) - 2*DEGREE - 1 >= MAX_SPANS:
        return ()
    u = _knots(args['spans'][0])
    return tuple(i for i in range(len(u) - DEGREE - 1)
                 if i != record.column.sequence and (u[i], u[i + DEGREE + 1]) != (0., 1.))


def extend_form_local_lattice(args, column, station):
    """Add a zero-offset fourth field without rewriting the existing authored poles."""
    from UI.model.form_plane import form_chart

    if type(column) is not int or column not in remaining_lattice_columns(args):
        raise ValueError('Choose a different original V column with available knot capacity.')
    source = form_chart(args)
    draft = deepcopy(args)
    draft[FORM_PLANE_LOCAL_LATTICE]['second_column'] = {
        'index': column, 'at': station, 'offsets_xyz': [[0., 0., 0.] for _ in range(len(source.control_rows) + 1)]}
    form_chart(draft)
    return draft


def remaining_lattice_sequences(args, axis):
    """Eligible original sequences, excluding already authored indices and full knot budgets."""
    from UI.model.form_plane import DEGREE, MAX_SPANS, _knots, form_chart

    chart = form_chart(args)
    record = chart.local_lattice
    if axis not in ('U', 'V'):
        raise ValueError('Choose a U row or V column.')
    if record is None:
        return ()
    native, coarse, fields = ((chart.u_knots, _knots(args['spans'][1]), record.rows) if axis == 'U'
                              else (chart.v_knots, _knots(args['spans'][0]), record.columns))
    if len(native) - 2*DEGREE - 1 >= MAX_SPANS:
        return ()
    used = {field.sequence for field in fields}
    return tuple(i for i in range(len(coarse) - DEGREE - 1)
                 if i not in used and (coarse[i], coarse[i + DEGREE + 1]) != (0., 1.))


def extend_lattice_sequence(args, axis, index, station):
    """Append one independent zero field, preserving every existing authored label and edit."""
    from UI.model.form_plane import form_chart

    if type(index) is not int or index not in remaining_lattice_sequences(args, axis):
        raise ValueError('Choose a different original sequence with available knot capacity.')
    source = form_chart(args)
    width = len(source.control_rows[0]) if axis == 'U' else len(source.control_rows)
    draft = deepcopy(args)
    spec = draft[FORM_PLANE_LOCAL_LATTICE]
    record = {'index': index, 'at': station, 'offsets_xyz': [[0., 0., 0.] for _ in range(width + 1)]}
    if axis == 'V' and 'second_column' not in spec:
        spec['second_column'] = record
    else:
        key = 'extra_rows' if axis == 'U' else 'extra_columns'
        spec[key] = [*spec.get(key, ()), record]
    form_chart(draft)
    return draft


def lattice_archive(args):
    record = args.get(FORM_PLANE_LOCAL_LATTICE)
    if isinstance(record, dict) and ('extra_rows' in record or 'extra_columns' in record):
        return FORM_PLANE_EXTENDED_LATTICE_ARCHIVE
    return (FORM_PLANE_DOUBLE_COLUMN_ARCHIVE if isinstance(record, dict) and 'second_column' in record
            else FORM_PLANE_LOCAL_LATTICE_ARCHIVE)


def lattice_records(spec):
    """Stable names of saved authored sequences, independent of sorted native knots."""
    targets = {'first_row': spec['rows'][0], 'second_row': spec['rows'][1], 'column': spec['column']}
    if 'second_column' in spec:
        targets['second_column'] = spec['second_column']
    targets.update((f'row_{i}', record) for i, record in enumerate(spec.get('extra_rows', ()), 3))
    targets.update((f'column_{i}', record) for i, record in enumerate(spec.get('extra_columns', ()), 3))
    return targets


def _lattice_targets(args):
    return lattice_records(args[FORM_PLANE_LOCAL_LATTICE])


def form_lattice_displacement(args, movements):
    """Freeze explicit authored pole IDs and vectors for repeatable joint trials."""
    from UI.model.form_plane import _numbers, form_chart

    original = deepcopy(args)
    base = form_chart(original)
    if base.local_lattice is None:
        raise ValueError('Insert a local Form lattice before moving its original poles.')
    targets = _lattice_targets(original)
    if not isinstance(movements, (tuple, list)) or not 1 <= len(movements) <= len(targets):
        raise ValueError('Choose no more local lattice poles than there are original sequences.')
    used = set()
    selected = []
    for entry in movements:
        if not isinstance(entry, (tuple, list)) or len(entry) != 3:
            raise ValueError('Choose one original lattice sequence, pole index, and XYZ displacement.')
        label, index, shift = entry
        record = targets.get(label) if isinstance(label, str) else None
        if (record is None or type(index) is not int or not 0 <= index < len(record['offsets_xyz'])
                or (label, index) in used):
            raise ValueError('Choose a distinct pole from an original lattice sequence.')
        used.add((label, index))
        vector = _numbers(shift, 3, 100000., 'lattice pole displacement')
        selected.append((label, index, vector))
    if not any(any(vector) for _, _, vector in selected):
        raise ValueError('Enter an XYZ displacement for at least one lattice pole.')

    def draft(fraction):
        if type(fraction) not in (int, float) or not 0. <= fraction <= 1. or not isfinite(fraction):
            raise ValueError('A lattice movement fraction must be finite and between zero and one.')
        result = deepcopy(original)
        if fraction:
            records = _lattice_targets(result)
            for label, index, vector in selected:
                if any(vector):
                    offsets = records[label]['offsets_xyz']
                    offsets[index] = [a + fraction * b for a, b in zip(offsets[index], vector, strict=True)]
        return result

    return base, draft


def move_form_lattice_poles(args, movements):
    """Move any explicitly named poles together; validate only their joint final net."""
    from UI.model.form_plane import form_chart

    _, draft = form_lattice_displacement(args, movements)
    result = draft(1.)
    form_chart(result)
    return result


def reduce_form_lattice_movement(args, movements, *, plane=None):
    """Propose, without applying, one certified fraction of the requested vectors."""
    from UI.model.form_plane_repair import _reduce_draft

    base, draft = form_lattice_displacement(args, movements)
    return _reduce_draft(base, draft, plane)


def coarse_form_lattice_sequences(args):
    """Return original row and column IDs able to support a non-global edit."""
    from UI.model.form_plane import DEGREE, LATTICE_REFINEMENT_CONFLICTS, MAX_SPANS, form_chart

    if not isinstance(args, dict) or (LATTICE_REFINEMENT_CONFLICTS | {FORM_PLANE_LOCAL_LATTICE}) & args.keys():
        return (), ()
    chart = form_chart(args)
    u, v = chart.u_knots, chart.v_knots
    if len(u) - 2*DEGREE - 1 + 2 > MAX_SPANS or len(v) - 2*DEGREE > MAX_SPANS:
        return (), ()

    def local(knots):
        return tuple(i for i in range(len(knots) - DEGREE - 1)
                     if (knots[i], knots[i + DEGREE + 1]) != (0., 1.))

    return local(v), local(u)


def supports_form_local_lattice(args):
    if isinstance(args, dict) and FORM_PLANE_LOCAL_LATTICE in args:
        return True
    try:
        rows, columns = coarse_form_lattice_sequences(args)
    except (ValueError, RuntimeError):
        return False
    return len(rows) >= 2 and bool(columns)


def authored_lattice_controls(args):
    """Return coarse cage and the original authored sequences, not the derived tensor net."""
    from UI.model.form_plane import DEGREE, _knots, form_chart

    chart = form_chart(args)
    spec = chart.local_lattice
    if spec is None:
        raise ValueError('Choose an authored local Form lattice.')
    coarse = chart.control_rows
    u, v = (_knots(spans) for spans in args['spans'])
    if len(u) - DEGREE - 1 != len(coarse[0]) or len(v) - DEGREE - 1 != len(coarse):
        raise ValueError('The original Form lattice cage could not be identified.')

    def sequence(original, knots, field):
        _, lifted = _lift(knots, original, (field.station,))
        return tuple(tuple(value + delta for value, delta in zip(point, offset, strict=True))
                     for point, offset in zip(lifted, field.offsets, strict=True))

    sequences = (
        ('first_row', sequence(coarse[spec.rows[0].sequence], u, spec.rows[0])),
        ('second_row', sequence(coarse[spec.rows[1].sequence], u, spec.rows[1])),
        ('column', sequence(tuple(row[spec.column.sequence] for row in coarse), v, spec.column)),
    )

    if spec.second_column is not None:
        field = spec.second_column
        sequences += (('second_column', sequence(tuple(row[field.sequence] for row in coarse), v, field)),)
    sequences += tuple((f'row_{i}', sequence(coarse[field.sequence], u, field))
                       for i, field in enumerate(spec.rows[2:], 3))
    sequences += tuple((f'column_{i}', sequence(tuple(row[field.sequence] for row in coarse), v, field))
                       for i, field in enumerate(spec.extra_columns, 3))
    return coarse, sequences
