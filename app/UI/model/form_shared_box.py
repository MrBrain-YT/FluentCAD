"""Globally injective shared three-dimensional cubic Form Box cage.

A tensor cubic volume map takes a regular box to the authored solid. Its
boundary faces are six exact B-spline restrictions of the *same* control
net; moving a shared edge or corner updates every incident face. A uniform
normalized displacement derivative bound proves global injectivity and
positive orientation, not a sampled fold test. The determinant of the
volume Jacobian is integrated exactly on knot cells and independently
checked against the native sewn B-rep volume.
"""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import dataclass
import math
from types import SimpleNamespace

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfReal,TColStd_Array1OfInteger
from numpy.polynomial.legendre import leggauss
from scipy.interpolate import BSpline

from UI.model.curve_spans import make_curve_edge
from UI.model.form_box import (FACE_AXES,FACE_AXIS_SIGNS,FORM_BOX_AXIS_KNOTS,
                               box_patches,sew_native_box_faces)
from UI.model.form_plane import DEGREE,MAX_SPANS,MIN_KNOT_GAP,_greville,_insert_row,_knots,_numbers,cage_selection

from UI.model.form_weighted_metric import propose_cage_metric, validated_cage_metric, weighted_derivative_bounds

SHARED_VOLUME_CAGE='shared_volume_cage'
SHARED_BOX_ARCHIVE=348
SHARED_EXTENDED_CAGE='shared_extended_cage'
SHARED_EXTENDED_ARCHIVE=354
SHARED_CREASE_CAGE='shared_loop_crease'
SHARED_CREASE_ARCHIVE=608
SHARED_PARALLEL_CREASES='shared_parallel_loop_creases'
SHARED_PARALLEL_CREASE_ARCHIVE=795
SHARED_CROSSED_CREASES='shared_crossed_loop_creases'
SHARED_CROSSED_CREASE_ARCHIVE=796
SHARED_LOCAL_CREASE='shared_local_crease'
SHARED_LOCAL_CREASE_ARCHIVE=797
SHARED_PAIRED_LOCAL_CREASES='shared_paired_local_creases'
SHARED_PAIRED_LOCAL_CREASE_ARCHIVE=798
SHARED_CROSSED_LOCAL_CREASES='shared_crossed_local_creases'
SHARED_CROSSED_LOCAL_CREASE_ARCHIVE=799
SHARED_LOCAL_CREASE_KEYS=(SHARED_LOCAL_CREASE,SHARED_PAIRED_LOCAL_CREASES,SHARED_CROSSED_LOCAL_CREASES)
SHARED_WEIGHTED_CAGE='shared_weighted_metric'
SHARED_WEIGHTED_ARCHIVE=749
_MAX_CONTRACTION=.85


@dataclass(frozen=True)
class SharedBoxChart:
    origin: tuple
    size: tuple
    spans: tuple
    knots: tuple
    points: np.ndarray  # z,y,x,xyz; normalized reference coordinates
    offsets: np.ndarray
    contraction: tuple
    metric: tuple | None = None


@dataclass(frozen=True)
class SharedCageEdgeWarning:
    parameter_axis: int
    displacement_axis: int
    bound: float
    first_index: tuple
    second_index: tuple
    first_point: tuple
    second_point: tuple


@dataclass(frozen=True)
class SharedCageReview:
    component_bounds: tuple
    witnesses: tuple
    metric: tuple | None = None

    @property
    def certified(self):
        return all(math.isfinite(b) and b<=_MAX_CONTRACTION for b in self.component_bounds)


class SharedCageFoldError(ValueError):
    def __init__(self,proposal,review):
        super().__init__('The shared 3D cage movement cannot be certified without folds. Reduce the transform.')
        self.proposal=deepcopy(proposal)
        self.review=review


def _validate_shared_crease(record):
    if (not isinstance(record, dict) or set(record) != {'axis','at','strength','original_multiplicity'}
            or type(record['axis']) is not int or not 0 <= record['axis'] < 3
            or type(record['at']) not in (int,float) or not MIN_KNOT_GAP < record['at'] < 1.-MIN_KNOT_GAP
            or type(record['strength']) not in (int,float) or not .001 <= abs(record['strength']) <= .35
            or type(record['original_multiplicity']) is not int or record['original_multiplicity'] not in (0,1)):
        raise ValueError('Invalid shared Form Box crease recipe.')
    return record


