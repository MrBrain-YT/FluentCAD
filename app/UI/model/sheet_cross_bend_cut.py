"""One exact square-sided cut crossing complete bands of a parallel strip.

A developed axis-aligned rectangle becomes a set of exact prismatic and
annular cutters. The two across-sheet edges remain in their reviewed straight
panels. No spline, faceting or guessed bend allowance is used during refold.
"""
from dataclasses import dataclass
from math import isclose, isfinite

import build123d as cad

from UI.model.transforms import apply_to_body

CROSS_BEND_CUT = 'cross_bend'
_EDGE_MARGIN = 1.e-6
_FIELDS = frozenset(('first_panel', 'last_panel', 'first_offset', 'last_offset', 'y', 'height'))


@dataclass(frozen=True)
class StripWindow:
    left: float
    right: float
    y: float
    height: float

    @property
    def rectangle(self):
        return ((self.left + self.right)*.5, self.y, self.right - self.left, self.height, 0.)


def _values(data, keys):
    if any(type(data.get(key)) not in (int, float) or not isfinite(data[key]) for key in keys):
        raise ValueError('Enter finite dimensions for the rectangle across bends.')
    return tuple(float(data[key]) for key in keys)


def _check_span(y, height, width):
    if height <= 2.*_EDGE_MARGIN or not _EDGE_MARGIN < y-height*.5 < y+height*.5 < width-_EDGE_MARGIN:
        raise ValueError('Keep the rectangle across bends clear of both long stock edges.')


def resolve_cross_bend_cut(args, pattern):
    data = args.get(CROSS_BEND_CUT) if isinstance(args, dict) else None
    if not isinstance(data, dict) or set(data) != _FIELDS or set(args) != {CROSS_BEND_CUT}:
        raise ValueError('Invalid rectangle across bends.')
    first, last = data['first_panel'], data['last_panel']
    legs = pattern.straight_legs
    if type(first) is not int or type(last) is not int or not 0 <= first < last < len(legs):
        raise ValueError('The rectangle must cross at least one full bend between two straight panels.')
    a,b,y,height = _values(data, ('first_offset','last_offset','y','height'))
    _check_span(y,height,pattern.width)
    for offset, index in ((a,first),(b,last)):
        _,lo,hi = legs[index]
        if not _EDGE_MARGIN < offset < hi-lo-_EDGE_MARGIN:
            raise ValueError('A rectangle edge no longer fits on its original straight panel.')
    return StripWindow(legs[first][1]+a, legs[last][1]+b, y, height)


def capture_cross_bend_cut(x, y, width, height, pattern):
    x,y,width,height = _values(dict(x=x,y=y,width=width,height=height), ('x','y','width','height'))
    _check_span(y,height,pattern.width)
    if width <= 2.*_EDGE_MARGIN:
        raise ValueError('The rectangle width must be positive.')
    a,b = x - width*.5, x + width*.5
    results = []
    for edge in (a,b):
        for index,lo,hi in pattern.straight_legs:
            if lo+_EDGE_MARGIN < edge < hi-_EDGE_MARGIN:
                results.append((index, edge-lo))
                break
    if len(results) != 2 or not results[0][0] < results[1][0]:
        raise ValueError('The rectangle must cross at least one full bend between two straight panels.')
    (first,fo),(last,lo)=results
    return {CROSS_BEND_CUT:dict(first_panel=first,last_panel=last,first_offset=fo,last_offset=lo,y=y,height=height)}


def _strip_intervals(pattern):
    """Interleave leg ranges and developed bend ranges in the same order as the native segments."""
    for index, (_, first, last) in enumerate(pattern.straight_legs):
        yield first, last
        if index < len(pattern.stations):
            yield pattern.stations[index][0], pattern.stations[index][-1]


def _crossing_pieces(window, pattern, segments):
    from UI.model.sheet_parallel_bends import StripSegment

    for native, (left,right) in zip(segments, _strip_intervals(pattern), strict=True):
        a,b = max(left,window.left),min(right,window.right)
        if b <= a:
            continue
        t0,t1 = (a-left)/(right-left),(b-left)/(right-left)
        if not 0. <= t0 < t1 <= 1.:
            raise ValueError('The rectangle could not be located in the developed band.')
        length = native.length*(t1-t0)
        yield StripSegment(native.pose_at(t0),length,native.angle*(t1-t0),native.radius)


def cross_bend_cutter(frame, args, *, refold=False):
    """Return one volume cutter and its exact expected removed sheet volume."""
    window = resolve_cross_bend_cut(args,frame.pattern)
    source, world = (frame.folded,frame.folded_location) if refold else (frame.opened,frame.opened_location)
    cropped = tuple(_crossing_pieces(window,frame.pattern,source))
    if len(cropped) < 3 or any(piece.length <= 1.e-7 for piece in cropped):
        raise ValueError('The rectangle does not cross a complete valid bend.')
    thickness = frame.spec.thickness
    overshoot = min(max(2.e-6, thickness*1.e-4), min(bend.radius for bend in frame.spec.bends)*.2)
    if overshoot <= 1.e-7:
        raise ValueError('The bend is too thin to build a reliable cutter.')
    span = frame.spec.span
    travel = span * window.height
    y = span * (window.y - window.height*.5)
    prisms = tuple(cad.Solid.extrude(piece.exact_section(thickness + 2.*overshoot), travel)
                   for piece in cropped)
    union = prisms[0].fuse(*prisms[1:])
    parts = tuple(union.solids()) if hasattr(union,'solids') else ()
    length = sum(piece.length for piece in cropped)
    window_volume = length * thickness * window.height
    tool_volume = length * (thickness + 2.*overshoot) * window.height
    if (len(parts) != 1 or not parts[0].is_valid
            or not isclose(parts[0].volume,tool_volume,rel_tol=3.e-7,abs_tol=1.e-9)):
        raise ValueError('The across-bend cutter could not form one exact connected volume.')
    return parts[0].moved(world * cad.Pos(*tuple(y))), window_volume


def cut_across_strip(source, frame, args, *, refold=False):
    """Reject partial cuts, overlaps, or cuts that would damage an unrelated body."""
    from UI.model.sheet_parallel_bends import _box_separation

    tool, expected = cross_bend_cutter(frame,args,refold=refold)
    bodies = tuple(source.solids())
    if not bodies:
        raise ValueError('Choose an active parallel sheet before cutting it.')
    bounds = tool.bounding_box()
    if any(_box_separation(bounds,body.bounding_box()) <= 1.e-7 and tool.distance_to(body) <= 1.e-7
           for body in bodies[:-1]):
        raise ValueError('The rectangle across bends touches another body.')
    sheet = bodies[-1]
    result = sheet.cut(tool)
    parts = tuple(result.solids()) if hasattr(result,'solids') else ()
    if (len(parts) != 1 or not parts[0].is_valid
            or not isclose(sheet.volume-parts[0].volume,expected,rel_tol=1.e-6,abs_tol=1.e-8)):
        raise ValueError('The rectangle overlaps a prior cutout or did not cut one complete sheet thickness.')
    return apply_to_body(source,len(bodies)-1,lambda _body:parts[0])
