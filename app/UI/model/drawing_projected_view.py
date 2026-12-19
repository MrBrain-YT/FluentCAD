"""Third-angle adjacent projection associated with the parent base view."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.drawing_base_view import (DrawingBaseView, PAPER_HEIGHT, PAPER_WIDTH, PAPER_MARGIN,
                                         drawing_body, project_drawing_face, view_bounds)

DRAWING_PROJECTED_VIEW_KIND = 'drawing_projected_view'
PLACEMENTS = ('right', 'left', 'above', 'below')
PLACEMENT_LABELS = dict(zip(PLACEMENTS, ('Right of parent', 'Left of parent', 'Above parent', 'Below parent')))
DUPLICATE_PLACEMENT = 'This base view already has a projected view in that direction.'


@dataclass(frozen=True)
class DrawingProjectedView:
    parent: DrawingBaseView
    child: DrawingBaseView
    placement: str
    offset: tuple


def rebuild_projected_view(parent, source, names, args):
    if (not isinstance(parent, DrawingBaseView) or not isinstance(args, dict)
            or set(args) != {'placement', 'gap'} or args['placement'] not in PLACEMENTS
            or type(args['gap']) not in (int, float) or not math.isfinite(args['gap'])
            or not 1. <= args['gap'] <= 75.):
        raise ValueError('Choose a base view, a projection direction and gap of 1 to 75 mm.')
    placement = args['placement']
    z, x = map(cad.Vector, parent.frame)
    y = z.cross(x)
    vectors = {'right': (x, -z), 'left': (-x, z), 'above': (y, x), 'below': (-y, x)}
    new_z, new_x = vectors[placement]
    body = drawing_body(source, names, parent.body_id)
    child = project_drawing_face(body, parent.body_id, placement, parent.scale,
                                 show_hidden=parent.show_hidden, custom_frame=(tuple(new_z), tuple(new_x)))
    left, right, low, high = view_bounds(parent)
    cl, cr, cb, ct = view_bounds(child)
    gap = args['gap']
    ox, oy = {'right': (right - cl + gap, 0.), 'left': (left - cr - gap, 0.),
              'above': (0., high - cb + gap), 'below': (0., low - ct - gap)}[placement]
    if (ox + cl < -PAPER_WIDTH / 2. + PAPER_MARGIN or ox + cr > PAPER_WIDTH / 2. - PAPER_MARGIN
            or oy + cb < -PAPER_HEIGHT / 2. + PAPER_MARGIN or oy + ct > PAPER_HEIGHT / 2. - PAPER_MARGIN):
        raise ValueError('The projected view and paper gap do not fit on the A4 sheet.')
    return DrawingProjectedView(parent, child, placement, (ox, oy))
