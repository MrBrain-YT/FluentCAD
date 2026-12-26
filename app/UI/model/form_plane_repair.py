"""Conservative replay of only the rejected Form Plane pole displacement."""
from copy import deepcopy
from dataclasses import dataclass

from UI.model.form_plane import (
    CREASE_FIELDS, FORM_EXTENSION_FIELDS, FormPlaneProjectionError, _form_pole_transform_draft, _numbers,
    build_form_plane, can_verify_form_point_directionally, cage_selection, directional_form_point, form_chart,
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
