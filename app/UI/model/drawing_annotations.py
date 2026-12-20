"""Transactional native annotations for a linked A4 drawing sheet."""

from dataclasses import dataclass
import re

from UI.model.drawing_annotation_anchors import (
    drawing_anchors, finite_pair, paper_anchor, resolve_drawing_anchor, validate_annotation_frame, visible_straight_pair,
)
from UI.model.drawing_annotation_geometry import (
    angular_dimension, checked_style, circular_dimension, circular_table, dimension_series, drawing_note, drawing_title_block,
    projected_dimension, scalar,
)
from UI.model.drawing_base_view import DrawingBaseView, PAPER_HEIGHT, PAPER_MARGIN, PAPER_WIDTH, SCALES, view_bounds
from UI.model.drawing_detail_view import DetailDrawingView
from UI.model.drawing_projected_view import DrawingProjectedView
from UI.model.drawing_section_view import AssociatedSectionView

DRAWING_ANNOTATIONS_KIND='drawing_annotations'
CHILD_VIEW_KINDS=('drawing_projected_view','drawing_section_view','drawing_detail_view')
CHILD_TYPES=(DrawingProjectedView,AssociatedSectionView,DetailDrawingView)
LINEAR_MODES=('horizontal','vertical','aligned')
SERIES_MODES=('chain','baseline','ordinate')
CIRCULAR_MODES=('radius','diameter')
ANNOTATION_MODES=(*LINEAR_MODES,*SERIES_MODES,*CIRCULAR_MODES,'angle','table','note','title')
MAX_ANNOTATIONS=20
MAX_TARGETS=16
MIN_OFFSET=4.
MAX_OFFSET=55.
_LABEL_PATTERN=re.compile(r'[A-Za-z0-9_-]{1,24}')
_TABLE_PREFIX=re.compile(r'[A-Za-zА-Яа-яЁё]{1,3}')
_PAPER=(-PAPER_WIDTH*.5+PAPER_MARGIN,PAPER_WIDTH*.5-PAPER_MARGIN,
        -PAPER_HEIGHT*.5+PAPER_MARGIN,PAPER_HEIGHT*.5-PAPER_MARGIN)
_EPS=.001


@dataclass(frozen=True)
class SheetAnnotations:
    parent: DrawingBaseView
    items: tuple
    # Contains actual child geometry identities, independent of Timeline
    # row ordering or the possibly ambiguous human-readable view names.
    dependencies: tuple=()


def annotation_dependencies(args, *, strict=True):
    try:
        if (not isinstance(args,dict) or set(args)!={'annotations'}
                or not isinstance(rows:=args['annotations'],list) or not 1<=len(rows)<=MAX_ANNOTATIONS):
            raise ValueError('Choose between one and twenty complete annotations.')
        result=[]
        for row in rows:
            if not isinstance(row,dict):
                raise ValueError('Invalid drawing annotation record.')
            view=row.get('view_id')
            if view is not None:
                if not isinstance(view,str) or not view or len(view)>160:
                    raise ValueError('Invalid drawing annotation source view.')
                result.append(view)
        return tuple(dict.fromkeys(result))
    except ValueError:
        if strict:
            raise
        return ()


def _translated_box(box,offset):
    return box[0]+offset[0],box[1]+offset[0],box[2]+offset[1],box[3]+offset[1]


def _source(base,reference,children):
    if reference is None:
        return base,(0.,0.)
    match=children.get(reference)
    if not isinstance(match,CHILD_TYPES) or match.parent is not base:
        raise ValueError('Choose an active dependent view of this same drawing sheet.')
    return match.child,finite_pair(match.offset,'drawing view placement',200.)


