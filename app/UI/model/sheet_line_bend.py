"""One symmetric developed bend about a full-width straight sketch line."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.parametric_sketch import build_sketch
from UI.model.sheet_base_flange import build_base_flange, flange_parameters
from UI.model.sheet_edge_flange import _rectangular_local_bounds, build_edge_flange, edge_flange_parameters
from UI.model.transforms import apply_to_body
from UI.model.surface_body import patch_planar_profile


LINE_BEND_KIND = 'sheet_line_bend'


class BendLineReferenceError(ValueError):
    """The saved curve no longer describes an unambiguous through bend."""


def line_bend_station(sheet, bounds, edge):
    x0, x1, y0, y1 = bounds
    if edge.geom_type != cad.GeomType.LINE:
        raise BendLineReferenceError('Choose a straight bend line spanning the sheet.')
    pairs = [tuple(sheet.plane.to_local_coords(v.center())) for v in edge.vertices()]
    tol = max(1.e-7, 1.e-9 * max(x1 - x0, y1 - y0))
    if len(pairs) != 2 or any(abs(p[2]) > tol for p in pairs):
        raise BendLineReferenceError('The bend line must lie on the source sketch plane.')
    for axis, across, span in ((0, (x0, x1), (y0, y1)), (1, (y0, y1), (x0, x1))):
        coord = tuple(p[axis] for p in pairs)
        along = sorted(p[1 - axis] for p in pairs)
        center = sum(coord) / 2.
        if (abs(coord[0] - coord[1]) <= tol and across[0] + tol < center < across[1] - tol
                and all(abs(v - w) <= tol for v, w in zip(along, span, strict=True))):
            return axis, center
    raise BendLineReferenceError('Choose an interior bend line reaching both opposite sheet edges.')


def line_bend_bounds(sheet, base_args):
    profile = patch_planar_profile(sheet, {'profile_key': base_args['profile_key']}).face
    return _rectangular_local_bounds(sheet, profile, allow_cutouts=False)


@dataclass(frozen=True)
class SheetLineBendLayout:
    stock: tuple
    fixed_length: float
    moving_length: float
    width: float
    side: str
    direction: str
    thickness: float
    radius: float
    angle: float


def describe_sheet_line_bend(sheet, base_args, line_sketch, args, number, base_number):
    if (set(args) != {'line_sketch', 'line_edge', 'toward', 'direction', 'radius', 'angle'}
            or args['toward'] not in ('min', 'max') or args['direction'] not in ('positive', 'negative')
            or not isinstance(args['line_edge'], str) or not 1 <= len(args['line_edge']) <= 4096):
        raise ValueError('Invalid sketch-line bend settings.')
    bounds = line_bend_bounds(sheet, base_args)
    edges = [edge for key, edge in getattr(line_sketch, 'projectable_curves', ()) if key == args['line_edge']]
    if len(edges) != 1:
        raise BendLineReferenceError('The saved bend line is unavailable or ambiguous.')
    axis, station = line_bend_station(sheet, bounds, edges[0])
    radius, angle = number(args['radius']), number(args['angle'])
    thickness = base_number(base_args['rule']['thickness'])
    if not (1.e-5 <= radius <= 1.e5 and 1. <= angle <= 175. and 1.e-5 <= thickness <= 1000.):
        raise ValueError('Use positive thickness and radius, and a bend angle from 1 to 175°.')
    x0, x1, y0, y1 = bounds
    span = ((x0, x1), (y0, y1))[axis]
    turn = 1. if args['toward'] == 'max' else -1.
    half = .5 * math.radians(angle) * (radius + thickness / 2.)
    fixed_tangent, moving_tangent = station - turn * half, station + turn * half
    length = (span[1] - moving_tangent) if turn > 0 else (moving_tangent - span[0])
    if not span[0] + 1.e-5 < fixed_tangent < span[1] - 1.e-5 or length < 1.e-5:
        raise ValueError('The bend zone leaves too little straight sheet on one side.')
    fixed_length = (fixed_tangent - span[0]) if turn > 0 else (span[1] - fixed_tangent)
    width = y1 - y0 if axis == 0 else x1 - x0
    if axis == 0:
        if turn > 0:
            x1 = fixed_tangent
        else:
            x0 = fixed_tangent
    elif turn > 0:
        y1 = fixed_tangent
    else:
        y0 = fixed_tangent
    return SheetLineBendLayout((x0, x1, y0, y1), fixed_length, length, width,
                               ('x' if axis == 0 else 'y') + '-' + args['toward'],
                               args['direction'], thickness, radius, angle)


def build_sheet_line_bend(sheet, base_args, base, line_sketch, args, number, base_number):
    layout = describe_sheet_line_bend(sheet, base_args, line_sketch, args, number, base_number)
    x0, x1, y0, y1 = layout.stock
    corners = dict(zip(('a', 'b', 'c', 'd'), ((x0, y0), (x1, y0), (x1, y1), (x0, y1)), strict=True))
    segments = [{'type': 'line', 'points': [start, end]} for start, end in zip('abcd', 'bcda', strict=True)]
    clipped = build_sketch(sheet.plane, segments, float, points=corners)
    if len(clipped.profile_keys) != 1 or clipped.profile_keys[0] is None:
        raise ValueError('The fixed portion of the bend could not form one rectangular profile.')
    shortened = flange_parameters(clipped.profile_keys[0], None, base_args['rule'], base_args['orientation'])
    new_base = build_base_flange(clipped, shortened, None, base_number)
    solids = tuple(base.solids())
    if not solids:
        raise ValueError('Bend needs the active flat Base Flange as its source.')
    aggregate = apply_to_body(base, len(solids) - 1, lambda _: new_base.solids()[0])
    edge_args = edge_flange_parameters(layout.side, layout.direction, layout.radius,
                                      layout.moving_length, layout.angle)
    output = build_edge_flange(clipped, shortened, aggregate, edge_args, float, base_number=base_number)
    if not math.isclose(output.volume, base.volume, rel_tol=2.e-7, abs_tol=1.e-8):
        raise ValueError('The line bend did not preserve the sheet volume.')
    return output
