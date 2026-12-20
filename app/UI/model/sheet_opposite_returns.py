"""Two independent parallel edge returns on one rectangular sheet base."""

from dataclasses import replace
from math import isclose, isfinite
from types import SimpleNamespace

from UI.model.sheet_edge_flange import (EDGE_FLANGE_DIRECTIONS, _rectangular_local_bounds,
                                       edge_flange_parameters, open_hem_dimensions, open_hem_parameters,
                                       resolve_flange_extent, rolled_hem_parameters)
from UI.model.sheet_parallel_bends import (PUNCH_LEG, StripBend, StripSpec, build_folded_strip,
                                           capture_strip_punch)
from UI.model.sheet_stock_cutouts import classify_stock_cutouts
from UI.model.surface_body import patch_planar_profile

END_TYPES = ('flange', 'open', 'teardrop', 'rolled')
HEIGHT_TYPES = ('straight', 'inner', 'outer', 'plane')


def _dimension(value):
    return ((type(value) in (int, float) and isfinite(value))
            or (isinstance(value, str) and 1 <= len(value.strip()) <= 256))


def opposite_return_arguments(args):
    if (not isinstance(args, dict) or set(args) != {'axis', 'ends'} or type(args['axis']) is not int
            or args['axis'] not in (0, 1) or not isinstance(args['ends'], list) or len(args['ends']) != 2):
        raise ValueError('Choose two opposite full edges on the rectangular sheet.')
    for row in args['ends']:
        if (not isinstance(row, dict) or row.get('mode') not in END_TYPES
                or row.get('direction') not in EDGE_FLANGE_DIRECTIONS):
            raise ValueError('Choose a type and bend direction for both outside edges.')
        common = {'mode', 'direction'}
        to_plane = row['mode'] == 'flange' and row.get('height') == 'plane'
        kinds = {'flange': {'radius', 'angle', 'height', 'target_plane_id' if to_plane else 'length'},
                 'open': {'gap', 'length'}, 'teardrop': {'gap', 'length', 'angle'}, 'rolled': {'gap'}}
        needed = kinds[row['mode']]
        if (set(row) != common | needed or
                row['mode'] == 'flange' and row['height'] not in HEIGHT_TYPES or
                any(not _dimension(row[key]) for key in needed - {'height', 'target_plane_id'})):
            raise ValueError('Enter valid dimensions for both edge returns.')
        if to_plane and (not isinstance(row['target_plane_id'], str)
                         or not 1 <= len(row['target_plane_id']) <= 128):
            raise ValueError('Choose an earlier construction plane for the flange end.')
    return args['axis'], tuple(args['ends'])


def opposite_return_dependencies(args):
    rows = args.get('ends')
    return {row['target_plane_id'] for row in rows
            if isinstance(row, dict) and isinstance(row.get('target_plane_id'), str)} if isinstance(rows, list) else set()


def _return_dimensions(side, row, sketch, base_args, number, base_number, results):
    mode, direction = row['mode'], row['direction']
    if mode == 'open':
        return open_hem_dimensions(open_hem_parameters(side, direction, row['gap'], row['length']), number)
    if mode == 'rolled':
        return open_hem_dimensions(rolled_hem_parameters(side, direction, row['gap']), number)
    if mode == 'teardrop':
        radius, length, angle = (number(row[key]) for key in ('gap', 'length', 'angle'))
        if not (1.e-5 <= radius * .5 <= 1.e5 and 1.e-5 <= length <= 1.e5 and 185. <= angle <= 265.):
            raise ValueError('Use a positive gap and return length, and a teardrop angle from 185° to 265°.')
        return radius * .5, length, angle
    height = row['height']
    plane_id = row.get('target_plane_id')
    projected = height in ('inner', 'outer')
    data = edge_flange_parameters(side, direction, row['radius'], row.get('length'), row['angle'],
                                  target_plane_id=plane_id, height_datum=height if projected else None,
                                  projected_height=projected)
    resolved = resolve_flange_extent(sketch, base_args, data, base_number, number, results.get(plane_id))
    radius, length, angle = (number(resolved[key]) for key in ('radius', 'length', 'angle'))
    if not (1.e-5 <= radius <= 1.e5 and 1.e-5 <= length <= 1.e5 and 1. <= angle <= 175.):
        raise ValueError('Use positive radius and straight length, and a bend angle from 1 to 175°.')
    return radius, length, angle


def describe_opposite_returns(sketch, base_args, args, number, base_number, results=None):
    axis, ends = opposite_return_arguments(args)
    profile = patch_planar_profile(sketch, {'profile_key': base_args['profile_key']}).face
    bounds = _rectangular_local_bounds(sketch, profile, allow_cutouts=True)
    thickness = base_number(base_args['rule']['thickness'])
    if not 1.e-5 <= thickness <= 1000.:
        raise ValueError('Use a positive sheet thickness within the supported range.')
    side = 'x' if axis == 0 else 'y'
    dimensions = tuple(_return_dimensions(f'{side}-{end}', row, sketch, base_args, number, base_number, results or {})
                       for end, row in zip(('min', 'max'), ends, strict=True))
    low, high = bounds[2*axis:2*axis+2]
    span_low, span_high = bounds[2*(1-axis):2*(1-axis)+2]
    base_length, width = high - low, span_high - span_low
    for (radius, length, _), row in zip(dimensions, ends, strict=True):
        if row['mode'] != 'flange':
            footprint = radius + thickness + length if row['mode'] in ('rolled', 'teardrop') else length
            if footprint >= base_length - 1.e-6:
                raise ValueError('The hem must end before the opposite edge.')
            if radius <= max(2.e-5, thickness * 2.e-5):
                raise ValueError('The hem gap is too small to keep the sheet surfaces separate.')
    first = StripBend(low, dimensions[0][0], dimensions[0][2], ends[0]['direction'])
    second = StripBend(high, dimensions[1][0], dimensions[1][2], ends[1]['direction'])
    # The middle station must return to the exact source's minimum edge
    # after alignment. Authored K is used for development only; the true
    # midsurface is used when locating the native folded stock.
    start = low - dimensions[0][1] - first.allowance(thickness, .5)
    spec = StripSpec(sketch.plane, axis, start, span_low, width, thickness, base_args['orientation'],
                     (dimensions[0][1], base_length, dimensions[1][1]), (first, second),
                     stationary=1, default_k=base_args['rule'].get('k_factor', .5))
    if not profile.inner_wires():
        return spec
    pattern = spec.develop(.5)
    stock_start = pattern.straight_legs[1][1]
    stock = classify_stock_cutouts(sketch, profile, bounds, axis)
    try:
        punches = tuple(capture_strip_punch({**record, 'x': record['x'] + stock_start},
                                            SimpleNamespace(pattern=pattern)) for record in stock.records())
    except ValueError as exc:
        raise ValueError('Existing stock cutouts must stay clear of both bend boundaries.') from exc
    if any(punch.get(PUNCH_LEG) != 1 for punch in punches):
        raise ValueError('Existing stock cutouts must remain on the stationary base.')
    return replace(spec, base_punches=punches)


def build_opposite_returns(source, spec):
    folded = build_folded_strip(source, spec)
    thickness = spec.thickness
    extra_length = spec.legs[0] + spec.legs[-1] + sum(bend.allowance(thickness, .5) for bend in spec.bends)
    expected = source.volume + spec.width * thickness * extra_length
    if not isclose(folded.volume, expected, rel_tol=2.e-7, abs_tol=1.e-8):
        raise ValueError('Opposite edge returns did not preserve the original sheet and both added legs.')
    return folded