def _fields(row,base,children,cache):
    identity,mode=row.get('id'),row.get('mode')
    if not isinstance(identity,str) or not _LABEL_PATTERN.fullmatch(identity) or mode not in ANNOTATION_MODES:
        raise ValueError('Invalid drawing annotation identity or type.')
    common={'mode','id'}
    if mode=='note':
        if set(row)!=common|{'caption','paper'}:
            raise ValueError('Invalid drawing note settings.')
        return drawing_note(identity,row['caption'],row['paper'])
    if mode=='title':
        if set(row)!=common|{'fields'}:
            raise ValueError('Invalid drawing title block settings.')
        return drawing_title_block(identity,base,row['fields'])
    common|={'view_id','frame','anchors','style'}
    if mode in LINEAR_MODES:
        specific={'side','offset'}
    elif mode in SERIES_MODES:
        specific={'side','offset','pitch'}
    elif mode in CIRCULAR_MODES:
        specific={'angle','offset'}
    elif mode=='angle':
        specific={'offset','reflex'}
    else:
        specific={'origin','paper','first','prefix'}
    if set(row)!=common|specific or not isinstance(row['anchors'],list):
        raise ValueError('Invalid drawing annotation settings.')
    style=checked_style(row['style'])
    view,placement=_source(base,row['view_id'],children)
    validate_annotation_frame(view,row)
    key=row['view_id']
    if key not in cache:
        cache[key]=drawing_anchors(view)
    known=cache[key]
    wanted=row['anchors']
    expected=2 if mode in LINEAR_MODES else 1 if mode in CIRCULAR_MODES else 3 if mode=='angle' else None
    if ((expected is not None and len(wanted)!=expected)
            or (mode in SERIES_MODES and not 2<=len(wanted)<=MAX_TARGETS)
            or (mode=='table' and not 1<=len(wanted)<=MAX_TARGETS)):
        raise ValueError('Choose the required number of distinct drawing anchors.')
    anchors=tuple(resolve_drawing_anchor(known,ref) for ref in wanted)
    if len(set(anchors))!=len(anchors):
        raise ValueError('A drawing anchor is selected more than once in this annotation.')
    paper=tuple(paper_anchor(view,anchor.xy,placement) for anchor in anchors)
    edges=_translated_box(view_bounds(view),placement)
    if mode in LINEAR_MODES:
        gap=scalar(row['offset'],'paper dimension offset',MIN_OFFSET,MAX_OFFSET)
        return projected_dimension(identity,view,mode,anchors,paper,row['side'],gap,style,edges)
    if mode in SERIES_MODES:
        gap=scalar(row['offset'],'paper dimension offset',MIN_OFFSET,MAX_OFFSET)
        pitch=scalar(row['pitch'],'paper dimension spacing',5.,20.)
        if row['side'] not in ('left','right','bottom','top'):
            raise ValueError('Choose a paper side for the dimension series.')
        return dimension_series(identity,view,mode,anchors,paper,row['side'],gap,pitch,style,edges)
    if mode in CIRCULAR_MODES:
        gap=scalar(row['offset'],'paper leader offset',MIN_OFFSET,MAX_OFFSET)
        angle=scalar(row['angle'],'paper leader angle',-180.,180.)
        return circular_dimension(identity,view,mode,anchors[0],paper[0],angle,gap,style,SCALES[view.scale])
    if mode=='angle':
        gap=scalar(row['offset'],'paper arc radius',MIN_OFFSET,MAX_OFFSET)
        pivot,first,second=anchors
        if not (visible_straight_pair(view,pivot,first) and visible_straight_pair(view,pivot,second)):
            raise ValueError('Choose a common vertex and the other ends of its two visible straight segments.')
        return angular_dimension(identity,view,paper,gap,row['reflex'],style)
    first,prefix=row['first'],row['prefix']
    if type(first) is not int or not 1<=first<=900 or not isinstance(prefix,str) or not _TABLE_PREFIX.fullmatch(prefix):
        raise ValueError('Choose an identifier prefix and a starting number from 1 to 900.')
    origin=resolve_drawing_anchor(known,row['origin'])
    return circular_table(identity,view,anchors,paper,origin,style,row['paper'],first,prefix)


def rebuild_drawing_annotations(base,args,children):
    ids=annotation_dependencies(args)
    if not isinstance(base,DrawingBaseView) or any(identity not in children for identity in ids):
        raise ValueError('The drawing annotation source view is unavailable.')
    seen,items,cache=set(),[],{}
    for row in args['annotations']:
        item=_fields(row,base,children,cache)
        if item.identity in seen:
            raise ValueError('Drawing annotation identifiers must be unique.')
        seen.add(item.identity)
        items.append(item)
    if sum(item.mode=='title' for item in items)>1:
        raise ValueError('Use only one title block on the sheet.')
    return SheetAnnotations(base,tuple(items),tuple(children[key] for key in ids))


def _overlap(first,second,margin=0.):
    return (min(first[1],second[1])+margin-max(first[0],second[0])>_EPS
            and min(first[3],second[3])+margin-max(first[2],second[2])>_EPS)


def _within(rect,limit):
    return all((rect[0]>=limit[0]-_EPS,rect[1]<=limit[1]+_EPS,
                rect[2]>=limit[2]-_EPS,rect[3]<=limit[3]+_EPS))


