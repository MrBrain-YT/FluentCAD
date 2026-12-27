"""Conservative replay of only the rejected Form Plane pole displacement."""
from copy import deepcopy
from dataclasses import dataclass
from math import cos, radians, sin

from UI.model.form_plane_cross_refinement import form_cross_pair_displacement
from UI.model.form_plane_point_pair import POINT_PAIR, POINT_PAIR_AXIS, POINT_PAIR_JOINT, oblique_pair_axis, require_oblique_offset
from UI.model.form_plane import (
    CREASE_FIELDS, FORM_EXTENSION_FIELDS, FORM_PLANE_LOCAL_COLUMN, FormPlaneProjectionError,
    _form_pole_transform_draft, _local_column_pole_draft, _numbers, _require_local_column_pole,
    build_form_plane, can_verify_form_point_directionally, cage_selection, directional_form_point, form_chart,
    verify_weighted_form_plane,
)


@dataclass(frozen=True)
class ReducedFormMovement:
    proposal: dict
    fraction: float
    surface: object


def supports_reduced_form_movement(args):
    return not ({*CREASE_FIELDS, *FORM_EXTENSION_FIELDS} & args.keys())


def _inserted_point_displacement(args, delta, directional):
    source = form_chart(args)
    if source.inserted_pole is None:
        raise ValueError('Insert an independent point before moving it in the support plane.')
    if directional is not None and type(directional) is not bool:
        raise ValueError('Choose a valid inserted-point verification mode.')
    selected = directional_form_point(args) if directional is None else directional
    if selected and not can_verify_form_point_directionally(args):
        raise ValueError('Directional verification requires one shifted inserted point on an unshifted regular cage.')
    movement = _numbers(delta, 2, 100000., 'inserted point X/Y displacement')
    initial = _numbers(args['interior_point'].get('in_plane', (0., 0.)), 2, 100000., 'inserted point X/Y offset')

    def draft(fraction):
        result = deepcopy(args)
        point = result['interior_point']
        shift = [previous + fraction * step for previous, step in zip(initial, movement, strict=True)]
        if any(abs(value) > 1.e-12 for value in shift):
            point['in_plane'] = shift
        else:
            point.pop('in_plane', None)
        if selected and 'in_plane' in point:
            point['verification'] = 'directional'
        else:
            point.pop('verification', None)
        return result

    return draft


def move_inserted_form_point(args, delta, *, directional=None):
    draft = _inserted_point_displacement(args, delta, directional)
    result = draft(1.)
    form_chart(result)
    return result


def reduce_inserted_form_movement(args, delta, *, plane=None, directional=None):
    draft = _inserted_point_displacement(args, delta, directional)
    # A user can select a different verifier between edits. Bisection
    # starts only if the existing position passes the selected verifier.
    try:
        source = form_chart(draft(0.))
    except FormPlaneProjectionError as error:
        raise ValueError('The current point does not pass the selected verification.') from error
    return _reduce_draft(source, draft, plane)


def _local_column_displacement(args, pole, delta):
    source = form_chart(args)
    _require_local_column_pole(source, pole)
    movement = _numbers(delta, 2, 100000., 'refined V pole X/Y displacement')
    spec = args[FORM_PLANE_LOCAL_COLUMN]
    initial = spec['offsets_uv'][pole] if 'offsets_uv' in spec else (0., 0.)
    height = spec['offsets'][pole]

    def draft(fraction):
        x, y = (old + fraction * step for old, step in zip(initial, movement, strict=True))
        return _local_column_pole_draft(args, pole, (x, y, height))

    return source, draft


def move_local_form_column_pole(args, pole, delta):
    _, draft = _local_column_displacement(args, pole, delta)
    proposal = draft(1.)
    form_chart(proposal)
    return proposal


def reduce_local_form_column_movement(args, pole, delta, *, plane=None):
    """Retry on the same affine pole trajectory, with the original knots and UV metric."""
    source, draft = _local_column_displacement(args, pole, delta)
    return _reduce_draft(source, draft, plane)


def _whole_local_column_displacement(args, delta):
    source = form_chart(args)
    if source.local_column is None:
        raise ValueError('Insert a local V column before moving the whole column.')
    movement = _numbers(delta, 2, 100000., 'refined V column X/Y displacement')
    return source, _local_column_xy_draft(args, (movement,) * len(source.local_column.poles))


