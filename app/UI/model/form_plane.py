"""One independently refined local spline chart for the Form Plane tool.

Cubic row blending uses independently refined local B-spline bases. A
bounded set of original V rows can use different U knots. No extraordinary vertices, holes or
proprietary T-spline exchange. The final OCC patch is exact: lift the
untouched rows into the common basis with Boehm insertion, not point fitting.
"""

from bisect import bisect_right
from dataclasses import dataclass
from itertools import groupby
import math

from UI.model.form_plane_cross_refinement import FORM_PLANE_LOCAL_CROSS, LocalFormCross, refine_form_cross
from UI.model.form_plane_local_lattice import (
    FORM_PLANE_LOCAL_LATTICE, LocalFormLattice, refine_form_lattice,
)
from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH, FORM_PLANE_ROW_MESH_AXIS, RowMesh, refine_row_mesh
from UI.model.form_plane_local_tensor_basis import FORM_PLANE_LOCAL_TENSOR_BASIS,LocalTensorBasis,refine_local_tensor_basis
from UI.model.form_plane_local_tensor_mesh import FORM_PLANE_LOCAL_TENSOR_MESH,LocalTensorMesh,refine_local_tensor_mesh
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH, T_MESH_HOLES, TMeshChart, refine_t_mesh
from UI.model.form_plane_point_pair import JointFormProjection, POINT_PAIR, POINT_PAIR_AXIS, build_point_pair
from UI.model.form_weighted_metric import propose_cage_metric, validated_cage_metric, weighted_derivative_bounds


DEGREE = 3
MAX_SPANS = 8
MIN_KNOT_GAP = 1.e-4
FORM_PLANE_KIND = 'form_plane'
SHIFTED_INTERIOR_FORM_ARCHIVE = 717
INDEPENDENT_FORM_POINT_ARCHIVE = 718
DIRECTIONAL_FORM_POINT_ARCHIVE = 719
MAX_FORM_CREASES = 4
CREASE_FIELDS = frozenset(('crease', 'creases'))
FORM_EXTENSION_SIDES = ('u+', 'u-', 'v+', 'v-')
FORM_EXTENSION_FIELDS = frozenset(('extension', 'extension_side'))

FORM_PLANE_WEIGHTED_METRIC = 'weighted_uv_metric'
FORM_PLANE_WEIGHTED_ARCHIVE = 750
FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE = 751
FORM_PLANE_WEIGHTED_POINT_ARCHIVE = 752
FORM_PLANE_LOCAL_COLUMN = 'local_column'
FORM_PLANE_LOCAL_COLUMN_ARCHIVE = 757
_LOCAL_REFINEMENTS = {'local_row', FORM_PLANE_ROW_MESH, FORM_PLANE_ROW_MESH_AXIS, FORM_PLANE_LOCAL_COLUMN, FORM_PLANE_LOCAL_CROSS, FORM_PLANE_LOCAL_LATTICE, FORM_PLANE_LOCAL_TENSOR_BASIS, FORM_PLANE_LOCAL_TENSOR_MESH, FORM_PLANE_T_MESH}
_COLUMN_CONFLICTS = {'local_row', FORM_PLANE_ROW_MESH, FORM_PLANE_ROW_MESH_AXIS, FORM_PLANE_LOCAL_CROSS, FORM_PLANE_LOCAL_LATTICE, FORM_PLANE_LOCAL_TENSOR_BASIS, FORM_PLANE_LOCAL_TENSOR_MESH, FORM_PLANE_T_MESH, 'global_knots', 'interior_point', POINT_PAIR, POINT_PAIR_AXIS,
                     *CREASE_FIELDS, *FORM_EXTENSION_FIELDS}
CROSS_REFINEMENT_CONFLICTS = (_COLUMN_CONFLICTS - {FORM_PLANE_LOCAL_CROSS}) | {FORM_PLANE_LOCAL_COLUMN}
LATTICE_REFINEMENT_CONFLICTS = (_COLUMN_CONFLICTS - {FORM_PLANE_LOCAL_LATTICE}) | {
    FORM_PLANE_LOCAL_COLUMN, FORM_PLANE_WEIGHTED_METRIC,
}


def _numbers(values, count, limit, label):
    if (not isinstance(values, (tuple, list)) or len(values) != count
            or any(type(v) not in (int, float) or not -limit <= v <= limit for v in values)):
        raise ValueError(f'Enter {count} finite values for {label}.')
    return tuple(float(v) for v in values)


def _knots(spans):
    return (0.,) * (DEGREE + 1) + tuple(i / spans for i in range(1, spans)) + (1.,) * (DEGREE + 1)


def _greville(knots):
    return tuple(sum(knots[i + 1:i + 1 + DEGREE]) / DEGREE for i in range(len(knots) - DEGREE - 1))


def _offset_pairs(values, count, limit):
    if not isinstance(values, (tuple, list)) or len(values) != count:
        raise ValueError('Enter one U/V offset per control point.')
    return tuple(_numbers(pair, 2, limit, 'U/V control offset') for pair in values)


@dataclass(frozen=True)
class FormProjectionEdge:
    direction: str
    poles: tuple[tuple[int, int], tuple[int, int]]
    points: tuple[tuple[float, float, float], tuple[float, float, float]]
    derivative: float


@dataclass(frozen=True)
class FormProjectionWitness:
    coordinate: str
    u: FormProjectionEdge
    v: FormProjectionEdge

    @property
    def bound(self):
        return abs(self.u.derivative) + abs(self.v.derivative)


class FormPlaneProjectionError(ValueError):
    def __init__(self, witnesses, *, inserted_refinement=False, directional=False, joint=None, envelope=None, metric=None):
        super().__init__('This cage movement would risk folding the surface. Reduce the transform.')
        self.witnesses = tuple(witnesses)
        self.inserted_refinement = inserted_refinement
        self.directional = directional
        self.joint = joint
        self.envelope = envelope
        self.metric = metric


def _certify_projection(rows, u, v, origin, span, *, inserted_refinement=False, metric=None, with_witnesses=False):
    # The normalized support projection equals (u,v)+d(u,v), where
    # Greville coordinates reproduce (u,v) exactly. Derivative coefficient
    # bounds for both coordinates prove a uniform contraction for d.
    # This proves global injectivity, not just absence of sampled folds.
    uu, vv = _greville(u), _greville(v)
    bounds, witnesses = [], []

    def witness(direction, index, derivative):
        j, i = index
        next_index = (j, i + 1) if direction == 'U' else (j + 1, i)
        k, l = next_index
        return FormProjectionEdge(direction, (index, next_index), (rows[j][i], rows[k][l]), derivative)

    for axis, (x0, length, grev) in enumerate(zip(origin, span, (uu, vv))):
        disp = tuple(tuple((p[axis] - x0) / length - grev[(i, j)[axis]]
                           for i, p in enumerate(row)) for j, row in enumerate(rows))
        u_max = max(((DEGREE * (row[i + 1] - row[i]) / (u[i + DEGREE + 1] - u[i + 1]), (j, i))
                     for j, row in enumerate(disp) for i in range(len(uu) - 1)), key=lambda record: abs(record[0]))
        v_max = max(((DEGREE * (disp[j + 1][i] - disp[j][i]) / (v[j + DEGREE + 1] - v[j + 1]), (j, i))
                     for j in range(len(vv) - 1) for i in range(len(uu))), key=lambda record: abs(record[0]))
        du, dv = abs(u_max[0]), abs(v_max[0])
        bounds.append((du, dv))
        weights = (1.,1.) if metric is None else tuple(w/metric[axis] for w in metric)
        witnesses.append(FormProjectionWitness('UV'[axis], witness('U', u_max[1], u_max[0]*weights[0]),
                                               witness('V', v_max[1], v_max[0]*weights[1])))
    row_bounds = tuple(map(sum,bounds)) if metric is None else weighted_derivative_bounds(bounds,metric)
    rejected = [record for record,bound in zip(witnesses,row_bounds,strict=True) if bound > .85]
    if rejected:
        raise FormPlaneProjectionError(rejected, inserted_refinement=inserted_refinement,
                                       envelope=tuple(bounds), metric=metric)
    if metric is not None:
        bounds = tuple((bound,0.) for bound in row_bounds)
    envelope = tuple(bounds)
    return (envelope,tuple(witnesses)) if with_witnesses else envelope