def shared_crease_records(args):
    markers = [key for key in (SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, SHARED_CROSSED_CREASES) if key in args]
    if not markers:
        return ()
    if len(markers) != 1 or FORM_BOX_AXIS_KNOTS not in args or SHARED_EXTENDED_CAGE in args:
        raise ValueError('Invalid shared Form Box crease recipe.')
    (marker,) = markers
    if marker == SHARED_CREASE_CAGE:
        return (_validate_shared_crease(args[marker]),)
    raw = args[marker]
    if not isinstance(raw,list) or len(raw) != 2:
        raise ValueError('A paired crease record needs two authored closed loops.')
    first, second = map(_validate_shared_crease, raw)
    if marker == SHARED_PARALLEL_CREASES:
        if first['axis'] != second['axis'] or second['at']-first['at'] <= MIN_KNOT_GAP:
            raise ValueError('The two shared creases must be parallel, separated and ordered.')
    elif first['axis'] >= second['axis']:
        raise ValueError('The two crossed shared creases must be on distinct ordered axes.')
    return first, second


def shared_crease_record(args):
    records = shared_crease_records(args)
    return records[0] if len(records) == 1 else None


def _validate_local_record(raw):
    error='The local shared crease needs one interior cubic basis on a different axis.'
    if not isinstance(raw,dict) or set(raw)!={'hinge','carrier_axis','carrier_knots','basis'}:
        raise ValueError(error)
    hinge=_validate_shared_crease(raw['hinge'])
    axis,knots,index = raw['carrier_axis'],raw['carrier_knots'],raw['basis']
    if (type(axis) is not int or not 0<=axis<3 or axis==hinge['axis']
            or not isinstance(knots,list) or not 8<=len(knots)<=MAX_SPANS+7
            or any(type(value) not in (int,float) or not math.isfinite(value) for value in knots)
            or knots[:4]!=[0.]*4 or knots[-4:]!=[1.]*4
            or any(b-a<MIN_KNOT_GAP for a,b in zip(knots[3:-4],knots[4:-3]))
            or type(index) is not int or not 0<=index<len(knots)-4
            or not 0.<knots[index]<knots[index+4]<1.):
        raise ValueError(error)
    return raw


def shared_local_crease_records(args):
    markers=[key for key in SHARED_LOCAL_CREASE_KEYS if key in args]
    if not markers:
        return ()
    if (len(markers)!=1 or FORM_BOX_AXIS_KNOTS not in args
            or any(key in args for key in (SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, SHARED_CROSSED_CREASES,
                                           SHARED_EXTENDED_CAGE, SHARED_WEIGHTED_CAGE))):
        raise ValueError('A bounded local crease needs its own unextended shared cage.')
    marker,=markers
    if marker==SHARED_LOCAL_CREASE:
        return (_validate_local_record(args[marker]),)
    items=args[marker]
    if not isinstance(items,list) or len(items)!=2:
        raise ValueError('A local crease pair needs two bounded strips.')
    first,second=map(_validate_local_record,items)
    a,b=first['hinge'],second['hinge']
    if marker==SHARED_PAIRED_LOCAL_CREASES:
        if a['axis']!=b['axis'] or b['at']-a['at']<=MIN_KNOT_GAP:
            raise ValueError('Local crease strips must have distinct ordered stations on the same crease axis.')
    elif a['axis']>=b['axis'] or not all(
            local_crease_supports_crossing(record,other['hinge'])
            for record,other in ((first,second),(second,first))):
        raise ValueError('Crossed local creases need independent reciprocal carriers with interior overlap.')
    return first,second


def local_crease_supports_crossing(record,other_hinge):
    axis,station=other_hinge['axis'],other_hinge['at']
    basis,knots=record['basis'],record['carrier_knots']
    return (record['carrier_axis']==axis
            and knots[basis]+MIN_KNOT_GAP<station<knots[basis+4]-MIN_KNOT_GAP
            and knots.count(station)<=other_hinge['original_multiplicity'])


def shared_local_crease_record(args):
    records=shared_local_crease_records(args)
    return records[0] if len(records)==1 else None