def _segment_hits(segment, box):
    """Clip the exact paper segment against a bounding box (Liang–Barsky)."""
    (x,y),(u,v)=segment
    q=(u-x,v-y)
    low,high=0.,1.
    for origin,delta,a,b in ((x,q[0],box[0],box[1]),(y,q[1],box[2],box[3])):
        if abs(delta)<_EPS:
            if not a+_EPS<origin<b-_EPS:
                return False
            continue
        t0,t1=sorted(((a+_EPS-origin)/delta,(b-_EPS-origin)/delta))
        low,high=max(low,t0),min(high,t1)
        if high-low<=_EPS:
            return False
    return True


def _check_pack(item,view_boxes,legacy):
    if not _within(item.occupied,_PAPER) or any(not _within(label.bounds,_PAPER) for label in item.ticks):
        raise ValueError('An annotation falls outside the usable A4 paper area.')
    table_like=item.mode in ('table','note','title')
    for view,box in view_boxes:
        if table_like:
            if _overlap(item.occupied,box):
                raise ValueError('Move the annotation table or note outside every drawing view.')
        elif view is not item.view and (
                any(_overlap(text.bounds,box) for text in item.texts)
                or any(_segment_hits(line,box) for line in item.lines)
                or any(_overlap(arc.bounds,box) for arc in item.arcs)):
            raise ValueError('An annotation crosses another drawing view. Choose a different paper side or offset.')
        if view is not item.view and any(_overlap(label.bounds,box) for label in item.ticks):
            raise ValueError('A circular feature identifier overlaps another drawing view.')
    if any(_overlap(item.occupied,rect) and (
            table_like or any(_overlap(text.bounds,rect) for text in item.texts)
            or any(_segment_hits(line,rect) for line in item.lines)
            or any(_overlap(arc.bounds,rect) for arc in item.arcs)) for rect in legacy):
        raise ValueError('An annotation overlaps existing drawing dimensions.')


def _check_pair(first,second):
    boxed={'table','title'}
    if first.mode in boxed or second.mode in boxed:
        for table,other in ((first,second),(second,first)):
            if table.mode in boxed and _overlap(table.occupied,other.occupied) and (
                    other.mode in boxed or any(_overlap(label.bounds,table.occupied) for label in other.texts)
                    or any(_segment_hits(line,table.occupied) for line in other.lines)
                    or any(_overlap(arc.bounds,table.occupied) for arc in other.arcs)):
                raise ValueError('A table or title block overlaps another annotation.')
    for group,other in ((first,second),(second,first)):
        for text in (*group.texts,*group.ticks):
            if any(_overlap(text.bounds, label.bounds) for label in (*other.texts,*other.ticks)):
                raise ValueError('Drawing annotation labels overlap. Increase the spacing or use a different placement.')
            if group.mode not in boxed and (any(_segment_hits(line,text.bounds) for line in other.lines)
                    or any(_overlap(arc.bounds,text.bounds) for arc in other.arcs)):
                raise ValueError('A drawing witness line crosses another annotation label.')


def check_annotations_clearance(sheet,base,children,legacy=None):
    if not isinstance(sheet,SheetAnnotations) or sheet.parent is not base:
        raise ValueError('Choose annotations linked to this current drawing sheet.')
    children=tuple(children)
    if any(not any(required is child for child in children) for required in sheet.dependencies):
        raise ValueError('Include every annotated dependent view in the output.')
    boxes=((base,view_bounds(base)),*((child.child,_translated_box(view_bounds(child.child),child.offset)) for child in children))
    prior=tuple(i.occupied for i in (*legacy.items,*legacy.center_marks)) if legacy is not None else ()
    accepted=[]
    for item in sheet.items:
        _check_pack(item,boxes,prior)
        for i,text in enumerate(item.texts):
            if any(_overlap(text.bounds,other.bounds) for other in item.texts[:i]):
                raise ValueError('A dimension series has overlapping labels. Increase the spacing or drawing scale.')
        if any(_overlap(label.bounds,other.bounds) for i,label in enumerate(item.ticks) for other in item.ticks[:i]):
            raise ValueError('Circle identifiers overlap at this drawing scale.')
        for other in accepted:
            _check_pair(item,other)
        accepted.append(item)


def annotations_at_sheet(graph, base_id):
    steps=[step for step in graph.features
           if step.kind==DRAWING_ANNOTATIONS_KIND and step.input_id==base_id and not step.suppressed]
    if len(steps)>1 or any(step.id not in graph.results for step in steps):
        raise ValueError('Repair the blocked drawing annotations before reviewing or exporting this sheet.')
    if steps:
        return steps[0],graph.results[steps[0].id]
    return None,None