def _certify_inserted_direction(rows, u, v, index, shift, span):
    """Prove global injection along the displacement on the unit square.

    The normalized map is (u,v)+w b(u,v), where b is the single
    inserted pole's nonnegative tensor basis. Projection perpendicular
    to w is unchanged. Along each parallel line the scalar derivative
    is 1+w·grad(b); positivity over the convex square prevents any two
    points on that line from mapping to the same point.
    """
    j, i = index
    if not (0 < j < len(rows)-1 and 0 < i < len(rows[j])-1):
        raise ValueError('Directional verification needs an interior refined point.')

    def loss(direction, knots, k, shift_over_span):
        # The derivative of the unit cubic basis has only these two
        # nonzero degree-2 coefficients. Convex blending in both axes
        # bounds a signed directional term by its worst coefficient or 0.
        entering = DEGREE * shift_over_span / (knots[k+DEGREE]-knots[k])
        leaving = -DEGREE * shift_over_span / (knots[k+DEGREE+1]-knots[k+1])
        if entering < leaving:
            lo, hi = ((j,i-1),(j,i)) if direction == 'U' else ((j-1,i),(j,i))
            derivative = min(0., entering)
        else:
            lo, hi = ((j,i),(j,i+1)) if direction == 'U' else ((j,i),(j+1,i))
            derivative = min(0., leaving)
        return FormProjectionEdge(direction, (lo,hi), (rows[lo[0]][lo[1]],rows[hi[0]][hi[1]]), derivative)

    witness = FormProjectionWitness(
        'XY', loss('U',u,i,shift[0]/span[0]), loss('V',v,j,shift[1]/span[1]))
    # Preserve the existing 0.15 minimum normalized margin, but prove
    # the relevant signed directional quantity for this narrowly defined case.
    if witness.bound > .85:
        raise FormPlaneProjectionError((witness,), inserted_refinement=True, directional=True)
    return witness.bound


def _insert_row(knots, poles, at):
    k = bisect_right(knots, at) - 1
    multiplicity = knots.count(at)
    result = []
    for i in range(len(poles) + 1):
        if i <= k - DEGREE:
            result.append(poles[i])
        elif i > k - multiplicity:
            result.append(poles[i - 1])
        else:
            alpha = (at - knots[i]) / (knots[i + DEGREE] - knots[i])
            result.append(tuple((1. - alpha) * old + alpha * new
                                for old, new in zip(poles[i - 1], poles[i], strict=True)))
    return tuple(result)


@dataclass(frozen=True)
class LocalFormColumn:
    column: int
    knot: float
    support_u: tuple[float, float]
    poles: tuple
    v_positions: tuple[float, ...]


@dataclass(frozen=True)
class FormChart:
    # Each editable row (or V column in row_mesh mode) owns its local
    # along-axis knots. The native tensor chart is derived data, never the saved cage.
    control_rows: tuple
    control_u_positions: tuple
    u_knots: tuple
    v_knots: tuple
    native_rows: tuple
    local_support_v: tuple | None
    crease_u: float | None = None
    extension_rows: tuple = ()
    inserted_pole: tuple | None = None
    crease_v: float | None = None
    crease_stations: tuple = ()
    projection_bound: float = 0.
    inserted_points: tuple = ()
    joint_projection: JointFormProjection | None = None
    local_column: LocalFormColumn | None = None
    local_cross: LocalFormCross | None = None
    local_lattice: LocalFormLattice | None = None
    row_mesh: RowMesh | None = None
    local_tensor_basis: LocalTensorBasis | None = None
    local_tensor_mesh: LocalTensorMesh | None = None
    t_mesh: TMeshChart | None = None
    holes: tuple = ()


def form_crease_specs(args):
    legacy = 'crease' in args
    multiple = 'creases' in args
    if legacy and multiple:
        raise ValueError('Do not mix legacy and multiple Form creases.')
    specs = args['creases'] if multiple else [args['crease']] if legacy else []
    if (not isinstance(specs, (list, tuple))
            or multiple and not 2 <= len(specs) <= MAX_FORM_CREASES):
        raise ValueError('Form Plane supports up to four crease lines.')
    return specs


def shifted_interior_form_point(args):
    return {'interior_point', 'offsets_uv'} <= args.keys()


def moved_interior_form_point(args):
    spec = args.get('interior_point')
    return isinstance(spec, dict) and 'in_plane' in spec


def directional_form_point(args):
    spec = args.get('interior_point')
    return isinstance(spec, dict) and 'verification' in spec


def can_verify_form_point_directionally(args):
    return ('interior_point' in args
            and not ({'offsets_uv', *_LOCAL_REFINEMENTS, 'global_knots', FORM_PLANE_WEIGHTED_METRIC,
                      *CREASE_FIELDS, *FORM_EXTENSION_FIELDS} & args.keys()))


def supports_weighted_form_plane(args):
    return (not ({POINT_PAIR,POINT_PAIR_AXIS,FORM_PLANE_LOCAL_LATTICE,FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH,*CREASE_FIELDS,*FORM_EXTENSION_FIELDS} & args.keys())
            and not ('global_knots' in args and _LOCAL_REFINEMENTS & args.keys())
            and not (FORM_PLANE_LOCAL_COLUMN in args and _COLUMN_CONFLICTS & args.keys())
            and ('interior_point' not in args or (
                not ({'global_knots', *_LOCAL_REFINEMENTS} & args.keys()) and not directional_form_point(args))))


def weighted_form_plane_archive(args):
    if FORM_PLANE_WEIGHTED_METRIC not in args:
        return 0
    if 'interior_point' in args:
        return FORM_PLANE_WEIGHTED_POINT_ARCHIVE
    return FORM_PLANE_WEIGHTED_LOCAL_ARCHIVE if 'local_row' in args else FORM_PLANE_WEIGHTED_ARCHIVE


def verify_weighted_form_plane(args):
    """Keep the offset array exactly as authored; prove the projection instead."""
    from copy import deepcopy

    if not supports_weighted_form_plane(args):
        raise ValueError('Weighted UV verification requires a regular or single-row Form Plane, or one inserted point on a regular cage.')
    result = deepcopy(args)
    try:
        form_chart(result)
    except FormPlaneProjectionError as error:
        if error.envelope is None:
            raise
        result[FORM_PLANE_WEIGHTED_METRIC] = list(propose_cage_metric(error.envelope))
    else:
        raise ValueError('The requested Form Plane movement already passes the no-fold check.')
    form_chart(result)
    return result