def _shared_knots(args,spans):
    creases=shared_crease_records(args)
    locals_=shared_local_crease_records(args)
    if locals_:
        creases=tuple(record['hinge'] for record in locals_)
    if FORM_BOX_AXIS_KNOTS not in args:
        return tuple(_knots(n) for n in spans)
    raw=args[FORM_BOX_AXIS_KNOTS]
    if not isinstance(raw,(list,tuple)) or len(raw)!=3:
        raise ValueError('Enter the three shared Form Box internal knot vectors.')
    result=[]
    extended=args.get(SHARED_EXTENDED_CAGE,False)
    for axis,(n,stations) in enumerate(zip(spans,raw,strict=True)):
        inner=_numbers(stations,n-1,1.,'shared internal knots')
        bounds=(0.,*inner,1.)
        gaps=tuple(b-a for a,b in zip(bounds,bounds[1:]))
        if extended:
            from collections import Counter
            if (inner and (inner[0]<=MIN_KNOT_GAP or inner[-1]>=1.-MIN_KNOT_GAP)
                    or any(gap<0. or 0.<gap<MIN_KNOT_GAP for gap in gaps)
                    or any(count>3 for count in Counter(inner).values())):
                raise ValueError('Shared extension knots must be ordered with multiplicity at most three.')
        elif marked := {record['at'] for record in creases if record['axis']==axis}:
            distinct=tuple(dict.fromkeys(bounds))
            if (any(inner.count(at)!=DEGREE for at in marked)
                    or any(inner.count(value)>1 for value in inner if value not in marked)
                    or any(b-a<MIN_KNOT_GAP for a,b in zip(distinct,distinct[1:]))
                    or any(gap<0. for gap in gaps)):
                raise ValueError('Each shared crease needs an ordered cubic C0 knot.')
        elif any(gap<MIN_KNOT_GAP for gap in gaps):
            raise ValueError('The shared internal knots must be ordered and separated.')
        result.append((0.,)*4+inner+(1.,)*4)
    for local in locals_:
        old=local['carrier_knots']
        current=result[local['carrier_axis']]
        if any(current.count(knot)<old.count(knot) for knot in set(old)):
            raise ValueError('The local crease carrier must preserve its recorded basis knots.')
    return tuple(result)


def _edge_derivatives(offsets,knots,axis):
    # Storage axes z,y,x correspond to native parameter axes x,y,z.
    array_axis=2-axis
    n=offsets.shape[array_axis]
    gaps=np.array([knots[i+DEGREE+1]-knots[i+1] for i in range(n-1)])
    shape=[1,1,1,1];shape[array_axis]=-1
    return np.diff(offsets,axis=array_axis)*DEGREE/gaps.reshape(shape)


def _derivative_bound(offsets,knots,axis):
    return np.max(np.abs(_edge_derivatives(offsets,knots,axis)),axis=(0,1,2))


def _fixed_metric(args):
    if SHARED_WEIGHTED_CAGE not in args:
        return None
    if any(key in args for key in (SHARED_EXTENDED_CAGE, SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, SHARED_CROSSED_CREASES, *SHARED_LOCAL_CREASE_KEYS)):
        raise ValueError('Weighted verification requires a regular shared cage without an extension or crease.')
    return validated_cage_metric(args[SHARED_WEIGHTED_CAGE],3)


def _derivative_envelope(offsets, knots):
    # Rows are displacement components; columns are parameter axes.
    return np.column_stack([_derivative_bound(offsets, vector, axis)
                            for axis, vector in enumerate(knots)])


def verify_weighted_shared_cage(args):
    """Propose and independently verify one fixed metric for this draft."""
    _, _, _, knots, _, offsets = _parse_shared_box(args)
    if any(key in args for key in (SHARED_EXTENDED_CAGE, SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, SHARED_CROSSED_CREASES, *SHARED_LOCAL_CREASE_KEYS)):
        raise ValueError('Weighted verification requires a regular shared cage without an extension or crease.')
    result = deepcopy(args)
    result[SHARED_WEIGHTED_CAGE] = list(propose_cage_metric(_derivative_envelope(offsets,knots)))
    shared_box_chart(result)
    return result


