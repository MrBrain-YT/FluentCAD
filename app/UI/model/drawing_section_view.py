"""Associative orthographic section with exact cut faces and clipped hatch."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.drawing_base_view import (DrawingBaseView, PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES,
                                         drawing_body, project_drawing_face, view_bounds)

DRAWING_SECTION_VIEW_KIND = 'drawing_section_view'
SECTION_GAP = 14.
HATCH_SPACING = 3.
MAX_HATCH_LINES = 300


@dataclass(frozen=True)
class AssociatedSectionView:
    parent: DrawingBaseView
    child: DrawingBaseView
    offset: tuple
    cut_line: tuple
    hatch: tuple


def _hatch(halves, section, x, y, anchor, normal):
    factor = SCALES[section.scale]
    lo, hi, low, high = section.bounds
    points = ((lo, low), (lo, high), (hi, low), (hi, high))
    marks = [(v - u) / math.sqrt(2.) for u, v in points]
    start = math.ceil(min(marks) * factor / HATCH_SPACING)
    finish = math.floor(max(marks) * factor / HATCH_SPACING)
    if finish - start > MAX_HATCH_LINES:
        raise ValueError('The section would require too many hatch lines.')
    faces = tuple(face for solid in halves for face in solid.faces()
                  if face.geom_type == cad.GeomType.PLANE and abs((face.center() - anchor).dot(normal)) <= 1.e-7
                  and abs(face.normal_at().dot(normal)) >= 1. - 1.e-9)
    if not faces:
        raise ValueError('Could not find exact planar faces on the drawing section.')
    reach = math.hypot(hi - lo, high - low) + 1.

    def world(u, v):
        return anchor + x * u + y * v

    def paper(point):
        return ((point.dot(x) - (lo + hi) / 2.) * factor,
                (point.dot(y) - (low + high) / 2.) * factor)

    result = []
    for i in range(start, finish + 1):
        offset = i * HATCH_SPACING * math.sqrt(2.) / factor
        line = cad.Edge.make_line(world(lo - reach, lo - reach + offset),
                                  world(hi + reach, hi + reach + offset))
        for face in faces:
            common = BRepAlgoAPI_Common(line.wrapped, face.wrapped)
            if not common.IsDone():
                raise ValueError('Could not clip a section hatch line to the cut face.')
            if common.Shape().IsNull():
                continue
            for edge in cad.Compound.cast(common.Shape()).edges():
                if edge.length > 1.e-6:
                    result.append(tuple(paper(edge.position_at(t)) for t in (0., 1.)))
                    if len(result) > 4 * MAX_HATCH_LINES:
                        raise ValueError('The section has too many separate hatch intervals.')
    return tuple(result)


def rebuild_section_view(parent, source, names, args):
    if (not isinstance(parent, DrawingBaseView) or not isinstance(args, dict)
            or set(args) != {'axis', 'station', 'side'} or args['axis'] not in ('horizontal', 'vertical')
            or type(args['station']) not in (int, float) or not math.isfinite(args['station'])
            or type(args['side']) is not int or args['side'] not in (-1, 1)):
        raise ValueError('Choose a section direction, paper station and viewing side.')
    model = drawing_body(source, names, parent.body_id)
    z, x = map(cad.Vector, parent.frame)
    y = z.cross(x)
    factor = SCALES[parent.scale]
    horiz = args['axis'] == 'horizontal'
    lo, hi, low, high = view_bounds(parent)
    station = args['station']
    if not (low < station < high if horiz else lo < station < hi):
        raise ValueError('The section line must cross the base view interior.')
    a, b = parent.bounds[2:] if horiz else parent.bounds[:2]
    shift = (a + b) / 2. + station / factor
    axis = y if horiz else x
    normal = axis * args['side']
    along = x if horiz else -z
    anchor = axis * shift
    plane = cad.Plane(origin=anchor, x_dir=along, z_dir=normal)
    result, other = model.split(plane, keep=cad.Keep.BOTH)
    parts = [tuple(piece.solids()) if piece is not None and hasattr(piece, 'solids') else ()
             for piece in (result, other)]
    if any(not group or any(not item.is_valid or item.volume <= 1.e-8 for item in group) for group in parts):
        raise ValueError('The section must split the solid into valid pieces on both sides.')
    if not math.isclose(sum(body.volume for group in parts for body in group), model.volume, rel_tol=1.e-7, abs_tol=1.e-8):
        raise ValueError('The section cut did not preserve the total volume.')
    # Determine which side is away from the viewer by its signed center,
    # instead of depending on the kernel's return order.
    kept = [group for group in parts if all((body.center() - anchor).dot(normal) < -1.e-7 for body in group)]
    if len(kept) != 1:
        raise ValueError('The retained section side could not be determined uniquely.')
    solids, = kept
    child = project_drawing_face(cad.Part(list(solids)), parent.body_id, 'section', parent.scale,
                                 custom_frame=(tuple(normal), tuple(along)))
    left, right, bottom, top = view_bounds(child)
    if horiz:
        offset = (0., low - SECTION_GAP - top)
        mark = ((lo - 2., station), (hi + 2., station))
    else:
        offset = (hi + SECTION_GAP - left, 0.)
        mark = ((station, low - 2.), (station, high + 2.))
    ox, oy = offset
    if (ox + left < -PAPER_WIDTH/2 + PAPER_MARGIN or ox + right > PAPER_WIDTH/2 - PAPER_MARGIN
            or oy + bottom < -PAPER_HEIGHT/2 + PAPER_MARGIN or oy + top > PAPER_HEIGHT/2 - PAPER_MARGIN):
        raise ValueError('The section does not fit on the A4 sheet.')
    hatch = _hatch(solids, child, along, normal.cross(along), anchor, normal)
    return AssociatedSectionView(parent, child, offset, mark, hatch)
