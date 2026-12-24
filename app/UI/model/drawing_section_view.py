"""Associative orthographic section with exact cut faces and clipped hatch."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.drawing_annotation_anchors import finite_pair, paper_anchor, validate_annotation_frame
from UI.model.drawing_base_view import (DrawingBaseView, PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES,
                                         drawing_body, project_drawing_face, view_bounds)

from UI.model.drawing_paper_position import require_paper_view_space

DRAWING_SECTION_VIEW_KIND = 'drawing_section_view'
MANUAL_SECTION_DESTINATION = 'destination'
MANUAL_SECTION_ARCHIVE = 612
SECTION_GAP = 14.
HATCH_SPACING = 3.
MAX_HATCH_LINES = 300
SECTION_PLACEMENTS = ('bottom', 'top', 'left', 'right')


@dataclass(frozen=True)
class AssociatedSectionView:
    parent: DrawingBaseView
    child: DrawingBaseView
    offset: tuple
    cut_line: tuple
    hatch: tuple
    arrows: tuple = ()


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


def _kept_section_solids(model, anchor, normal, along):
    plane = cad.Plane(origin=anchor, x_dir=along, z_dir=normal)
    result, other = model.split(plane, keep=cad.Keep.BOTH)
    parts = [tuple(piece.solids()) if piece is not None and hasattr(piece, 'solids') else ()
             for piece in (result, other)]
    if any(not group or any(not item.is_valid or item.volume <= 1.e-8 for item in group) for group in parts):
        raise ValueError('The section must split the solid into valid pieces on both sides.')
    if not math.isclose(sum(body.volume for group in parts for body in group), model.volume, rel_tol=1.e-7, abs_tol=1.e-8):
        raise ValueError('The section cut did not preserve the total volume.')
    # The kernel does not promise a return order. Retain the side behind
    # the cutting plane using the explicitly chosen view normal.
    kept = [group for group in parts if all((body.center() - anchor).dot(normal) < -1.e-7 for body in group)]
    if len(kept) != 1:
        raise ValueError('The retained section side could not be determined uniquely.')
    return kept[0]


def _checked_section_bounds(child,offset):
    left,right,bottom,top=view_bounds(child)
    x,y=offset
    if (x + left < -PAPER_WIDTH/2 + PAPER_MARGIN - 1.e-7 or x + right > PAPER_WIDTH/2 - PAPER_MARGIN + 1.e-7
            or y + bottom < -PAPER_HEIGHT/2 + PAPER_MARGIN - 1.e-7
            or y + top > PAPER_HEIGHT/2 - PAPER_MARGIN + 1.e-7):
        raise ValueError('The section does not fit on the A4 sheet.')



def _section_offset(parent, child, automatic, args):
    if MANUAL_SECTION_DESTINATION in args:
        return require_paper_view_space(child, args[MANUAL_SECTION_DESTINATION], ((parent, (0., 0.)),))
    _checked_section_bounds(child, automatic)
    return automatic


def _line_clip(first, second, box):
    """Printable portion of an infinite straight cut in the base-view box."""
    u,v=second[0]-first[0],second[1]-first[1]
    length=math.hypot(u,v)
    if length <= .2:
        raise ValueError('Choose two different points for the section line.')
    direction=(u/length,v/length)
    lo,hi=-math.inf,math.inf
    for p,d,left,right in ((first[0],direction[0],box[0],box[1]),(first[1],direction[1],box[2],box[3])):
        if abs(d)<=1.e-12:
            if not left+1.e-6<p<right-1.e-6:
                raise ValueError('The section line must cross the base view interior.')
            continue
        a,b=sorted(((left-p)/d,(right-p)/d))
        lo,hi=max(lo,a),min(hi,b)
    if not math.isfinite(lo) or not math.isfinite(hi) or hi-lo<=.2:
        raise ValueError('The section line must cross the base view interior.')
    point=lambda t:(first[0]+t*direction[0],first[1]+t*direction[1])
    return point(lo-2.),point(hi+2.)


def oblique_cut_preview(parent, points):
    if not isinstance(points,(list,tuple)) or len(points)!=2:
        raise ValueError('Choose two different points for the section line.')
    a,b=(finite_pair(p,'model section point') for p in points)
    return _line_clip(paper_anchor(parent,a),paper_anchor(parent,b),view_bounds(parent))


def _direction_arrows(mark,side):
    a,b=mark
    length=math.dist(a,b)
    u=((b[0]-a[0])/length,(b[1]-a[1])/length)
    direction=(u[1]*side,-u[0]*side)
    geometry=[]
    for base in (a,b):
        tail=(base[0]-direction[0]*2.2,base[1]-direction[1]*2.2)
        tip=(base[0]+direction[0]*2.2,base[1]+direction[1]*2.2)
        head=(tip[0]-direction[0]*1.3,tip[1]-direction[1]*1.3)
        arms=tuple((head[0]+u[0]*d,head[1]+u[1]*d) for d in (-.65,.65))
        geometry.extend(((tail,tip),(tip,arms[0]),(tip,arms[1])))
    limits=(PAPER_WIDTH*.5-1.,PAPER_HEIGHT*.5-1.)
    if any(any(abs(c)>bound for c,bound in zip(point,limits)) for line in geometry for point in line):
        raise ValueError('The oblique section markers fall outside the paper.')
    return tuple(geometry)



def _rebuild_oblique(parent,source,names,args):
    if (set(args) - {MANUAL_SECTION_DESTINATION} != {'axis','points','side','frame','placement','gap'}
            or type(args['side']) is not int or args['side'] not in (-1,1)
            or args['placement'] not in SECTION_PLACEMENTS or type(args['gap']) not in (int,float)
            or not 8.<=args['gap']<=40.):
        raise ValueError('Choose an oblique line, viewing side, adjacent paper side and section gap.')
    validate_annotation_frame(parent,args)
    mark=oblique_cut_preview(parent,args['points'])
    first,second=(finite_pair(p,'model section point') for p in args['points'])
    z,x=map(cad.Vector,parent.frame)
    y=z.cross(x)
    along=(x*(second[0]-first[0])+y*(second[1]-first[1])).normalized()
    normal=z.cross(along)*args['side']
    # Coordinates are from the orthographic projection origin, not current
    # paper position. Centering and changing paper scale never move the cut.
    point=x*first[0]+y*first[1]
    anchor=normal*normal.dot(point)
    model=drawing_body(source,names,parent.body_id)
    solids=_kept_section_solids(model,anchor,normal,along)
    child=project_drawing_face(cad.Part(list(solids)),parent.body_id,'section',parent.scale,
                               show_hidden=False,custom_frame=(tuple(normal),tuple(along)))
    left,right,bottom,top=view_bounds(child)
    a,b,c,d=view_bounds(parent)
    gap=args['gap']
    offset={'bottom':(0.,c-gap-top),'top':(0.,d+gap-bottom),
            'left':(a-gap-right,0.),'right':(b+gap-left,0.)}[args['placement']]
    offset = _section_offset(parent, child, offset, args)
    hatch=_hatch(solids,child,along,normal.cross(along),anchor,normal)
    return AssociatedSectionView(parent,child,offset,mark,hatch,_direction_arrows(mark,args['side']))



def orthogonal_cut_preview(parent, axis, station):
    lo, hi, low, high = view_bounds(parent)
    if axis == 'horizontal' and low < station < high:
        return (lo - 2., station), (hi + 2., station)
    if axis == 'vertical' and lo < station < hi:
        return (station, low - 2.), (station, high + 2.)
    raise ValueError('The section line must cross the base view interior.')


def rebuild_section_view(parent, source, names, args):
    if isinstance(parent,DrawingBaseView) and isinstance(args,dict) and args.get('axis')=='oblique':
        return _rebuild_oblique(parent,source,names,args)
    if (not isinstance(parent, DrawingBaseView) or not isinstance(args, dict)
            or set(args) - {MANUAL_SECTION_DESTINATION} != {'axis', 'station', 'side'}
            or args['axis'] not in ('horizontal', 'vertical')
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
    mark = orthogonal_cut_preview(parent, args['axis'], station)
    a, b = parent.bounds[2:] if horiz else parent.bounds[:2]
    shift = (a + b) / 2. + station / factor
    axis = y if horiz else x
    normal = axis * args['side']
    along = x if horiz else -z
    anchor = axis * shift
    solids = _kept_section_solids(model, anchor, normal, along)
    child = project_drawing_face(cad.Part(list(solids)), parent.body_id, 'section', parent.scale,
                                 custom_frame=(tuple(normal), tuple(along)))
    left, right, bottom, top = view_bounds(child)
    if horiz:
        offset = (0., low - SECTION_GAP - top)
    else:
        offset = (hi + SECTION_GAP - left, 0.)
    offset = _section_offset(parent, child, offset, args)
    hatch = _hatch(solids, child, along, normal.cross(along), anchor, normal)
    return AssociatedSectionView(parent, child, offset, mark, hatch)