def _review_chart(offsets,knots,points,size,origin,metric=None):
    world=points*np.asarray(size)+np.asarray(origin)
    matrices=[np.abs(_edge_derivatives(offsets,k,axis)) for axis,k in enumerate(knots)]
    maxima=np.array([np.max(values,axis=(0,1,2)) for values in matrices])
    if metric is None:
        bounds=tuple(float(value) for value in maxima.sum(axis=0))
    else:
        bounds=tuple(weighted_derivative_bounds(maxima.T, metric))
        w=np.asarray(metric)
        matrices=[matrix*w[axis]/w for axis,matrix in enumerate(matrices)]
    components=[i for i,b in enumerate(bounds) if b>_MAX_CONTRACTION]
    if not components:
        components=[int(np.argmax(bounds))]
    witnesses=[]
    for component in components:
        for axis,matrix in enumerate(matrices):
            index=tuple(int(i) for i in np.unravel_index(np.argmax(matrix[...,component]),
                                                        matrix.shape[:3]))
            other=list(index);other[2-axis]+=1;other=tuple(other)
            value=float(matrix[index+(component,)])
            if value<=1.e-12:
                continue
            witnesses.append(SharedCageEdgeWarning(axis,component,value,index,other,
                            tuple(world[index]),tuple(world[other])))
    return SharedCageReview(bounds,tuple(witnesses),metric)


def _parse_shared_box(args):
    if (not isinstance(args,dict) or
            not {'origin','size','spans',SHARED_VOLUME_CAGE}<=set(args)<=
                {'origin','size','spans',SHARED_VOLUME_CAGE,FORM_BOX_AXIS_KNOTS,SHARED_EXTENDED_CAGE,SHARED_CREASE_CAGE,SHARED_PARALLEL_CREASES,SHARED_CROSSED_CREASES,*SHARED_LOCAL_CREASE_KEYS,SHARED_WEIGHTED_CAGE}):
        raise ValueError('Enter a shared Form Box origin, size, spans and one 3D offset per control pole.')
    if SHARED_EXTENDED_CAGE in args and (args[SHARED_EXTENDED_CAGE] is not True or FORM_BOX_AXIS_KNOTS not in args):
        raise ValueError('Invalid extended shared cage settings.')
    _fixed_metric(args)
    origin=_numbers(args['origin'],3,100000.,'origin')
    size=_numbers(args['size'],3,10000.,'size')
    if min(size)<.01:
        raise ValueError('All three Form Box sizes must be between 0.01 and 10000 mm.')
    spans=args['spans']
    if (not isinstance(spans,(list,tuple)) or len(spans)!=3
            or any(type(n) is not int or not 1<=n<=MAX_SPANS for n in spans)):
        raise ValueError('Enter 1 to 8 spans in each axis.')
    knots=_shared_knots(args,spans)
    nx,ny,nz=(count+DEGREE for count in spans)
    raw=args[SHARED_VOLUME_CAGE]
    if not isinstance(raw,(list,tuple)) or len(raw)!=nx*ny*nz:
        raise ValueError('Enter one 3D offset per shared volume control pole.')
    offsets=np.asarray([_numbers(pair,3,10000.,'shared cage offset') for pair in raw],dtype=float)
    offsets=offsets.reshape((nz,ny,nx,3))/np.asarray(size)
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    points=np.stack((x,y,z),axis=-1)+offsets
    return tuple(origin),tuple(size),tuple(spans),knots,points,offsets


def shared_box_review(args):
    origin,size,_,knots,points,offsets=_parse_shared_box(args)
    return _review_chart(offsets,knots,points,size,origin,_fixed_metric(args))


def shared_box_chart(args):
    origin,size,spans,knots,points,offsets=_parse_shared_box(args)
    metric = _fixed_metric(args)
    if metric is None:
        bounds=tuple(sum((_derivative_bound(offsets,k,axis) for axis,k in enumerate(knots)),start=np.zeros(3)))
    else:
        # A contraction in the weighted infinity norm rules out two
        # material points coinciding and keeps the homotopy to identity
        # nonsingular, including between spline knot stations.
        bounds = tuple(weighted_derivative_bounds(_derivative_envelope(offsets, knots), metric))
    if not np.all(np.isfinite(bounds)) or np.any(np.asarray(bounds)>_MAX_CONTRACTION):
        raise SharedCageFoldError(args,_review_chart(offsets,knots,points,size,origin,metric))
    world=points*np.asarray(size)+np.asarray(origin)
    if np.max(np.abs(world))>100000.:
        raise ValueError('World control points must lie within ±100000 mm.')
    return SharedBoxChart(origin,size,spans,knots,points,offsets,bounds,metric)