def form_chart(args):
    required = {'origin', 'span', 'spans', 'heights'}
    if not isinstance(args, dict) or not required <= args.keys() <= required | {*_LOCAL_REFINEMENTS, 'offsets_uv', *CREASE_FIELDS, *FORM_EXTENSION_FIELDS, 'interior_point', POINT_PAIR, POINT_PAIR_AXIS, 'global_knots', FORM_PLANE_WEIGHTED_METRIC, T_MESH_HOLES}:
        raise ValueError('Enter an origin, two spans and the Form Plane control heights.')
    if FORM_PLANE_T_MESH in args and not args.keys() <= required | {'offsets_uv','global_knots',FORM_PLANE_T_MESH,T_MESH_HOLES}:
        raise ValueError('A bicubic T-mesh needs an original regular Form chart without other modes.')
    holes = ()
    if T_MESH_HOLES in args:
        from UI.model.form_t_trim import validate_holes

        if FORM_PLANE_T_MESH not in args or not args[T_MESH_HOLES]:
            raise ValueError('Define a T-mesh and at least one internal cutout.')
        holes = tuple(tuple(map(tuple, ring)) for ring in validate_holes(args[T_MESH_HOLES]))
    if FORM_PLANE_LOCAL_TENSOR_BASIS in args and not args.keys() <= required | {'offsets_uv',FORM_PLANE_LOCAL_TENSOR_BASIS}:
        raise ValueError('The local two-axis Form basis needs an original regular unrefined cage.')
    if FORM_PLANE_LOCAL_TENSOR_MESH in args and not args.keys() <= required | {'offsets_uv',FORM_PLANE_LOCAL_TENSOR_MESH}:
        raise ValueError('The local two-axis Form basis needs an original regular unrefined cage.')
    if FORM_PLANE_ROW_MESH_AXIS in args and (FORM_PLANE_ROW_MESH not in args or args[FORM_PLANE_ROW_MESH_AXIS]!='v'):
        raise ValueError('Choose the original V direction for independent local Form columns.')
    if FORM_PLANE_ROW_MESH in args and ({*(_LOCAL_REFINEMENTS-{FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS}),*CREASE_FIELDS,*FORM_EXTENSION_FIELDS,
            'global_knots','interior_point',POINT_PAIR,POINT_PAIR_AXIS,FORM_PLANE_WEIGHTED_METRIC}&args.keys()):
        raise ValueError('Independent local Form rows cannot share another refinement, global knots or crease.')
    if FORM_PLANE_LOCAL_COLUMN in args and _COLUMN_CONFLICTS & args.keys():
        raise ValueError('A local V column needs a regular, unextended Form Plane with no other refinement.')
    if FORM_PLANE_LOCAL_LATTICE in args and LATTICE_REFINEMENT_CONFLICTS & args.keys():
        raise ValueError('A local Form lattice needs an unrefined Form Plane without creases or extensions.')
    if FORM_PLANE_LOCAL_CROSS in args and CROSS_REFINEMENT_CONFLICTS & args.keys():
        raise ValueError('A local Form crossing needs a regular cage without any other refinement or crease.')
    metric = None
    if FORM_PLANE_WEIGHTED_METRIC in args:
        if not supports_weighted_form_plane(args):
            raise ValueError('Weighted UV verification requires a regular or single-row Form Plane, or one inserted point on a regular cage.')
        metric = validated_cage_metric(args[FORM_PLANE_WEIGHTED_METRIC],2)
    if POINT_PAIR_AXIS in args and POINT_PAIR not in args:
        raise ValueError('The common axis verifier needs two independent inserted points.')
    origin = _numbers(args['origin'], 3, 100000., 'origin')
    width, length = _numbers(args['span'], 2, 10000., 'size')
    if min(width, length) < .01:
        raise ValueError('Both spans must be between 0.01 and 10000 mm.')
    spans = args['spans']
    if (not isinstance(spans, (tuple, list)) or len(spans) != 2 or any(
            type(n) is not int or not 1 <= n <= MAX_SPANS for n in spans)):
        raise ValueError('Enter 1 to 8 spans in each direction.')
    nu, nv = (n + DEGREE for n in spans)
    if 'global_knots' in args:
        if (_LOCAL_REFINEMENTS - {FORM_PLANE_T_MESH} | {'extension', 'interior_point', POINT_PAIR}) & args.keys():
            raise ValueError('Global knots need a regular, unextended Form Plane.')
        internal = args['global_knots']
        if not isinstance(internal, dict) or set(internal) != {'u', 'v'}:
            raise ValueError('Enter the exact U and V internal knot vectors.')
        expanded = []
        for axis, count in zip(('u', 'v'), spans, strict=True):
            entered = _numbers(internal[axis], count - 1, 1., f'{axis.upper()} internal knots')
            sequence = (0., *entered, 1.)
            if any(b - a < MIN_KNOT_GAP for a, b in zip(sequence, sequence[1:])):
                raise ValueError('The internal knots must be ordered and separated.')
            expanded.append((0.,) * (DEGREE + 1) + entered + (1.,) * (DEGREE + 1))
        u, v = expanded
    else:
        u, v = (_knots(n) for n in spans)
    heights = _numbers(args['heights'], nu * nv, 10. * min(width, length), 'base control heights')
    x, y, z = origin
    uv = _offset_pairs(args.get('offsets_uv', ((0., 0.),) * (nu * nv)), nu * nv, 100000.)
    rows = tuple(tuple((x + width * a + uv[k][0], y + length * b + uv[k][1], z + heights[k])
                       for i, a in enumerate(_greville(u)) for k in (j * nu + i,))
                 for j, b in enumerate(_greville(v)))
    local = args.get('local_row')
    if 'local_row' not in args:
        native, controls, support, native_u = rows, rows, None, u
    else:
        required_row = {'row', 'at', 'offsets'}
        if not isinstance(local, dict) or not required_row <= local.keys() <= required_row | {'offsets_uv'}:
            raise ValueError('Local insertion needs a row, an internal knot and one offset for each refined control point.')
        row, at = local['row'], local['at']
        if type(row) is not int or not 0 <= row < nv:
            raise ValueError('Select a valid control row.')
        if (type(at) not in (int, float) or not MIN_KNOT_GAP < at < 1. - MIN_KNOT_GAP
                or min(abs(at - k) for k in u) <= MIN_KNOT_GAP):
            raise ValueError('Choose an internal U parameter apart from all existing knots.')
        support = v[row], v[row + DEGREE + 1]
        if support == (0., 1.):
            raise ValueError('Choose a row with local V support instead of one spanning the whole surface.')
        deltas = _numbers(local['offsets'], nu + 1, 10. * min(width, length), 'refined control offsets')
        lifted = tuple(_insert_row(u, poles, at) for poles in rows)
        row_uv = _offset_pairs(local.get('offsets_uv', ((0., 0.),) * (nu + 1)), nu + 1, 100000.)
        edited = tuple((px + dx, py + dy, pz + dz) for (px, py, pz), dz, (dx, dy) in
                       zip(lifted[row], deltas, row_uv, strict=True))
        controls = (*rows[:row], edited, *rows[row + 1:])
        native = (*lifted[:row], edited, *lifted[row + 1:])
        k = bisect_right(u, at)
        native_u = (*u[:k], float(at), *u[k:])
    column, column_recipe = None, args.get(FORM_PLANE_LOCAL_COLUMN)
    if FORM_PLANE_LOCAL_COLUMN in args:
        native, v, column = _refine_v_column(column_recipe, rows, u, v, (width, length), spans[1])
    local_cross = None
    if FORM_PLANE_LOCAL_CROSS in args:
        native_u, v, native, local_cross = refine_form_cross(args[FORM_PLANE_LOCAL_CROSS], rows, u, v, (width, length))
    local_lattice = None
    if FORM_PLANE_LOCAL_LATTICE in args:
        native_u, v, native, local_lattice = refine_form_lattice(
            args[FORM_PLANE_LOCAL_LATTICE], rows, u, v, (width, length))
    row_mesh = None
    if FORM_PLANE_ROW_MESH in args:
        if args.get(FORM_PLANE_ROW_MESH_AXIS)=='v':
            v, controls, columns, row_mesh = refine_row_mesh(args[FORM_PLANE_ROW_MESH],
                        tuple(zip(*rows,strict=True)),v,u,(length,width),axis='v')
            native = tuple(zip(*columns,strict=True))
        else:
            native_u, controls, native, row_mesh = refine_row_mesh(args[FORM_PLANE_ROW_MESH],rows,u,v,(width,length))
    local_tensor_basis = None
    if FORM_PLANE_LOCAL_TENSOR_BASIS in args:
        native_u,v,native,local_tensor_basis=refine_local_tensor_basis(
            args[FORM_PLANE_LOCAL_TENSOR_BASIS],rows,u,v,(width,length))
    local_tensor_mesh = None
    if FORM_PLANE_LOCAL_TENSOR_MESH in args:
        native_u,v,native,local_tensor_mesh=refine_local_tensor_mesh(
            args[FORM_PLANE_LOCAL_TENSOR_MESH],rows,u,v,(width,length))
    t_mesh=None
    if FORM_PLANE_T_MESH in args:
        native_u,v,native,t_mesh=refine_t_mesh(args[FORM_PLANE_T_MESH],rows,u,v,(width,length))
    if any(not math.isfinite(p) or abs(p) > 100000. for row in native for pole in row for p in pole):
        raise ValueError('All control points must lie within ±100000 mm.')
    projection_bound = 0.
    shifted_interior = shifted_interior_form_point(args)
    if not shifted_interior and (local_cross is not None or local_lattice is not None or row_mesh is not None or local_tensor_basis is not None or local_tensor_mesh is not None or t_mesh is not None or metric is not None or 'offsets_uv' in args
                                 or local is not None and 'offsets_uv' in local
                                 or column is not None and 'offsets_uv' in column_recipe):
        projection_bound = max(map(sum, _certify_projection(native, native_u, v, origin, (width, length), metric=metric)))
    control_parameters = (tuple(_greville(knots) for knots in row_mesh.row_knots) if row_mesh is not None else
                          tuple(_greville(native_u if local is not None and j == local['row'] else u)
                               for j in range(len(controls))))
    inserted_pole = None
    inserted_points = ()
    joint_projection = None
    if POINT_PAIR in args:
        if {'local_row','interior_point','offsets_uv',*CREASE_FIELDS,*FORM_EXTENSION_FIELDS} & args.keys():
            raise ValueError('Two inserted points need an unshifted regular base cage.')
        native_u,v,native,inserted_points,projection_bound,joint_projection = build_point_pair(
            args,rows,u,v,origin,(width,length))
    if 'interior_point' in args:
        if {'local_row', *CREASE_FIELDS, *FORM_EXTENSION_FIELDS} & args.keys():
            raise ValueError('Insert Point needs a regular unextended Form Plane cage.')
        spec = args['interior_point']
        if (not isinstance(spec, dict)
                or not {'cell', 'uv', 'height'} <= spec.keys() <= {'cell', 'uv', 'height', 'in_plane', 'verification'}):
            raise ValueError('Enter an interior cage cell and U/V coordinates for Insert Point.')
        cell = spec['cell']
        if (not isinstance(cell, (list, tuple)) or len(cell) != 2 or any(type(i) is not int for i in cell)
                or not 0 <= cell[0] < nv - 1 or not 0 <= cell[1] < nu - 1):
            raise ValueError('Choose an interior control cell.')
        at_u, at_v = _numbers(spec['uv'], 2, 1., 'Insert Point U/V')
        dz, = _numbers([spec['height']], 1, 10. * min(width, length), 'inserted point height')
        dx, dy = _numbers(spec.get('in_plane', (0., 0.)), 2, 100000., 'inserted point X/Y offset')
        directional = directional_form_point(args)
        if directional and (spec['verification'] != 'directional' or not (dx or dy)
                            or not can_verify_form_point_directionally(args)):
            raise ValueError('Directional verification requires one shifted inserted point on an unshifted regular cage.')
        old_u, old_v = _greville(u), _greville(v)
        r, c = cell

        def refine(knots, at, left, right):
            if (not left + MIN_KNOT_GAP < at < right - MIN_KNOT_GAP
                    or any(abs(at - k) <= MIN_KNOT_GAP for k in knots)):
                raise ValueError('Choose U/V strictly inside the selected cell and away from existing knots.')
            index = bisect_right(knots, at)
            expanded = (*knots[:index], at, *knots[index:])
            greville = _greville(expanded)
            poles = [j for j, p in enumerate(greville) if left < p < right]
            if not poles:
                raise ValueError('No new control pole fits inside this cell.')
            return expanded, min(poles, key=lambda j: (abs(greville[j] - at), j))

        native_u, pi = refine(u, at_u, old_u[c], old_u[c + 1])
        native_v, pj = refine(v, at_v, old_v[r], old_v[r + 1])
        first = tuple(_insert_row(u, row, at_u) for row in rows)
        columns = tuple(_insert_row(v, col, at_v) for col in zip(*first, strict=True))
        lifted = [list(row) for row in zip(*columns, strict=True)]
        px, py, pz = lifted[pj][pi]
        inserted_pole = (px + dx, py + dy, pz + dz)
        if any(abs(value) > 100000. for value in inserted_pole):
            raise ValueError('The inserted point would leave the supported coordinate range.')
        lifted[pj][pi] = inserted_pole
        native = tuple(tuple(row) for row in lifted)
        v = native_v
        # The coarse controls stay editable, while exact knot insertion
        # derives the final tensor net that is actually sent to OCC.
        if directional:
            projection_bound = _certify_inserted_direction(native, native_u, v, (pj,pi), (dx,dy), (width,length))
        elif metric is not None or shifted_interior or dx or dy:
            bounds = _certify_projection(native, native_u, v, origin, (width, length),
                                         inserted_refinement=True, metric=metric)
            projection_bound = max(map(sum, bounds))
    crease_u = crease_v = None
    crease_stations = []
    for spec in form_crease_specs(args):
        if (not isinstance(spec, dict) or not {'at', 'angle'} <= set(spec) <= {'at', 'angle', 'axis'}
                or ('axis' in spec and spec['axis'] != 'v')):
            raise ValueError('A Form crease needs an internal U or V parameter and an angle.')
        at, angle = spec['at'], spec['angle']
        transverse = spec.get('axis') == 'v'
        knots = v if transverse else native_u
        if (type(at) not in (int, float) or not MIN_KNOT_GAP < at < 1. - MIN_KNOT_GAP
                or any(0. < abs(at - knot) <= MIN_KNOT_GAP for knot in knots)
                or type(angle) not in (int, float) or not .001 <= abs(angle) <= 30.):
            raise ValueError('Choose an internal U or V crease and a nonzero angle up to 30 degrees.')
        at = float(at)
        axis = 'v' if transverse else 'u'
        if any(previous == axis and abs(at - station) <= MIN_KNOT_GAP
               for previous, station in crease_stations):
            raise ValueError('Crease lines on the same axis must be separated.')
        crease_stations.append((axis, at))
        # Raise the local knot multiplicity to cubic C0 and superpose an
        # exact linear hinge. Transposition keeps the same proof in V.
        work = tuple(zip(*native, strict=True)) if transverse else native
        for _ in range(DEGREE - knots.count(at)):
            work = tuple(_insert_row(knots, row, at) for row in work)
            pos = bisect_right(knots, at)
            knots = (*knots[:pos], at, *knots[pos:])
        span = length if transverse else width
        derivative = span * math.tan(math.radians(angle))
        lift = tuple(derivative * max(0., t - at) for t in _greville(knots))
        work = tuple(tuple((a, b, z0 + shift) for (a, b, z0), shift in zip(row, lift, strict=True))
                     for row in work)
        if transverse:
            crease_v, v = at, knots
            native = tuple(zip(*work, strict=True))
        else:
            crease_u, native_u = at, knots
            native = work
        if any(not -100000. <= pole[2] <= 100000. for row in native for pole in row):
            raise ValueError('The crease would place a pole outside the supported coordinate range.')
    extension_rows = ()
    side = args.get('extension_side', 'u+')
    if 'extension_side' in args and ('extension' not in args or side not in FORM_EXTENSION_SIDES):
        raise ValueError('Choose a Form Plane boundary and an outward distance.')
    if 'extension' in args:
        distance = args['extension']
        if (type(distance) not in (int, float) or not .01 <= distance <= 10000.
                or 'offsets_uv' in args or (local is not None and 'offsets_uv' in local)):
            raise ValueError('Extend a boundary by 0.01 to 10000 mm on a cage without in-plane pole shifts.')
        across_v, positive = side[0] == 'v', side[1] == '+'
        duration = distance / (length if across_v else width)
        knots = v if across_v else native_u
        work = tuple(zip(*native, strict=True)) if across_v else native
        if positive:
            end, inner = -1, -2
            knot_span = knots[-1] - knots[-5]
        else:
            end, inner = 0, 1
            knot_span = knots[4] - knots[0]
        # Three extension poles plus the existing boundary create a cubic
        # collinear continuation. The end derivative matches each tangent
        # control vector while the original domain and poles remain fixed.
        extension_rows = tuple(tuple(tuple(last + (last - previous) * duration * i / knot_span
                                            for last, previous in zip(row[end], row[inner], strict=True))
                                     for i in range(4)) for row in work)
        if any(not -100000. <= coordinate <= 100000. for row in extension_rows for p in row for coordinate in p):
            raise ValueError('The extended control points would leave the supported coordinate range.')
        if positive:
            work = tuple((*before, *extension[1:]) for before, extension in zip(work, extension_rows, strict=True))
            knots = (*knots[:-1], *((knots[-1] + duration,) * 4))
        else:
            work = tuple((*extension[:0:-1], *before) for before, extension in zip(work, extension_rows, strict=True))
            knots = (*((knots[0] - duration,) * 4), *knots[1:])
        if across_v:
            native, v = tuple(zip(*work, strict=True)), knots
        else:
            native, native_u = work, knots
    return FormChart(controls, control_parameters, native_u, v, native, support, crease_u, extension_rows,
                     inserted_pole, crease_v, tuple(crease_stations), projection_bound, inserted_points, joint_projection, column, local_cross, local_lattice, row_mesh,local_tensor_basis,local_tensor_mesh,t_mesh,holes)