def _local_column_xy_draft(args, displacements):
    spec = args[FORM_PLANE_LOCAL_COLUMN]
    initial = spec.get('offsets_uv', ((0., 0.),) * len(displacements))

    def draft(fraction):
        result = deepcopy(args)
        result_spec = result[FORM_PLANE_LOCAL_COLUMN]
        shifts = [[x + fraction * dx, y + fraction * dy]
                  for (x, y), (dx, dy) in zip(initial, displacements, strict=True)]
        if any(value for pair in shifts for value in pair):
            result_spec['offsets_uv'] = shifts
        else:
            result_spec.pop('offsets_uv', None)
        return result

    return draft


def move_whole_local_form_column(args, delta):
    """Certify all refined V poles together after one common local X/Y translation."""
    _, draft = _whole_local_column_displacement(args, delta)
    result = draft(1.)
    form_chart(result)
    return result


def reduce_whole_local_form_column_movement(args, delta, *, plane=None):
    """Return only a preview of a shorter move on the same common vector."""
    source, draft = _whole_local_column_displacement(args, delta)
    return _reduce_draft(source, draft, plane)


def _reorient_local_column_draft(args, pivot, degrees, factor):
    source = form_chart(args)
    _require_local_column_pole(source, pivot)
    angle, = _numbers((degrees,), 1, 180., 'refined V column rotation angle')
    scale, = _numbers((factor,), 1, 4., 'refined V column scale factor')
    if scale < .25:
        raise ValueError('Enter a V-column scale factor between 0.25 and 4.')
    cx, cy, _ = source.local_column.poles[pivot]
    cosine, sine = cos(radians(angle)), sin(radians(angle))
    displacement = []
    for index, (x, y, _) in enumerate(source.local_column.poles):
        if index == pivot:
            displacement.append((0., 0.))
            continue
        dx, dy = x - cx, y - cy
        # Original → full target displacements in the fixed support frame.
        displacement.append((scale * (cosine * dx - sine * dy) - dx,
                             scale * (sine * dx + cosine * dy) - dy))
    return source, _local_column_xy_draft(args, displacement)


def orient_whole_local_form_column(args, pivot, *, degrees=0., factor=1.):
    """Apply one planar rotation and scale about an authored, unchanged refined pole."""
    _, draft = _reorient_local_column_draft(args, pivot, degrees, factor)
    result = draft(1.)
    form_chart(result)
    return result


def reduce_whole_local_form_column_orientation(args, pivot, *, degrees=0., factor=1., plane=None):
    """Interpolate the pole displacements, not the angle or factor, about the same pivot."""
    source, draft = _reorient_local_column_draft(args, pivot, degrees, factor)
    return _reduce_draft(source, draft, plane)


_KEEP_PAIR_AXIS = object()


def _pair_displacement(args, slot, delta, axis):
    form_chart(args)
    if POINT_PAIR not in args or type(slot) is not int or slot not in (0,1):
        raise ValueError('Choose the first or second inserted point.')
    movement = _numbers(delta,2,100000.,'inserted point X/Y displacement')
    selected_axis = args.get(POINT_PAIR_AXIS) if axis is _KEEP_PAIR_AXIS else axis
    oblique = oblique_pair_axis(selected_axis)
    if not oblique and selected_axis not in (None,'x','y',POINT_PAIR_JOINT):
        raise ValueError('Choose a valid common axis for the two inserted points.')
    initial = _numbers(args[POINT_PAIR][slot].get('in_plane',(0.,0.)),2,100000.,'inserted point X/Y offset')
    if oblique:
        require_oblique_offset(initial, selected_axis)
        require_oblique_offset(movement, selected_axis)

    def draft(fraction):
        result = deepcopy(args)
        point = result[POINT_PAIR][slot]
        if selected_axis is None:
            result.pop(POINT_PAIR_AXIS,None)
        else:
            result[POINT_PAIR_AXIS] = selected_axis
        shift = [old + fraction*step for old,step in zip(initial,movement,strict=True)]
        if oblique:
            shift[1] = selected_axis * shift[0]
        elif selected_axis in ('x','y') and shift[int(selected_axis == 'x')] != 0.:
            raise ValueError('Both inserted points must move only along the chosen common axis.')
        if any(abs(value)>1.e-12 for value in shift):
            point['in_plane'] = shift
        else:
            point.pop('in_plane',None)
        return result

    return draft


def move_form_pair_point(args, slot, delta, *, axis=_KEEP_PAIR_AXIS):
    result = _pair_displacement(args,slot,delta,axis)(1.)
    form_chart(result)
    return result