def shared_box_arguments(origin=(0.,0.,0.),size=(30.,25.,20.),spans=(2,2,2)):
    if (not isinstance(spans,(tuple,list)) or len(spans)!=3
            or any(type(n) is not int or not 1<=n<=MAX_SPANS for n in spans)):
        raise ValueError('Enter 1 to 8 spans in each axis.')
    result={'origin':list(origin),'size':list(size),'spans':list(spans),
            SHARED_VOLUME_CAGE:[[0.,0.,0.] for _ in range(math.prod(n+DEGREE for n in spans))]}
    shared_box_chart(result)
    return result


def shared_face_indices(chart,side):
    if type(side) is not int or not 0<=side<6:
        raise ValueError('Choose a shared Form Box face.')
    dims=tuple(n+DEGREE for n in chart.spans)
    fixed=side//2
    u,v=FACE_AXES[side]
    su,sv=FACE_AXIS_SIGNS[side]
    def index(row,col):
        xyz=[0,0,0]
        xyz[fixed]=dims[fixed]-1 if side%2 else 0
        xyz[u]=col if su>0 else dims[u]-1-col
        xyz[v]=row if sv>0 else dims[v]-1-row
        return tuple(xyz[::-1])  # z,y,x
    return tuple(tuple(index(j,i) for i in range(dims[u])) for j in range(dims[v]))


def shared_face_chart(chart,side):
    index=shared_face_indices(chart,side)
    size,origin=np.asarray(chart.size),np.asarray(chart.origin)
    rows=tuple(tuple(tuple(chart.points[key]*size+origin) for key in row) for row in index)
    return SimpleNamespace(control_rows=rows,local_support_v=None,
                           control_u_positions=tuple(_greville(_face_knots(chart,side)[0]) for _ in rows))


def _face_knots(chart,side):
    axes=FACE_AXES[side]
    return tuple(chart.knots[axis] if sign>0 else tuple(1.-t for t in reversed(chart.knots[axis]))
                 for axis,sign in zip(axes,FACE_AXIS_SIGNS[side],strict=True))


def _knot_arrays(knots):
    from itertools import groupby

    unique=tuple((value,sum(1 for _ in group)) for value,group in groupby(knots))
    values=TColStd_Array1OfReal(1,len(unique))
    multiplicities=TColStd_Array1OfInteger(1,len(unique))
    for i,(value,multiplicity) in enumerate(unique,1):
        values.SetValue(i,value)
        multiplicities.SetValue(i,multiplicity)
    return values,multiplicities


def native_shared_box_face(chart,side):
    rows=shared_face_chart(chart,side).control_rows
    ku,kv=_face_knots(chart,side)
    u,um=_knot_arrays(ku)
    v,vm=_knot_arrays(kv)
    poles=TColgp_Array2OfPnt(1,len(rows[0]),1,len(rows))
    for j,row in enumerate(rows,1):
        for i,point in enumerate(row,1):
            poles.SetValue(i,j,cad.Vector(point).to_pnt())
    surface=Geom_BSplineSurface(poles,u,v,um,vm,DEGREE,DEGREE,False,False)
    maker=BRepBuilderAPI_MakeFace(surface,0.,1.,0.,1.,1.e-7)
    if not maker.IsDone():
        raise ValueError('The shared Form Box face could not be constructed.')
    face=cad.Face(maker.Face())
    if not face.is_valid or len(face.edges())!=4:
        raise ValueError('The shared Form Box face could not be constructed.')
    return face


