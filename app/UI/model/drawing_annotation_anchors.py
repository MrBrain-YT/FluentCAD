"""Stable exact witnesses for visible drawing vertices and circular features."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.drawing_base_view import DrawingBaseView, SCALES
from UI.model.drawing_polynomial_edges import POLYNOMIAL_KINDS, straight_polynomial_ends

ANCHOR_EPS = 1.e-6
MAX_ANCHORS = 512
MODEL_LIMIT = 1.e9


@dataclass(frozen=True)
class DrawingAnchor:
    kind: str
    xy: tuple[float, float]
    witness: tuple
    radius: float | None = None

    @property
    def key(self):
        return self.kind,self.xy

    @property
    def reference(self):
        return {'kind': self.kind, 'xy': list(self.xy), 'incident': list(self.witness)}


def finite_pair(value, label, limit=MODEL_LIMIT):
    if (not isinstance(value,(list,tuple)) or len(value)!=2
            or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>limit for v in value)):
        raise ValueError(f'Invalid {label}.')
    return tuple(map(float,value))


def projection_frame(view):
    if not isinstance(view,DrawingBaseView) or len(view.frame)!=2:
        raise ValueError('Choose a valid orthographic drawing view.')
    return [list(axis) for axis in view.frame]


def paper_anchor(view, xy, offset=(0.,0.)):
    a,b,c,d=view.bounds
    scale=SCALES[view.scale]
    return (offset[0]+(xy[0]-(a+b)*.5)*scale,offset[1]+(xy[1]-(c+d)*.5)*scale)


def _point(position):
    if abs(position.Z)>ANCHOR_EPS:
        raise ValueError('A reviewed drawing point does not lie in the projection plane.')
    x,y=float(position.X),float(position.Y)
    return finite_pair((x,y),'drawing vertex')


class _AnchorGrid:
    """Bounded spatial buckets prevent order-based binding and quadratic scans."""
    def __init__(self):
        self.by_cell={}
        self.groups=[]

    @staticmethod
    def _cell(xy):
        return tuple(math.floor(v/ANCHOR_EPS) for v in xy)

    def near(self,xy):
        a,b=self._cell(xy)
        return [i for x in range(a-1,a+2) for y in range(b-1,b+2)
                for i in self.by_cell.get((x,y),())
                if math.dist(xy,self.groups[i][0])<=ANCHOR_EPS]

    def add(self,xy,value):
        near=self.near(xy)
        if len(near)>1:
            # Tolerance-neighbour chains are not a physical vertex. Leave
            # every affected group ambiguous rather than merging by order.
            for index in near:
                self.groups[index][1].append(None)
            return
        if near:
            self.groups[near[0]][1].append(value)
            return
        if len(self.groups)>=MAX_ANCHORS:
            raise ValueError('The selected drawing view has too many annotation anchors.')
        self.by_cell.setdefault(self._cell(xy),[]).append(len(self.groups))
        self.groups.append((xy,[value]))


def drawing_anchors(view):
    """Report only exact visible witnesses. Hidden-line and mesh picks do not count."""
    projection_frame(view)
    terminals, circles = _AnchorGrid(),_AnchorGrid()
    for edge in view.visible:
        kind = edge.geom_type
        if kind in POLYNOMIAL_KINDS:
            endpoints=straight_polynomial_ends(edge)
            if endpoints is not None:
                for x,y,_ in endpoints:
                    terminals.add(finite_pair((x,y),'drawing vertex'),'line')
            continue
        if kind not in (cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE):
            continue
        if kind==cad.GeomType.CIRCLE and edge.is_closed:
            exact=BRepAdaptor_Curve(edge.wrapped).Circle()
            x,y,z=exact.Location().Coord()
            radius=exact.Radius()
            if abs(z)<=ANCHOR_EPS and math.isfinite(radius) and ANCHOR_EPS<radius<=MODEL_LIMIT:
                circles.add(finite_pair((x,y),'circle centre'),float(radius))
            continue
        if edge.is_closed:
            continue
        ends = tuple(_point(edge.position_at(t)) for t in (0.,1.))
        if math.dist(*ends)<=ANCHOR_EPS:
            continue
        # Incident projected support types form a conservative logical
        # witness. This is deliberately not a kernel enumeration index.
        for point in ends:
            terminals.add(point,kind.name.lower())
    vertices = [DrawingAnchor('vertex',xy,tuple(sorted(set(kinds)))) for xy,kinds in terminals.groups if None not in kinds]
    centres = []
    for xy,radii in circles.groups:
        if None not in radii and max(radii)-min(radii)<=ANCHOR_EPS:
            centres.append(DrawingAnchor('circle',xy,('circle',),min(radii)))
    return tuple(sorted((*vertices,*centres),key=lambda anchor:anchor.key))


def visible_straight_pair(view,first,second):
    if first.kind!='vertex' or second.kind!='vertex':
        return False
    for edge in view.visible:
        if edge.geom_type==cad.GeomType.LINE:
            endpoints=tuple(_point(edge.position_at(t)) for t in (0.,1.))
        elif edge.geom_type in POLYNOMIAL_KINDS:
            exact=straight_polynomial_ends(edge)
            if exact is None:
                continue
            endpoints=tuple(pos[:2] for pos in exact)
        else:
            continue
        if any(math.dist(a,first.xy)<=ANCHOR_EPS and math.dist(b,second.xy)<=ANCHOR_EPS
               for a,b in (endpoints,tuple(reversed(endpoints)))):
            return True
    return False


def resolve_drawing_anchor(anchors,reference):
    if (not isinstance(reference,dict) or set(reference)!={'kind','xy','incident'}
            or reference.get('kind') not in ('vertex','circle')):
        raise ValueError('Choose a projected vertex or visible full circle.')
    xy=finite_pair(reference['xy'],'annotation anchor')
    witness=reference['incident']
    if (not isinstance(witness,list) or not 1<=len(witness)<=3
            or any(kind not in ('line','circle','ellipse') for kind in witness)):
        raise ValueError('The annotation does not have a valid visible witness.')
    nearby=[a for a in anchors if a.kind==reference['kind'] and math.dist(a.xy,xy)<=ANCHOR_EPS]
    if len(nearby)!=1 or nearby[0].witness!=tuple(witness):
        raise ValueError('A drawing anchor moved, disappeared, or became ambiguous. Select it again.')
    return nearby[0]


def validate_annotation_frame(view,record):
    frame=record.get('frame')
    expected=projection_frame(view)
    if (not isinstance(frame,list) or len(frame)!=2
            or any(not isinstance(axis,list) or len(axis)!=3
                   or any(type(item) not in (int,float) or not math.isfinite(item)
                          or abs(item)>1.00001 for item in axis) for axis in frame)
            or any(math.dist(a,b)>1.e-9 for a,b in zip(frame,expected,strict=True))):
        raise ValueError('The source view direction changed. Reselect the drawing anchors.')
