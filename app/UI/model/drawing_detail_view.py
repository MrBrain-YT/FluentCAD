"""An associated circular detail clipped natively in the projected view plane."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.drawing_base_view import (DrawingBaseView, MAX_VIEW_EDGES, PAPER_HEIGHT, PAPER_MARGIN,
                                         PAPER_WIDTH, SCALES, view_bounds)

DRAWING_DETAIL_VIEW_KIND = 'drawing_detail_view'

MANUAL_DETAIL_DESTINATION = 'destination'
MANUAL_DETAIL_ARCHIVE = 611

@dataclass(frozen=True)
class DetailDrawingView:
    parent: DrawingBaseView
    child: DrawingBaseView
    offset: tuple
    parent_circle: tuple
    child_circle: tuple


def detail_paper_radius(parent, scale, radius):
    if (not isinstance(parent, DrawingBaseView) or not isinstance(scale, str) or scale not in SCALES
            or type(radius) not in (int, float) or not math.isfinite(radius) or not 1. <= radius <= 60.):
        raise ValueError('Choose a finite drawing detail center, radius and scale.')
    if SCALES[scale] <= SCALES[parent.scale]:
        raise ValueError('The detail scale must enlarge the base drawing.')
    return radius / SCALES[parent.scale] * SCALES[scale]


def detail_destination_circle(parent, scale, radius, destination, peers=()):
    """Validate a manual child footprint in absolute A4 paper millimeters."""
    if (not isinstance(destination, (list, tuple)) or len(destination) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in destination)):
        raise ValueError('Choose finite paper coordinates for the enlarged detail.')
    u, v = map(float, destination)
    r = detail_paper_radius(parent, scale, radius)
    left, right, bottom, top = u - r, u + r, v - r, v + r
    clear_x, clear_y = PAPER_WIDTH / 2. - PAPER_MARGIN, PAPER_HEIGHT / 2. - PAPER_MARGIN
    if left < -clear_x or right > clear_x or bottom < -clear_y or top > clear_y:
        raise ValueError('The enlarged detail does not fit on the A4 sheet.')
    for other, (dx, dy) in ((parent, (0., 0.)), *peers):
        a, b, c, d = view_bounds(other)
        if (min(right, b + dx) - max(left, a + dx) > 1.e-7
                and min(top, d + dy) - max(bottom, c + dy) > 1.e-7):
            raise ValueError('The enlarged detail overlaps an existing drawing view.')
    return u, v, r


def rebuild_detail_view(parent, source, names, args):
    if (not isinstance(parent, DrawingBaseView) or not isinstance(args, dict)
            or set(args) - {MANUAL_DETAIL_DESTINATION} != {'x', 'y', 'radius', 'scale'}
            or not all(type(args[key]) in (int, float) and math.isfinite(args[key]) for key in ('x', 'y', 'radius'))):
        raise ValueError('Choose a finite drawing detail center, radius and scale.')
    x, y, radius = args['x'], args['y'], args['radius']
    paper_radius = detail_paper_radius(parent, args['scale'], radius)
    old_scale = SCALES[parent.scale]
    lo, hi, low, high = view_bounds(parent)
    if not (lo <= x <= hi and low <= y <= high):
        raise ValueError('The detail center must be within the base view bounds.')
    if MANUAL_DETAIL_DESTINATION in args:
        offset = detail_destination_circle(parent, args['scale'], radius, args[MANUAL_DETAIL_DESTINATION])[:2]
    else:
        offset = (hi + 14. + paper_radius, 0.)
        if (offset[0] + paper_radius > PAPER_WIDTH / 2. - PAPER_MARGIN
                or paper_radius > PAPER_HEIGHT / 2. - PAPER_MARGIN):
            raise ValueError('The enlarged detail does not fit on the A4 sheet.')
    a, b, c, d = parent.bounds
    cx, cy = (a + b) / 2. + x / old_scale, (c + d) / 2. + y / old_scale
    r = radius / old_scale
    rim = cad.Edge.make_circle(r, plane=cad.Plane(origin=(cx, cy, 0.)))
    disk = cad.Face(cad.Wire([rim]))

    def clip(edges):
        captured = []
        for edge in edges:
            common = BRepAlgoAPI_Common(edge.wrapped, disk.wrapped)
            if not common.IsDone():
                raise ValueError('Could not clip the native drawing curves for this detail.')
            if not common.Shape().IsNull():
                captured.extend(piece for piece in cad.Compound.cast(common.Shape()).edges() if piece.length > 1.e-6)
            if len(captured) > MAX_VIEW_EDGES:
                raise ValueError('The detail would contain too many edges.')
        return tuple(captured)

    visible, hidden = clip(parent.visible), clip(parent.hidden)
    if not visible:
        raise ValueError('The circle encloses no visible drawing curves.')
    child = DrawingBaseView(parent.body_id, 'detail', args['scale'], visible, hidden, parent.frame,
                            (cx - r, cx + r, cy - r, cy + r), parent.show_hidden)
    return DetailDrawingView(parent, child, offset, (x, y, radius), (*offset, paper_radius))
