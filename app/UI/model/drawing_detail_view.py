"""An associated circular detail clipped natively in the projected view plane."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.drawing_base_view import (DrawingBaseView, MAX_VIEW_EDGES, PAPER_HEIGHT, PAPER_MARGIN,
                                         PAPER_WIDTH, SCALES, view_bounds)

DRAWING_DETAIL_VIEW_KIND = 'drawing_detail_view'


@dataclass(frozen=True)
class DetailDrawingView:
    parent: DrawingBaseView
    child: DrawingBaseView
    offset: tuple
    parent_circle: tuple
    child_circle: tuple


def rebuild_detail_view(parent, source, names, args):
    if (not isinstance(parent, DrawingBaseView) or not isinstance(args, dict)
            or set(args) != {'x', 'y', 'radius', 'scale'}
            or not all(type(args[key]) in (int, float) and math.isfinite(args[key]) for key in ('x', 'y', 'radius'))
            or not isinstance(args['scale'], str) or args['scale'] not in SCALES
            or not 1. <= args['radius'] <= 60.):
        raise ValueError('Choose a finite drawing detail center, radius and scale.')
    scale, old_scale = SCALES[args['scale']], SCALES[parent.scale]
    if scale <= old_scale:
        raise ValueError('The detail scale must enlarge the base drawing.')
    x, y, radius = args['x'], args['y'], args['radius']
    lo, hi, low, high = view_bounds(parent)
    if not (lo <= x <= hi and low <= y <= high):
        raise ValueError('The detail center must be within the base view bounds.')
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
    paper_radius = r * scale
    offset = (hi + 14. + paper_radius, 0.)
    if (offset[0] + paper_radius > PAPER_WIDTH / 2. - PAPER_MARGIN
            or paper_radius > PAPER_HEIGHT / 2. - PAPER_MARGIN):
        raise ValueError('The enlarged detail does not fit on the A4 sheet.')
    return DetailDrawingView(parent, child, offset, (x, y, radius), (*offset, paper_radius))