def _refine_v_column(spec, rows, u, v, spans, span_count):
    keys = {'column', 'at', 'offsets'}
    if not isinstance(spec, dict) or not keys <= spec.keys() <= keys | {'offsets_uv'}:
        raise ValueError('Local V insertion needs a column, internal knot and offsets for the refined poles.')
    column, at = spec['column'], spec['at']
    if type(column) is not int or not 0 <= column < len(rows[0]):
        raise ValueError('Select a valid control column.')
    if (type(at) not in (int, float) or not MIN_KNOT_GAP < at < 1. - MIN_KNOT_GAP
            or min(abs(at - value) for value in v) <= MIN_KNOT_GAP or span_count >= MAX_SPANS):
        raise ValueError('Choose an internal V parameter apart from existing knots and keep at most eight V spans.')
    support = u[column], u[column + DEGREE + 1]
    if support == (0., 1.):
        raise ValueError('Choose a column with local U support instead of one spanning the whole surface.')
    offsets = _numbers(spec['offsets'], len(rows) + 1, 10. * min(spans), 'refined control offsets')
    offset_uv = _offset_pairs(spec.get('offsets_uv', ((0., 0.),) * len(offsets)), len(offsets), 100000.)
    columns = [_insert_row(v, poles, at) for poles in zip(*rows, strict=True)]
    edited = tuple((x + dx, y + dy, z + dz)
                   for (x, y, z), (dx, dy), dz in zip(columns[column], offset_uv, offsets, strict=True))
    columns[column] = edited
    k = bisect_right(v, at)
    refined_v = (*v[:k], float(at), *v[k:])
    return (tuple(zip(*columns, strict=True)), refined_v,
            LocalFormColumn(column, float(at), support, edited, _greville(refined_v)))