def native_shared_crease_edges(chart, axis, at):
    """Witness a selected shared C0 station on the four incident native faces."""
    if (type(axis) is not int or not 0 <= axis < 3 or type(at) not in (int, float)
            or not MIN_KNOT_GAP < at < 1.-MIN_KNOT_GAP or chart.knots[axis].count(at) != DEGREE):
        raise ValueError('Choose a verified native shared crease station.')
    edges = []
    for side, axes in enumerate(FACE_AXES):
        if axis not in axes:
            continue
        dimension = axes.index(axis)
        signed = at if FACE_AXIS_SIGNS[side][dimension] == 1 else 1.-at
        face = native_shared_box_face(chart, side)
        surface = BRep_Tool.Surface_s(face.wrapped)
        native = surface.UIso(signed) if dimension == 0 else surface.VIso(signed)
        edge = make_curve_edge(native, 0., 1.)
        if not edge.is_valid or edge.is_closed or edge.length <= 1.e-8:
            raise ValueError('Could not verify the four native edges of the selected crease.')
        edges.append(edge)
    endpoints = [(i, edge.position_at(t)) for i, edge in enumerate(edges) for t in (0., 1.)]
    if len(edges) != 4 or any(sum(1 for j, other in endpoints if j != i and (other-point).length <= 1.e-7) != 1
                              for i, point in endpoints):
        raise ValueError('Could not verify the four native edges of the selected crease.')
    return tuple(edges)


def _basis(knots):
    nodes,weights=leggauss(5)
    breaks=np.unique(knots)
    half=np.diff(breaks)/2.
    center=(breaks[:-1]+breaks[1:])/2.
    stations=(center[:,None]+half[:,None]*nodes).ravel()
    quadrature=(half[:,None]*weights).ravel()
    n=len(knots)-DEGREE-1
    spline=BSpline(knots,np.eye(n),DEGREE,extrapolate=False)
    return spline(stations),spline(stations,nu=1),quadrature


def shared_box_volume(chart):
    """Polynomial determinant volume: each variable has degree at most 8."""
    x,y,z=(_basis(k) for k in chart.knots)
    jacobian=[]
    for i in range(3):
        factors=[(axis[1] if j==i else axis[0]) for j,axis in enumerate((x,y,z))]
        # Shape: quadrature points z,y,x, spatial component.
        jacobian.append(np.einsum('ak,bj,ci,kjid->abcd',factors[2],factors[1],factors[0],
                                  chart.points,optimize=True))
    determinant=np.linalg.det(np.stack(jacobian,axis=-1))
    if not np.all(np.isfinite(determinant)) or np.min(determinant)<=0.:
        raise ValueError('The shared Form Box determinant is not positive.')
    value=np.einsum('a,b,c,abc->',z[2],y[2],x[2],determinant,optimize=True)*math.prod(chart.size)
    return float(value)


def build_shared_form_box(args):
    chart=shared_box_chart(args)
    faces=[native_shared_box_face(chart,side) for side in range(6)]
    result=sew_native_box_faces(faces,shared_box_volume(chart))
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in result.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in result.vertices())):
        raise ValueError('A shared Form Box seam exceeds the native geometry tolerance.')
    return result


SHARED_EDGE_LOOP_MODES = {'u_loop': 'u_edge', 'v_loop': 'v_edge'}


def shared_box_edge_loop(chart, side, row, col, mode):
    """Trace one closed boundary loop in lattice coordinates, across seams."""
    edge_mode = SHARED_EDGE_LOOP_MODES.get(mode)
    if edge_mode is None:
        raise ValueError('Choose a U or V control edge for a closed cage loop.')
    face = shared_face_chart(chart, side)
    edge = cage_selection(face, row, col, edge_mode)
    indices = shared_face_indices(chart, side)
    first, second = (indices[j][i] for j, i in edge)
    # Choose the cross-section station from the selected edge's constant
    # in-face coordinate. The stored lattice uses Z, Y, X order.
    along = 2 - FACE_AXES[side][0 if mode == 'u_loop' else 1]
    normal = 2 - side // 2
    station_axis, = set(range(3)) - {along, normal}
    station = first[station_axis]
    dims = chart.points.shape[:3]
    height, width = dims[normal], dims[along]
    perimeter = (
        *((0, x) for x in range(width)),
        *((y, width - 1) for y in range(1, height)),
        *((height - 1, x) for x in range(width - 2, -1, -1)),
        *((y, 0) for y in range(height - 2, 0, -1)),
    )

    def pole(y, x):
        key = [0, 0, 0]
        key[normal], key[along], key[station_axis] = y, x, station
        return tuple(key)

    cycle = tuple(pole(y, x) for y, x in perimeter)
    start = cycle.index(first)
    ordered = cycle[start:] + cycle[:start]
    if ordered[1] == second:
        return ordered
    if ordered[-1] == second:
        return (first, *reversed(ordered[1:]))
    raise ValueError('The selected edge does not belong to one closed cage loop.')


