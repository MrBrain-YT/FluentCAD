"""Constrain view placement on the paper without touching projected model geometry."""

from UI.model.drawing_annotation_anchors import finite_pair
from UI.model.drawing_base_view import PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, view_bounds


def paper_view_box(view, offset):
    left, right, bottom, top = view_bounds(view)
    x, y = offset
    return left + x, right + x, bottom + y, top + y


def require_paper_view_space(view, offset, peers):
    x, y = finite_pair(offset, 'drawing view position', max(PAPER_WIDTH, PAPER_HEIGHT))
    left, right, bottom, top = paper_view_box(view, (x, y))
    width, height = PAPER_WIDTH / 2. - PAPER_MARGIN, PAPER_HEIGHT / 2. - PAPER_MARGIN
    epsilon = 1.e-7
    if left < -width - epsilon or right > width + epsilon or bottom < -height - epsilon or top > height + epsilon:
        raise ValueError('A view falls outside the usable paper area.')
    for peer, position in peers:
        a, b, c, d = paper_view_box(peer, position)
        if min(right, b) - max(left, a) > epsilon and min(top, d) - max(bottom, c) > epsilon:
            raise ValueError('Drawing views overlap on the sheet.')
    return x, y


def aligned_projection_position(view, point, decimals=3):
    """Project the pointer onto the projection rail and return its actual gap."""
    x, y = finite_pair(point, 'drawing view position', max(PAPER_WIDTH, PAPER_HEIGHT))
    a, b, c, d = view_bounds(view.parent)
    left, right, bottom, top = view_bounds(view.child)
    if view.placement == 'right':
        gap = round(x + left - b, decimals)
        offset = (b - left + gap, 0.)
    elif view.placement == 'left':
        gap = round(a - x - right, decimals)
        offset = (a - right - gap, 0.)
    elif view.placement == 'above':
        gap = round(y + bottom - d, decimals)
        offset = (0., d - bottom + gap)
    elif view.placement == 'below':
        gap = round(c - y - top, decimals)
        offset = (0., c - top - gap)
    else:
        raise ValueError('Choose an active aligned projection.')
    if not 1. <= gap <= 75.:
        raise ValueError('Choose an aligned projection gap from 1 to 75 mm.')
    return offset, gap


def point_for_projection_gap(view, gap):
    """Locate a numeric gap on the exact same rail used for pointer placement."""
    if type(gap) not in (int, float) or not 1. <= gap <= 75.:
        raise ValueError('Choose an aligned projection gap from 1 to 75 mm.')
    a, b, c, d = view_bounds(view.parent)
    left, right, bottom, top = view_bounds(view.child)
    if view.placement == 'right':
        return b - left + gap, 0.
    if view.placement == 'left':
        return a - right - gap, 0.
    if view.placement == 'above':
        return 0., d - bottom + gap
    if view.placement == 'below':
        return 0., c - top - gap
    raise ValueError('Choose an active aligned projection.')