def insert_local_column_knot(args, column, at):
    """Refine one V control sequence, retaining the native U and V directions."""
    from copy import deepcopy

    if (_COLUMN_CONFLICTS | {FORM_PLANE_LOCAL_COLUMN}) & args.keys():
        raise ValueError('A local V column needs a regular, unextended Form Plane with no other refinement.')
    chart = form_chart(args)
    result = deepcopy(args)
    result[FORM_PLANE_LOCAL_COLUMN] = {'column': column, 'at': at, 'offsets': [0.] * (len(chart.control_rows) + 1)}
    form_chart(result)
    return result


def insert_form_local_column_edge(args, row, column, mode, fraction):
    """Use the V parameter interval of the specific picked cage edge."""
    if mode != 'v_edge':
        raise ValueError('Choose a single V cage edge for relative local insertion.')
    if type(fraction) not in (int, float) or not 0. < fraction < 1.:
        raise ValueError('Relative local insertion needs a regular cage and a location between 0% and 100%.')
    if (_COLUMN_CONFLICTS | {FORM_PLANE_LOCAL_COLUMN}) & args.keys():
        raise ValueError('A local V column needs a regular, unextended Form Plane with no other refinement.')
    source = form_chart(args)
    (j, i), (next_j, _) = cage_selection(source, row, column, mode)
    greville = _greville(source.v_knots)
    start, stop = greville[j], greville[next_j]
    at = float(start + fraction * (stop - start))
    if min(at - start, stop - at) <= MIN_KNOT_GAP:
        raise ValueError('The requested location is too close to an existing knot or row.')
    result = insert_local_column_knot(args, i, at)
    column_proof = form_chart(result).local_column
    candidates = [(abs(value - at), index) for index, value in enumerate(column_proof.v_positions)
                  if start < value < stop]
    if not candidates:
        raise ValueError('No new local cage pole fits inside the selected edge interval.')
    distance, pole = min(candidates)
    tied = [index for delta, index in candidates if abs(delta-distance) <= 1.e-12]
    if len(tied) > 1:
        if j+1 not in tied:
            raise ValueError('The new local cage pole is ambiguous in the selected interval.')
        pole = j+1
    return result, pole


def slide_local_column_knot(args, at):
    from copy import deepcopy

    if FORM_PLANE_LOCAL_COLUMN not in args:
        raise ValueError('Insert a local V knot before sliding the edge.')
    result = deepcopy(args)
    result[FORM_PLANE_LOCAL_COLUMN]['at'] = at
    form_chart(result)
    return result


def _local_column_pole_draft(args, pole, delta):
    from copy import deepcopy

    dx, dy, dz = _numbers(delta, 3, 100000., 'refined column XYZ offset')
    result = deepcopy(args)
    spec = result[FORM_PLANE_LOCAL_COLUMN]
    offsets = list(spec['offsets'])
    offsets[pole] = dz
    spec['offsets'] = offsets
    uv = list(spec.get('offsets_uv', ((0., 0.),) * len(offsets)))
    uv[pole] = [dx, dy]
    if any(value for pair in uv for value in pair):
        spec['offsets_uv'] = [list(pair) for pair in uv]
    else:
        spec.pop('offsets_uv', None)
    return result


def _require_local_column_pole(chart, pole):
    column = chart.local_column
    if column is None or type(pole) is not int or not 0 <= pole < len(column.poles):
        raise ValueError('Choose a refined V-column control point.')


def set_local_form_column_pole(args, pole, delta):
    """Replace one authored column offset in the original local XYZ frame."""
    _require_local_column_pole(form_chart(args), pole)
    result = _local_column_pole_draft(args, pole, delta)
    form_chart(result)
    return result


def insert_local_knot(args, row, at, *, mode='exact'):
    from copy import deepcopy

    if {*_LOCAL_REFINEMENTS,POINT_PAIR} & args.keys() or mode not in ('exact', 'simple'):
        raise ValueError('Only one local U knot can be inserted in this Form Plane.')
    previous = form_chart(args)
    count = len(previous.control_rows[0])
    result = deepcopy(args)
    result['local_row'] = {'row': row, 'at': at, 'offsets': [0.] * (count + 1)}
    refined = form_chart(result)
    if mode == 'simple':
        # Keep the original normal coordinates alongside one interpolated
        # height, instead of keeping all the exact Boehm combinations.
        # XY still uses the certified locally refined frame.
        index = bisect_right(previous.control_u_positions[row], at)
        old = [p[2] for p in previous.control_rows[row]]
        approx = (*old[:index], (old[index - 1] + old[index]) / 2., *old[index:])
        result['local_row']['offsets'] = [want - actual[2] for want, actual in
                                         zip(approx, refined.control_rows[row], strict=True)]
        form_chart(result)
    return result