SHARED_FACE_STRIP_MODES = {'faces_u_loop': 'u_loop', 'faces_v_loop': 'v_loop'}


def shared_box_face_strip(chart, side, row, col, mode):
    """Connect homologous boundary rings into one closed row of cage faces."""
    loop_mode = SHARED_FACE_STRIP_MODES.get(mode)
    if loop_mode is None:
        raise ValueError('Choose a U or V strip of shared cage faces.')
    face = shared_face_chart(chart, side)
    cage_selection(face, row, col, 'face')
    next_row, next_col = (row + 1, col) if loop_mode == 'u_loop' else (row, col + 1)
    first = shared_box_edge_loop(chart, side, row, col, loop_mode)
    neighbor = shared_box_edge_loop(chart, side, next_row, next_col, loop_mode)
    paired = tuple(zip(first, neighbor, strict=True))
    delta = tuple(b - a for a, b in zip(*paired[0], strict=True))
    if (sum(map(abs, delta)) != 1
            or any(tuple(b - a for a, b in zip(before, after, strict=True)) != delta
                   for before, after in paired)):
        raise ValueError('The selected cage faces do not form one closed strip.')
    return first, neighbor


def shared_adjacent_face_strip(chart, first, second):
    """Infer the path direction from the two actual cage cells' shared edge."""
    def quad(key):
        if not isinstance(key, (list, tuple)) or len(key) != 3:
            return None
        side, row, col = key
        try:
            face = shared_face_chart(chart, side)
            points = cage_selection(face, row, col, 'face')
            indices = shared_face_indices(chart, side)
        except ValueError:
            return None
        return {indices[j][i] for j, i in points}

    a, b = quad(first), quad(second)
    if a is None or b is None:
        return None
    share = a & b
    if len(share) != 2:
        return None
    one, two = share
    changed = [2-k for k, (p, q) in enumerate(zip(one, two, strict=True)) if p != q]
    if len(changed) != 1 or sum(abs(p-q) for p,q in zip(one,two,strict=True)) != 1:
        return None
    side, row, col = second
    u, v = FACE_AXES[side]
    if changed[0] == u:
        mode = 'faces_v_loop'
    elif changed[0] == v:
        mode = 'faces_u_loop'
    else:
        return None
    first_ring, second_ring = shared_box_face_strip(chart,side,row,col,mode)
    for i, pole in enumerate(first_ring):
        j = (i+1) % len(first_ring)
        if a == {pole,first_ring[j],second_ring[i],second_ring[j]}:
            return mode
    return None


def shared_box_selection(chart, side, row, col, mode):
    if mode in SHARED_EDGE_LOOP_MODES:
        return shared_box_edge_loop(chart, side, row, col, mode)
    if mode in SHARED_FACE_STRIP_MODES:
        first, neighbor = shared_box_face_strip(chart, side, row, col, mode)
        return first + neighbor
    face = shared_face_chart(chart, side)
    selection = cage_selection(face, row, col, mode)
    indices = shared_face_indices(chart, side)
    return tuple(dict.fromkeys(indices[j][i] for j, i in selection))


