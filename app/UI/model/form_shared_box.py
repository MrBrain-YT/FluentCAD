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

from UI.model.form_box import (FACE_AXES,FACE_AXIS_SIGNS,FORM_BOX_AXIS_KNOTS,
                               box_patches,sew_native_box_faces)
from UI.model.form_plane import DEGREE,MAX_SPANS,MIN_KNOT_GAP,_greville,_insert_row,_knots,_numbers,cage_selection

SHARED_VOLUME_CAGE='shared_volume_cage'
SHARED_BOX_ARCHIVE=348
SHARED_EXTENDED_CAGE='shared_extended_cage'
SHARED_EXTENDED_ARCHIVE=354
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

    @property
    def certified(self):
        return all(math.isfinite(b) and b<=_MAX_CONTRACTION for b in self.component_bounds)


class SharedCageFoldError(ValueError):
    def __init__(self,proposal,review):
        super().__init__('The shared 3D cage movement cannot be certified without folds. Reduce the transform.')
        self.proposal=deepcopy(proposal)
        self.review=review


def _shared_knots(args,spans):
    if FORM_BOX_AXIS_KNOTS not in args:
        return tuple(_knots(n) for n in spans)
    raw=args[FORM_BOX_AXIS_KNOTS]
    if not isinstance(raw,(list,tuple)) or len(raw)!=3:
        raise ValueError('Enter the three shared Form Box internal knot vectors.')
    result=[]
    extended=args.get(SHARED_EXTENDED_CAGE,False)
    for n,stations in zip(spans,raw,strict=True):
        inner=_numbers(stations,n-1,1.,'shared internal knots')
        bounds=(0.,*inner,1.)
        gaps=tuple(b-a for a,b in zip(bounds,bounds[1:]))
        if extended:
            from collections import Counter
            if (inner and (inner[0]<=MIN_KNOT_GAP or inner[-1]>=1.-MIN_KNOT_GAP)
                    or any(gap<0. or 0.<gap<MIN_KNOT_GAP for gap in gaps)
                    or any(count>3 for count in Counter(inner).values())):
                raise ValueError('Shared extension knots must be ordered with multiplicity at most three.')
        elif any(gap<MIN_KNOT_GAP for gap in gaps):
            raise ValueError('The shared internal knots must be ordered and separated.')
        result.append((0.,)*4+inner+(1.,)*4)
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


def _review_chart(offsets,knots,points,size,origin):
    world=points*np.asarray(size)+np.asarray(origin)
    matrices=[np.abs(_edge_derivatives(offsets,k,axis)) for axis,k in enumerate(knots)]
    maxima=np.array([np.max(values,axis=(0,1,2)) for values in matrices])
    bounds=tuple(float(value) for value in maxima.sum(axis=0))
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
    return SharedCageReview(bounds,tuple(witnesses))


def _parse_shared_box(args):
    if (not isinstance(args,dict) or
            not {'origin','size','spans',SHARED_VOLUME_CAGE}<=set(args)<=
                {'origin','size','spans',SHARED_VOLUME_CAGE,FORM_BOX_AXIS_KNOTS,SHARED_EXTENDED_CAGE}):
        raise ValueError('Enter a shared Form Box origin, size, spans and one 3D offset per control pole.')
    if SHARED_EXTENDED_CAGE in args and (args[SHARED_EXTENDED_CAGE] is not True or FORM_BOX_AXIS_KNOTS not in args):
        raise ValueError('Invalid extended shared cage settings.')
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
    return _review_chart(offsets,knots,points,size,origin)


def shared_box_chart(args):
    origin,size,spans,knots,points,offsets=_parse_shared_box(args)
    bounds=tuple(sum((_derivative_bound(offsets,k,axis) for axis,k in enumerate(knots)),start=np.zeros(3)))
    if not np.all(np.isfinite(bounds)) or np.any(np.asarray(bounds)>_MAX_CONTRACTION):
        raise SharedCageFoldError(args,_review_chart(offsets,knots,points,size,origin))
    world=points*np.asarray(size)+np.asarray(origin)
    if np.max(np.abs(world))>100000.:
        raise ValueError('World control points must lie within ±100000 mm.')
    return SharedBoxChart(origin,size,spans,knots,points,offsets,bounds)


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


def transform_shared_box_cage(args,side,row,col,mode,*,translation,rotation_axis,degrees,factor):
    chart=shared_box_chart(args)
    face=shared_face_chart(chart,side)
    selection=cage_selection(face,row,col,mode)
    indices=shared_face_indices(chart,side)
    keys=tuple(dict.fromkeys(indices[j][i] for j,i in selection))
    translations=np.asarray(_numbers(translation,3,100000.,'translation'))
    if (rotation_axis not in ('x','y','z') or type(degrees) not in (int,float) or
            type(factor) not in (int,float) or not -360.<=degrees<=360. or not .1<=factor<=4.):
        raise ValueError('Enter a valid rotation and a scale between 0.1 and 4.')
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