def insert_form_local_edge(args, row, col, mode, fraction, *, insertion='exact'):
    """Refine the clicked U segment using its original control-parameter interval."""
    if mode != 'u_edge':
        raise ValueError('Choose a single U cage edge for relative local insertion.')
    if (type(fraction) not in (int,float) or not 0. < fraction < 1.
            or {*_LOCAL_REFINEMENTS,'global_knots','interior_point',POINT_PAIR,*CREASE_FIELDS,*FORM_EXTENSION_FIELDS}&args.keys()):
        raise ValueError('Relative local insertion needs a regular cage and a location between 0% and 100%.')
    if insertion not in ('exact','simple'):
        raise ValueError('Choose Exact or Simple insertion.')
    original=form_chart(args)
    (j,i),(other_j,other_i)=cage_selection(original,row,col,mode)
    start,stop=(original.control_u_positions[j][i],original.control_u_positions[other_j][other_i])
    at=float(start+fraction*(stop-start))
    if (min(at-start,stop-at)<=MIN_KNOT_GAP
            or min(abs(at-value) for value in original.u_knots)<=MIN_KNOT_GAP):
        raise ValueError('The requested location is too close to an existing knot or row.')
    result=insert_local_knot(args,j,at,mode=insertion)
    chart=form_chart(result)
    positions=chart.control_u_positions[j]
    allowed=[index for index,value in enumerate(positions)
             if 0<index<len(positions)-1 and start<value<stop]
    if not allowed:
        raise ValueError('No new local cage pole fits inside the selected edge interval.')
    near=min(allowed,key=lambda index:abs(positions[index]-at))
    equal=[index for index in allowed if abs(abs(positions[index]-at)-abs(positions[near]-at))<=1.e-12]
    if len(equal)>1:
        if i+1 not in equal:
            raise ValueError('The new local cage pole is ambiguous in the selected interval.')
        near=i+1
    return result,(j,near)


def slide_local_knot(args, at):
    from copy import deepcopy

    if 'local_row' not in args:
        raise ValueError('Insert a local U knot before sliding the edge.')
    result = deepcopy(args)
    result['local_row']['at'] = at
    form_chart(result)
    return result


def insert_global_form_edge(args, axis, at):
    """One exact Boehm insertion on every row of the chosen tensor axis."""
    from copy import deepcopy

    if (axis not in ('u', 'v') or type(at) not in (int, float) or not MIN_KNOT_GAP < at < 1. - MIN_KNOT_GAP
            or {*_LOCAL_REFINEMENTS, *CREASE_FIELDS, 'extension', 'interior_point', POINT_PAIR} & args.keys()):
        raise ValueError('Choose an interior U or V knot on a regular, uncreased Form Plane.')
    chart = form_chart(args)
    u, v = chart.u_knots, chart.v_knots
    knots = u if axis == 'u' else v
    index = axis == 'v'
    if args['spans'][index] >= MAX_SPANS or min(abs(at - old) for old in knots) <= MIN_KNOT_GAP:
        raise ValueError('Choose a new knot away from existing ones and keep at most eight spans.')
    rows = chart.native_rows if axis == 'u' else tuple(zip(*chart.native_rows))
    refined = tuple(_insert_row(knots, row, at) for row in rows)
    k = bisect_right(knots, at)
    knots = (*knots[:k], float(at), *knots[k:])
    u, v = (knots, v) if axis == 'u' else (u, knots)
    if axis == 'v':
        refined = tuple(zip(*refined))
    result = deepcopy(args)
    spans = list(result['spans'])
    spans[index] += 1
    result['spans'] = spans
    result['global_knots'] = {axis: list(values[DEGREE + 1:-(DEGREE + 1)])
                              for axis, values in (('u', u), ('v', v))}
    x, y, z = args['origin']
    width, length = args['span']
    result['heights'] = []
    offsets = []
    for row, vy in zip(refined, _greville(v), strict=True):
        for (px, py, pz), ux in zip(row, _greville(u), strict=True):
            result['heights'].append(pz - z)
            offsets.append([px - (x + width * ux), py - (y + length * vy)])
    if any(abs(value) > 1.e-10 for pair in offsets for value in pair):
        result['offsets_uv'] = offsets
    else:
        result.pop('offsets_uv', None)
    form_chart(result)
    return result


def bake_form_refinement(args):
    """Expose the exact refined native tensor net as the editable cage.

    This is not a resampling or shape fit. Local-row refinement and Insert
    Point already produce derived cubic tensor control nets; retain those
    exact controls, knot vectors and authored in-plane/height offsets.
    """
    from copy import deepcopy

    if {FORM_PLANE_LOCAL_TENSOR_BASIS,FORM_PLANE_LOCAL_TENSOR_MESH} & args.keys():
        raise ValueError('Keep the original independent two-axis Form basis controls; do not bake them into the derived tensor cage.')
    if ({*CREASE_FIELDS,*FORM_EXTENSION_FIELDS} & args.keys()
            or not {*_LOCAL_REFINEMENTS,'interior_point', POINT_PAIR} & args.keys()):
        raise ValueError('Bake a local or point refinement on an uncreased, unextended Form Plane.')
    chart=form_chart(args)
    u,v=chart.u_knots,chart.v_knots
    spans=[len(u)-7,len(v)-7]
    if any(not 1<=count<=MAX_SPANS for count in spans):
        raise ValueError('The refined tensor cage would exceed eight spans in a direction.')
    result=deepcopy(args)
    for key in _LOCAL_REFINEMENTS:
        result.pop(key, None)
    result.pop('interior_point',None)
    result.pop(POINT_PAIR,None)
    result.pop(POINT_PAIR_AXIS,None)
    result['spans']=spans
    result['global_knots']={'u':list(u[4:-4]),'v':list(v[4:-4])}
    x,y,z=args['origin']
    width,length=args['span']
    heights,offsets=[],[]
    for row,vy in zip(chart.native_rows,_greville(v),strict=True):
        for (px,py,pz),ux in zip(row,_greville(u),strict=True):
            heights.append(pz-z)
            offsets.append([px-(x+width*ux),py-(y+length*vy)])
    result['heights']=heights
    if any(abs(value)>1.e-12 for pair in offsets for value in pair):
        result['offsets_uv']=offsets
    else:
        result.pop('offsets_uv',None)
    form_chart(result)
    return result


def refine_form_cell(args,row,column,at_u=None,at_v=None):
    """Insert exact full tensor knots through one selected cage cell.

    Returns the independently editable refined cage and the control point
    nearest the two specified new parameters inside the selected cell.
    Unlike the one-point presentation, the full tensor cage can be
    refined again and every new control remains editable.
    """
    chart=form_chart(args)
    if {*_LOCAL_REFINEMENTS,'interior_point',POINT_PAIR,*CREASE_FIELDS,*FORM_EXTENSION_FIELDS}&args.keys():
        raise ValueError('Bake any local refinement before refining another regular control cell.')
    if (type(row) is not int or type(column) is not int
            or not 0<=row<len(chart.native_rows)-1 or not 0<=column<len(chart.native_rows[0])-1):
        raise ValueError('Choose an interior control cell.')
    if any(count>=MAX_SPANS for count in args['spans']):
        raise ValueError('Cell refinement needs space for another span in both directions.')
    parameters=[]
    for chosen,idx,knots in ((at_u,column,chart.u_knots),(at_v,row,chart.v_knots)):
        greville=_greville(knots)
        left,right=greville[idx:idx+2]
        def available(value):
            return (type(value) in (float,int) and math.isfinite(value)
                    and left+MIN_KNOT_GAP<value<right-MIN_KNOT_GAP
                    and all(abs(value-knot)>MIN_KNOT_GAP for knot in knots))
        if chosen is None:
            chosen=next((left+(right-left)*t for t in (.5,.47,.53,.37,.63,.24,.76)
                         if available(left+(right-left)*t)),None)
        if not available(chosen):
            raise ValueError('Choose a new U/V knot strictly inside the selected cell and away from existing knots.')
        parameters.append((float(chosen),left,right))
    result=insert_global_form_edge(args,'u',parameters[0][0])
    result=insert_global_form_edge(result,'v',parameters[1][0])
    refined=form_chart(result)
    anchor=[]
    for knots,(chosen,left,right) in zip((refined.u_knots,refined.v_knots),parameters,strict=True):
        greville=_greville(knots)
        candidates=[i for i,value in enumerate(greville) if left<value<right]
        if not candidates:
            raise ValueError('No new control pole fits inside this cell.')
        anchor.append(min(candidates,key=lambda i:(abs(greville[i]-chosen),i)))
    return result,(anchor[1],anchor[0])