def transform_shared_box_cage(args,side,row,col,mode,*,translation,rotation_axis,degrees,factor):
    chart=shared_box_chart(args)
    keys=shared_box_selection(chart,side,row,col,mode)
    translations=np.asarray(_numbers(translation,3,100000.,'translation'))
    if (rotation_axis not in ('x','y','z') or type(degrees) not in (int,float) or
            type(factor) not in (int,float) or not -360.<=degrees<=360. or not .1<=factor<=4.):
        raise ValueError('Enter a valid rotation and a scale between 0.1 and 4.')
    if not np.any(translations) and degrees == 0. and factor == 1.:
        return deepcopy(args)
    size=np.asarray(chart.size)
    positions=np.array([chart.points[key]*size for key in keys])
    center=positions.mean(axis=0)
    angle=math.radians(degrees)
    a,b={'x':(1,2),'y':(2,0),'z':(0,1)}[rotation_axis]
    delta=positions-center
    sine,cosine=math.sin(angle),math.cos(angle)
    delta[:,[a,b]]=delta[:,[a,b]]@np.array([[cosine,sine],[-sine,cosine]])
    moved=center+factor*delta+translations
    offsets=np.copy(chart.offsets*size)
    for key,shift in zip(keys,moved-positions,strict=True):
        offsets[key]+=shift
    result=deepcopy(args)
    result[SHARED_VOLUME_CAGE]=offsets.reshape((-1,3)).tolist()
    shared_box_chart(result)
    return result


def convert_box_to_shared(args):
    """Map all legacy face controls onto one exact shared boundary lattice."""
    patches,volume=box_patches(args)
    result=shared_box_arguments(args['origin'],args['size'],args['spans'])
    if FORM_BOX_AXIS_KNOTS in args:
        result[FORM_BOX_AXIS_KNOTS]=deepcopy(args[FORM_BOX_AXIS_KNOTS])
    chart=shared_box_chart(result)
    size,origin=np.asarray(chart.size),np.asarray(chart.origin)
    offsets=np.zeros_like(chart.offsets)
    assigned={}
    from UI.model.form_plane import form_chart

    for side,patch in enumerate(patches):
        face=form_chart(patch.arguments)
        index=shared_face_indices(chart,side)
        for row,keys in zip(face.native_rows,index,strict=True):
            for point,key in zip(row,keys,strict=True):
                world=np.array(tuple(patch.frame.from_local_coords(point)))
                if key in assigned and np.linalg.norm(world-assigned[key])>1.e-7:
                    raise ValueError('The original Form Box does not share corresponding seam controls.')
                assigned[key]=world
                offsets[key]=world-(chart.points[key]*size+origin)
    result[SHARED_VOLUME_CAGE]=offsets.reshape((-1,3)).tolist()
    converted=shared_box_chart(result)
    if not math.isclose(shared_box_volume(converted),volume,rel_tol=1.e-7,abs_tol=1.e-8):
        raise ValueError('Converting to a shared 3D cage changed the original Form Box volume.')
    return result


def insert_shared_volume_knot(args,axis,at):
    chart=shared_box_chart(args)
    if type(axis) is not int or not 0<=axis<3 or type(at) not in (int,float) or not math.isfinite(at):
        raise ValueError('Choose a shared Form Box axis and internal knot.')
    previous=chart.knots[axis]
    if (chart.spans[axis]>=MAX_SPANS or not MIN_KNOT_GAP<at<1.-MIN_KNOT_GAP
            or min(abs(at-value) for value in previous)<=MIN_KNOT_GAP):
        raise ValueError('Choose an internal shared knot apart from all existing stations.')
    position=bisect_right(previous,at)
    knots=list(chart.knots)
    knots[axis]=(*previous[:position],at,*previous[position:])
    spans=list(chart.spans);spans[axis]+=1
    # Move the native parameter axis to the last spatial axis so each
    # other lattice index can be treated as one independent 3D control row.
    rows=np.moveaxis(chart.points,2-axis,2)
    refined=np.empty((*rows.shape[:2],rows.shape[2]+1,3))
    for a in range(rows.shape[0]):
        for b in range(rows.shape[1]):
            refined[a,b]=_insert_row(previous,tuple(map(tuple,rows[a,b])),at)
    points=np.moveaxis(refined,2,2-axis)
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    offsets=(points-np.stack((x,y,z),axis=-1))*np.asarray(chart.size)
    result=deepcopy(args)
    result['spans']=spans
    result[FORM_BOX_AXIS_KNOTS]=[list(k[4:-4]) for k in knots]
    result[SHARED_VOLUME_CAGE]=offsets.reshape((-1,3)).tolist()
    amended=shared_box_chart(result)
    if not math.isclose(shared_box_volume(amended),shared_box_volume(chart),rel_tol=1.e-10,abs_tol=1.e-8):
        raise ValueError('Shared Form Box insertion changed the exact volume.')
    return result