def reduce_form_pair_point(args, slot, delta, *, plane=None, axis=_KEEP_PAIR_AXIS):
    draft = _pair_displacement(args,slot,delta,axis)
    try:
        start = form_chart(draft(0.))
    except FormPlaneProjectionError as error:
        raise ValueError('The current point pair does not pass the selected verification.') from error
    return _reduce_draft(start,draft,plane)


def reduce_form_cage_movement(args, row, pole, mode, *, plane=None, **options):
    """Retry the same selected poles on the same regular or local-row cage.

    The displacement per saved pole scales linearly; changing the angle
    or scale fields themselves would follow a different path. An inserted
    point's fixed knot insertion and elevation are affine as well. With knots
    and projection frame fixed, the maximum-derivative certificate is a
    convex function of the fraction. No knot or untouched pole is edited.
    """
    if not supports_reduced_form_movement(args):
        raise ValueError('Reduce movement requires an uncreased, unextended Form Plane.')
    source = form_chart(args)
    selected = cage_selection(source, row, pole, mode)

    def draft(fraction):
        return _form_pole_transform_draft(args, source, selected, **options, fraction=fraction)

    return _reduce_draft(source, draft, plane)


def preview_weighted_form_movement(args, row, pole, mode, *, plane=None, **options):
    source = form_chart(args)
    selected = cage_selection(source,row,pole,mode)
    original = _form_pole_transform_draft(args,source,selected,**options)
    reviewed = verify_weighted_form_plane(original)
    return ReducedFormMovement(reviewed,1.,build_form_plane(reviewed,plane))



def reduce_form_cross_pair_movement(args, *, row_pole, row_delta, column_pole, column_delta, plane=None):
    """Preview one common fraction; never substitute new knots, directions or poles."""
    source, draft = form_cross_pair_displacement(args, row_pole=row_pole, row_delta=row_delta,
                                                column_pole=column_pole, column_delta=column_delta)
    return _reduce_draft(source, draft, plane)

@dataclass(frozen=True)
class PreservedFormCrossMovement:
    proposal: dict
    protected: str
    row_fraction: float
    column_fraction: float
    surface: object


def reduce_form_cross_movement_preserving(args, *, protected, row_pole, row_delta, column_pole, column_delta, plane=None):
    """Keep the selected row or column displacement in full; shorten only its partner."""
    if protected not in ('row', 'column'):
        raise ValueError('Choose which Form crossing movement must stay at its full length.')
    _, draft = form_cross_pair_displacement(args, row_pole=row_pole, row_delta=row_delta,
                                           column_pole=column_pole, column_delta=column_delta)
    start = draft(0.)
    on_row = draft(1., column_fraction=0.)
    on_column = draft(0., column_fraction=1.)
    if start == on_row or start == on_column:
        raise ValueError('Enter nonzero movements for both Form crossing poles before preserving one of them.')

    def slice_draft(fraction):
        if protected == 'row':
            return draft(1., column_fraction=fraction)
        return draft(fraction, column_fraction=1.)

    # Certification is over the actual two-axis final control net. The
    # search starts from the protected edit alone, never from a rescaled
    # version of it; only the partner's authored direction can vary.
    try:
        protected_start = form_chart(slice_draft(0.))
    except FormPlaneProjectionError as error:
        raise ValueError('The retained Form crossing movement could not be certified on its own.') from error
    candidate = _reduce_draft(protected_start, slice_draft, plane)
    return PreservedFormCrossMovement(
        candidate.proposal, protected,
        1. if protected == 'row' else candidate.fraction,
        1. if protected == 'column' else candidate.fraction,
        candidate.surface,
    )


def _reduce_draft(source, draft, plane):
    try:
        form_chart(draft(1.))
    except FormPlaneProjectionError:
        pass
    else:
        raise ValueError('The requested Form Plane movement already passes the no-fold check.')
    if source.projection_bound > .849:
        raise ValueError('The starting Form Plane is too close to the no-fold bound to reduce this move.')
    margin = max(.83, source.projection_bound)
    low, high = 0., 1.
    for _ in range(32):
        middle = (low + high) / 2.
        try:
            bound = form_chart(draft(middle)).projection_bound
        except FormPlaneProjectionError:
            high = middle
            continue
        if bound <= margin:
            low = middle
        else:
            high = middle
    fraction = low * .999
    if fraction < 1.e-5:
        raise ValueError('No nonzero part of this movement can be repaired safely.')
    proposal = draft(fraction)
    surface = build_form_plane(proposal, plane)
    return ReducedFormMovement(proposal, fraction, surface)