def _regular_cage_for_slide(args, fraction):
    if (type(fraction) not in (float, int) or not -.45 <= fraction <= .45
            or {*_LOCAL_REFINEMENTS, *CREASE_FIELDS, 'extension', 'interior_point', POINT_PAIR} & args.keys()):
        raise ValueError('Slide Edge needs a regular cage and a relative distance between −45% and 45%.')
    return form_chart(args)


def _require_interior_slide_row(chart, axis, index):
    count = len(chart.native_rows[0]) if axis == 'u' else len(chart.native_rows)
    if axis not in ('u', 'v') or type(index) is not int or not 0 < index < count-1:
        raise ValueError('Select an interior control row, not a boundary.')


def _slide_regular_form_poles(args, chart, axis, selection, fraction):
    from copy import deepcopy

    moved = deepcopy(args)
    if not fraction:
        return moved
    heights = list(moved['heights'])
    uv = [list(pair) for pair in moved.get('offsets_uv', ((0., 0.),) * len(heights))]
    nu = len(chart.native_rows[0])
    sign, amount = (-1 if fraction < 0. else 1), abs(fraction)
    for j,i in selection:
        a,b = (j,i+sign) if axis == 'u' else (j+sign,i)
        point, adjacent = chart.native_rows[j][i], chart.native_rows[a][b]
        dx, dy, dz = (amount * (n - p) for n, p in zip(adjacent, point, strict=True))
        key = j * nu + i
        uv[key][0] += dx
        uv[key][1] += dy
        heights[key] += dz
    moved['heights'] = heights
    if any(value for pair in uv for value in pair):
        moved['offsets_uv'] = uv
    form_chart(moved)
    return moved


def slide_regular_form_edge(args, axis, index, fraction):
    """Slide an interior cage row toward an adjacent row without changing knots."""
    chart = _regular_cage_for_slide(args, fraction)
    _require_interior_slide_row(chart, axis, index)
    selection = (tuple((j,index) for j in range(len(chart.native_rows))) if axis == 'u' else
                 tuple((index,i) for i in range(len(chart.native_rows[0]))))
    return _slide_regular_form_poles(args,chart,axis,selection,fraction)


def regular_form_single_edge_slide_target(chart, row, col, mode):
    """Resolve the selected two poles and the in-plane transverse axis."""
    if mode not in ('u_edge','v_edge'):
        raise ValueError('Choose one U or V cage edge to slide.')
    selection = cage_selection(chart,row,col,mode)
    axis,index = ('v',row) if mode=='u_edge' else ('u',col)
    _require_interior_slide_row(chart,axis,index)
    return axis,selection


def slide_regular_form_single_edge(args, row, col, mode, fraction):
    """Move only the selected edge poles toward their native adjacent row."""
    chart = _regular_cage_for_slide(args,fraction)
    axis,selection = regular_form_single_edge_slide_target(chart,row,col,mode)
    return _slide_regular_form_poles(args,chart,axis,selection,fraction)


def cage_selection(chart, row, point, mode):
    if getattr(chart, 'local_column', None) is not None:
        raise ValueError('Bake the exact V-column refinement before editing the full cage.')
    if (type(row) is not int or type(point) is not int or not 0 <= row < len(chart.control_rows)
            or not 0 <= point < len(chart.control_rows[row])):
        raise ValueError('Choose a valid control point.')
    if mode == 'vertex':
        return ((row, point),)
    if mode not in ('u_edge', 'v_edge', 'face', 'u_row', 'v_col', 'faces_u', 'faces_v'):
        raise ValueError('Choose a vertex, edge or face.')
    if (chart.local_support_v is not None or getattr(chart,'row_mesh',None) is not None) and mode not in ('u_edge', 'u_row'):
        raise ValueError('Only a point or row edge can be transformed on a locally refined cage.')
    if mode == 'u_row':
        return tuple((row, i) for i in range(len(chart.control_rows[row])))
    if mode == 'v_col':
        return tuple((j, point) for j in range(len(chart.control_rows)))
    if mode == 'faces_u':
        if row + 1 >= len(chart.control_rows):
            raise ValueError('Choose the start point of a control edge or face.')
        return tuple((j, i) for j in (row, row + 1) for i in range(len(chart.control_rows[j])))
    if mode == 'faces_v':
        if point + 1 >= len(chart.control_rows[row]):
            raise ValueError('Choose the start point of a control edge or face.')
        return tuple((j, i) for j in range(len(chart.control_rows)) for i in (point, point + 1))
    adjacent = []
    if mode in ('u_edge', 'face'):
        if point + 1 >= len(chart.control_rows[row]):
            raise ValueError('Choose the start point of a control edge or face.')
        adjacent.append((row, point + 1))
    if mode in ('v_edge', 'face'):
        if row + 1 >= len(chart.control_rows):
            raise ValueError('Choose the start point of a control edge or face.')
        adjacent.append((row + 1, point))
    if mode == 'face':
        adjacent.append((row + 1, point + 1))
    return ((row, point), *adjacent)


def form_pick_sites(chart, mode):
    # Display pick markers on the exact polygonal cage: vertex, edge
    # midpoint or control-cell center. Marker enumeration matches the
    # selected topology even on the independently refined U row.
    anchor = {'u_row': 'u_edge', 'v_col': 'v_edge', 'faces_u': 'face', 'faces_v': 'face'}.get(mode, mode)
    result = []
    for row, points in enumerate(chart.control_rows):
        for point in range(len(points)):
            try:
                indices = cage_selection(chart, row, point, anchor)
            except ValueError:
                continue
            values = [chart.control_rows[j][i] for j, i in indices]
            center = tuple(sum(axis) / len(values) for axis in zip(*values, strict=True))
            result.append(((row, point), center))
    return tuple(result)



def form_extension_side(chart, anchor, mode, preferred='u+'):
    """Resolve the actual boundary under a cage pick, without guessing at corners."""
    row, col = anchor
    if not 0 <= row < len(chart.control_rows) or not 0 <= col < len(chart.control_rows[row]):
        return None
    sides = []
    if mode in ('vertex', 'u_edge', 'u_row'):
        if row == 0:
            sides.append('v-')
        if row == len(chart.control_rows) - 1:
            sides.append('v+')
    if mode in ('vertex', 'v_edge', 'v_col'):
        if col == 0:
            sides.append('u-')
        if col == len(chart.control_rows[row]) - 1:
            sides.append('u+')
    return sides[0] if len(sides) == 1 else preferred if preferred in sides else None


def adjacent_face_strip(first, second):
    if first is None or second is None:
        return None
    row, col = first
    other_row, other_col = second
    if row == other_row and abs(other_col - col) == 1:
        return 'faces_u'
    if col == other_col and abs(other_row - row) == 1:
        return 'faces_v'
    return None


def can_symmetrize_cage(args, axis):
    """The reflected parameter must have the same cubic knot basis."""
    if axis not in ('u', 'v') or {*_LOCAL_REFINEMENTS, *CREASE_FIELDS, 'extension', 'interior_point', POINT_PAIR} & args.keys():
        return False
    if 'global_knots' not in args:
        return True
    knots = args['global_knots'][axis]
    return all(abs(left + right - 1.) <= 1.e-12 for left, right in zip(knots, reversed(knots), strict=True))


