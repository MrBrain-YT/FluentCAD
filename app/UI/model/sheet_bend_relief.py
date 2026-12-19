"""Symmetric straight and quarter-round bend-end reliefs."""

import math

from UI.model.sheet_cutout_clearance import distance_to_rectangle, separate_rectangles

RELIEF_WIDTH = 'bend_relief_width'
RELIEF_DEPTH = 'bend_relief_depth'
RELIEF_MODE = 'bend_relief_mode'
RELIEF_KEYS = frozenset((RELIEF_WIDTH, RELIEF_DEPTH))
RELIEF_MODE_ERROR = ('Bend relief requires one ordinary Edge Flange, a rectangular base, '
                     'and a bend angle up to 90°.')


def relief_size(args, number, length, width, thickness, angle):
    """Return axial setback per end and distance into the stationary sheet."""
    chosen = RELIEF_KEYS & args.keys()
    rounded = RELIEF_MODE in args
    if not chosen and not rounded:
        return None
    if rounded and args[RELIEF_MODE] != 'rounded':
        raise ValueError('Choose straight or rounded bend relief.')
    if (chosen != RELIEF_KEYS or angle > 90.
            or any(key in args for key in ('opposite', 'adjacent_side', 'open_hem', 'target_plane_id', 'height_datum'))):
        raise ValueError(RELIEF_MODE_ERROR)
    notch_width, depth = (number(args[key]) for key in (RELIEF_WIDTH, RELIEF_DEPTH))
    if (not 1.e-5 <= notch_width <= (width - thickness) / 2.
            or not 1.e-5 <= depth <= length - thickness - (notch_width if rounded else 0.)):
        raise ValueError('Bend relief must leave at least one sheet thickness of material across the bend and behind the notches.')
    return notch_width, depth


def validate_relief_cutouts(bounds, side, circles, rectangles, size, *, rounded=False):
    """Prove the relief cutters stay clear of existing through-holes in either view."""
    if size is None or not (circles or rectangles):
        return
    x0, x1, y0, y1 = bounds
    width = y1 - y0 if side.startswith('x') else x1 - x0
    transforms = {
        'x-min': lambda x, y: (x - x0, y - y0),
        'x-max': lambda x, y: (x1 - x, y - y0),
        'y-min': lambda x, y: (y - y0, x - x0),
        'y-max': lambda x, y: (y1 - y, x - x0),
    }
    coordinates = transforms[side]
    polygons = tuple(tuple(coordinates(*point) for point in corners) for corners in rectangles)
    disks = tuple((*coordinates(x, y), radius) for x, y, radius in circles)
    notch, depth = size
    clearance = 1.e-6
    msg = 'A base cutout is too close to the bend-end relief. Move the cutout or reduce the relief.'
    for edge_span, lo, hi in ((0., 0., notch), (width, width - notch, width)):
        corners = ((0., lo), (depth, lo), (depth, hi), (0., hi))
        # The physical rounded cutter is a disk centered at depth on the
        # outside sheet edge. Inboard of that center, its portion within
        # the sheet lies inside the rectangular cutter already checked.
        center = (depth, edge_span)
        for cx, cy, radius in disks:
            limit = radius + clearance
            gap = math.hypot(max(0., -cx, cx - depth), max(0., lo - cy, cy - hi))
            if gap <= limit or (rounded and math.dist(center, (cx, cy)) <= notch + limit):
                raise ValueError(msg)
        for polygon in polygons:
            if (not separate_rectangles(corners, polygon, clearance)
                    or rounded and distance_to_rectangle(center, polygon) <= notch + clearance):
                raise ValueError(msg)


def relieved_blank_outline(length, width, bend_start, size, *, rounded=False):
    if size is None:
        return ((0., 0.), (length, 0.), (length, width), (0., width))
    notch, depth = size
    station = bend_start - depth
    outside = station - notch if rounded else station
    return ((0., 0.), (outside, 0.), (station, notch), (length, notch),
            (length, width - notch), (station, width - notch), (outside, width), (0., width))


def relieved_blank_arcs(width, bend_start, size, *, rounded=False):
    if not rounded or size is None:
        return ()
    notch, depth = size
    station = bend_start - depth
    diagonal = notch / math.sqrt(2.)
    return ((1, (station - diagonal, diagonal)),
            (5, (station - diagonal, width - diagonal)))