def symmetrize_cage(args, axis, source):
    """Bake a symmetric regular cage around the midpoint of the chosen support span."""
    from copy import deepcopy

    form_chart(args)
    if not can_symmetrize_cage(args, axis):
        raise ValueError('Symmetry needs an uncreased regular cage with symmetric knots in the selected direction.')
    if source not in ('lower', 'upper', 'average'):
        raise ValueError('Choose which side of the Form cage to keep.')
    nu, nv = (n + DEGREE for n in args['spans'])
    heights = args['heights']
    offsets = args.get('offsets_uv', ((0., 0.),) * len(heights))
    axis_index = 0 if axis == 'u' else 1
    result = deepcopy(args)
    new_heights = list(heights)
    new_offsets = [list(pair) for pair in offsets]

    for j in range(nv):
        for i in range(nu):
            other_i, other_j = (nu - i - 1, j) if axis == 'u' else (i, nv - j - 1)
            index, mirror = j * nu + i, other_j * nu + other_i
            if index > mirror:
                continue
            if index == mirror:
                new_offsets[index][axis_index] = 0.
                continue
            if source == 'average':
                z = (heights[index] + heights[mirror]) * .5
                dx, dy = ((offsets[index][k] + (-1. if k == axis_index else 1.) * offsets[mirror][k]) * .5
                          for k in range(2))
            else:
                chosen = index if source == 'lower' else mirror
                z = heights[chosen]
                delta = list(offsets[chosen])
                if chosen == mirror:
                    delta[axis_index] *= -1.
                dx, dy = delta
            new_heights[index] = new_heights[mirror] = z
            new_offsets[index] = [dx, dy]
            new_offsets[mirror] = [-dx, dy] if axis_index == 0 else [dx, -dy]
    result['heights'] = new_heights
    if any(n for pair in new_offsets for n in pair):
        result['offsets_uv'] = new_offsets
    else:
        result.pop('offsets_uv', None)
    form_chart(result)
    return result


def transform_cage(args, row, point, mode, *, translation, rotation_axis, degrees, factor):
    chart = form_chart(args)
    selection = cage_selection(chart, row, point, mode)
    return _transform_cage_poles(args, chart, selection, translation=translation,
                                 rotation_axis=rotation_axis, degrees=degrees, factor=factor)


def _transform_cage_poles(args, chart, selection, *, translation, rotation_axis, degrees, factor):
    result = _form_pole_transform_draft(args, chart, selection, translation=translation,
                                        rotation_axis=rotation_axis, degrees=degrees, factor=factor)
    form_chart(result)
    return result


def _form_pole_transform_draft(args, chart, selection, *, translation, rotation_axis, degrees, factor, fraction=1.):
    from copy import deepcopy

    if chart.t_mesh is not None:
        raise ValueError('Choose an original T-mesh anchor instead of transforming the derived cage.')
    if chart.local_tensor_basis is not None or chart.local_tensor_mesh is not None:
        raise ValueError('Choose an original local Form basis child instead of transforming the derived cage.')
    translations = _numbers(translation, 3, 100000., 'translation')
    if (rotation_axis not in ('x', 'y', 'z') or type(degrees) not in (int, float)
            or type(factor) not in (int, float) or not -360. <= degrees <= 360.
            or not .1 <= factor <= 4.):
        raise ValueError('Enter a valid rotation and a scale between 0.1 and 4.')
    poles = [chart.control_rows[j][i] for j, i in selection]
    center = tuple(sum(axis) / len(poles) for axis in zip(*poles, strict=True))
    angle = math.radians(degrees)
    sine, cosine = math.sin(angle), math.cos(angle)
    orthogonal = {'x': (1, 2), 'y': (2, 0), 'z': (0, 1)}[rotation_axis]
    result = deepcopy(args)
    result['heights'] = list(result['heights'])
    nu = result['spans'][0] + DEGREE
    base_uv = [list(pair) for pair in result.get('offsets_uv', ((0., 0.),) * len(result['heights']))]
    local = result.get('local_row')
    mesh_rows = {record['row']:record for record in result.get(FORM_PLANE_ROW_MESH,())}
    if local is not None:
        row_uv = [list(pair) for pair in local.get('offsets_uv', ((0., 0.),) * (nu + 1))]
        local['offsets'] = list(local['offsets'])
    for (j, i), pole in zip(selection, poles, strict=True):
        delta = [v - c for v, c in zip(pole, center, strict=True)]
        a, b = orthogonal
        delta[a], delta[b] = cosine * delta[a] - sine * delta[b], sine * delta[a] + cosine * delta[b]
        shifts = [c + factor * d + translate - old
                  for c, d, translate, old in zip(center, delta, translations, pole, strict=True)]
        # Keep the no-XY representation when the edit does not affect XY.
        shifts = [fraction * value if abs(value) > 1.e-12 else 0. for value in shifts]
        if j in mesh_rows:
            offset = mesh_rows[j]['offsets_xyz'][i]
            mesh_rows[j]['offsets_xyz'][i] = [a+b for a,b in zip(offset,shifts,strict=True)]
        elif local is not None and local['row'] == j:
            local['offsets'][i] += shifts[2]
            for axis in range(2):
                row_uv[i][axis] += shifts[axis]
        else:
            k = i*nu+j if result.get(FORM_PLANE_ROW_MESH_AXIS)=='v' else j*nu+i
            result['heights'][k] += shifts[2]
            for axis in range(2):
                base_uv[k][axis] += shifts[axis]
    for values, params in [(base_uv, result)] + ([(row_uv, local)] if local is not None else []):
        if any(value for pair in values for value in pair):
            params['offsets_uv'] = values
        else:
            params.pop('offsets_uv', None)
    return result


def build_form_plane(args, plane=None):
    from UI.model.surface_body import SurfaceBody

    return SurfaceBody(_build_native_form_face(form_chart(args), plane), FORM_PLANE_KIND)


def _build_native_form_face(chart, plane=None):
    import build123d as cad
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.Geom import Geom_BSplineSurface
    from OCP.Standard import Standard_Failure
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.gp import gp_Pnt

    if plane is not None and not isinstance(plane, cad.Plane):
        raise ValueError('Select a valid earlier construction plane for the form.')

    def knot_arrays(expanded):
        unique = tuple((knot, sum(1 for _ in seq)) for knot, seq in groupby(expanded))
        values = TColStd_Array1OfReal(1, len(unique))
        multiples = TColStd_Array1OfInteger(1, len(unique))
        for i, (knot, count) in enumerate(unique, 1):
            values.SetValue(i, knot)
            multiples.SetValue(i, count)
        return values, multiples

    try:
        u_values, u_multiples = knot_arrays(chart.u_knots)
        v_values, v_multiples = knot_arrays(chart.v_knots)
        poles = TColgp_Array2OfPnt(1, len(chart.native_rows[0]), 1, len(chart.native_rows))
        for j, row in enumerate(chart.native_rows, 1):
            for i, pole in enumerate(row, 1):
                world = pole if plane is None else tuple(plane.from_local_coords(pole))
                if any(not -100000. <= p <= 100000. for p in world):
                    raise ValueError('World control points must lie within ±100000 mm.')
                poles.SetValue(i, j, gp_Pnt(*world))
        geom = Geom_BSplineSurface(poles, u_values, v_values, u_multiples, v_multiples,
                                  DEGREE, DEGREE, False, False)
        maker = BRepBuilderAPI_MakeFace(geom, chart.u_knots[0], chart.u_knots[-1],
                                      chart.v_knots[0], chart.v_knots[-1], 1.e-7)
        if not maker.IsDone():
            raise ValueError('The Form Plane cage did not produce an exact surface.')
        face = cad.Face(maker.Face())
    except Standard_Failure as error:
        raise ValueError('The Form Plane cage did not produce an exact surface.') from error
    if not face.is_valid or len(face.edges()) != 4 or not math.isfinite(face.area) or face.area <= 0.:
        raise ValueError('The Form Plane cage did not produce a valid surface.')
    if chart.holes:
        from UI.model.form_t_trim import trim_face

        return trim_face(face, [[list(point) for point in ring] for ring in chart.holes])
    return face
