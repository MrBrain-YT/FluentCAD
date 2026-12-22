"""Editable tensor-topology operations on a certified shared-volume Form Box."""
from copy import deepcopy
from bisect import bisect_right
import math

import numpy as np
from scipy.interpolate import BSpline

from UI.model.form_box import FORM_BOX_AXIS_KNOTS,FACE_AXES,FACE_AXIS_SIGNS
from UI.model.form_plane import DEGREE,MAX_SPANS,MIN_KNOT_GAP,_greville
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,SHARED_EXTENDED_CAGE,shared_box_chart,shared_box_volume,insert_shared_volume_knot,_face_knots,
)


def _with_net(args,knots,points):
    result=deepcopy(args)
    result['spans']=[len(k)-2*DEGREE-1 for k in knots]
    result[FORM_BOX_AXIS_KNOTS]=[list(k[4:-4]) for k in knots]
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    result[SHARED_VOLUME_CAGE]=((points-np.stack((x,y,z),axis=-1))*
                                np.asarray(result['size'])).reshape(-1,3).tolist()
    shared_box_chart(result)
    return result


def simple_shared_station(args,axis,at):
    """Refine the cage by inserting an averaged editable offset row.

    This deliberately is not an exact Boehm insertion: the shape can
    change while the global injectivity and shared-face certificate remain.
    A straight unedited reference box is reproduced exactly.
    """
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(at) not in (int,float)
            or not math.isfinite(at)):
        raise ValueError('Choose a shared Form Box axis and internal knot.')
    previous=chart.knots[axis]
    if (chart.spans[axis]>=MAX_SPANS or not MIN_KNOT_GAP<at<1.-MIN_KNOT_GAP
            or min(abs(at-value) for value in previous)<=MIN_KNOT_GAP):
        raise ValueError('Choose an internal shared knot apart from all existing stations.')
    indices=bisect_right(previous,at)
    knots=list(chart.knots)
    knots[axis]=(*previous[:indices],at,*previous[indices:])
    # Simple insertion retains authored offset values instead of applying
    # Boehm weights to all affected controls. Insert the average of two
    # adjacent offsets and attach the resulting offset sequence to the
    # new Greville reference net. The unedited reference remains affine.
    rows=np.moveaxis(chart.offsets,2-axis,2)
    index=max(1,min(rows.shape[2]-1,indices-DEGREE))
    new_offset=(rows[:,:,index-1]+rows[:,:,index])*.5
    refined=np.concatenate((rows[:,:,:index],new_offset[:,:,None,:],rows[:,:,index:]),axis=2)
    z,y,x=np.meshgrid(*(_greville(k) for k in knots[::-1]),indexing='ij')
    points=np.stack((x,y,z),axis=-1)+np.moveaxis(refined,2,2-axis)
    return _with_net(args,knots,points)


def remove_shared_station_exact(args,axis,at):
    """Inverse of exact cubic knot insertion, only when all poles agree."""
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(at) not in (int,float)
            or not math.isfinite(at)):
        raise ValueError('Choose a shared Form Box axis and internal knot.')
    old=chart.knots[axis]
    matches=[i for i in range(4,len(old)-4) if abs(old[i]-at)<1.e-7]
    if len(matches)!=1:
        raise ValueError('Choose one existing interior shared cage station.')
    index=matches[0]
    value=old[index]
    reduced=(*old[:index],*old[index+1:])
    n=len(reduced)-4
    # Insertion of unit basis coefficients constructs the exact linear
    # map from coarse poles to refined poles. Solve over every lattice
    # row and all coordinates, verify the reinserted physical coefficients.
    matrix=BSpline(reduced,np.eye(n),3,extrapolate=False).insert_knot(value).c
    if np.linalg.cond(matrix)>1.e5:
        raise ValueError('The selected shared station cannot be removed stably.')
    rows=np.moveaxis(chart.points,2-axis,0)
    target=rows.reshape(rows.shape[0],-1)
    restored=np.linalg.lstsq(matrix,target,rcond=1.e-12)[0]
    error=(matrix@restored-target).reshape(rows.shape)*np.asarray(chart.size)
    if np.max(np.abs(error))>1.e-8:
        raise ValueError('Removing this shared station would change the solid.')
    points=np.moveaxis(restored.reshape((n,*rows.shape[1:])),0,2-axis)
    knots=list(chart.knots);knots[axis]=reduced
    result=_with_net(args,knots,points)
    amended=shared_box_chart(result)
    if not math.isclose(shared_box_volume(amended),shared_box_volume(chart),rel_tol=1.e-10,abs_tol=1.e-8):
        raise ValueError('Removing this shared station would change the solid.')
    return result


def slide_shared_volume_slice(args,axis,index,fraction):
    """Slide one internal control section toward its neighboring section."""
    chart=shared_box_chart(args)
    if (type(axis) is not int or not 0<=axis<3 or type(index) is not int
            or not 0<index<chart.spans[axis]+DEGREE-1):
        raise ValueError('Choose an internal shared control section, not a boundary.')
    if type(fraction) not in (int,float) or not -.45<=fraction<=.45:
        raise ValueError('Slide Edge needs a relative distance between −45% and 45%.')
    points=chart.points.copy()
    rows=np.moveaxis(points,2-axis,0)
    reference=index+(1 if fraction>=0. else -1)
    rows[index]=(1.-abs(fraction))*rows[index]+abs(fraction)*rows[reference]
    return _with_net(args,chart.knots,points)


def refine_shared_face_cell(args,side,row,col,at_u=None,at_v=None):
    """Refine both directions through one selected face control cell."""
    chart=shared_box_chart(args)
    if type(side) is not int or not 0<=side<6:
        raise ValueError('Choose a shared Form Box face.')
    face_knots=_face_knots(chart,side)
    parameters=[]
    for chosen,index,knots,axis,sign in zip((at_u,at_v),(col,row),face_knots,
                                            FACE_AXES[side],FACE_AXIS_SIGNS[side],strict=True):
        stations=_greville(knots)
        if type(index) is not int or not 0<=index<len(stations)-1:
            raise ValueError('Choose a shared cage control cell.')
        if chart.spans[axis]>=MAX_SPANS:
            raise ValueError('Cell refinement needs space for another span in both directions.')
        low,high=stations[index:index+2]
        def available(value):
            return (type(value) in (float,int) and math.isfinite(value) and
                    low+MIN_KNOT_GAP<value<high-MIN_KNOT_GAP and
                    min(abs(value-knot) for knot in knots)>MIN_KNOT_GAP)
        if chosen is None:
            chosen=next((low+(high-low)*f for f in (.5,.47,.53,.37,.63,.24,.76)
                         if available(low+(high-low)*f)),None)
        if not available(chosen):
            raise ValueError('Choose new shared knots inside the selected cell and away from existing knots.')
        parameters.append((float(chosen),low,high,axis,sign))
    result=args
    for value,_,_,axis,sign in parameters:
        result=insert_shared_volume_knot(result,axis,value if sign>0 else 1.-value)
    refined=shared_box_chart(result)
    anchors=[]
    for knots,(chosen,low,high,_,_) in zip(_face_knots(refined,side),parameters,strict=True):
        stations=_greville(knots)
        candidates=[i for i,value in enumerate(stations) if low<value<high]
        if not candidates:
            raise ValueError('No new shared pole fits inside the selected cell.')
        anchors.append(min(candidates,key=lambda i:(abs(stations[i]-chosen),i)))
    return result,(anchors[1],anchors[0])


def extend_shared_box_face(args,side,distance):
    """Continue the whole selected boundary with a tangent tensor slab.

    The previous volume map is unchanged on its old parameter subdomain.
    At the selected end, append one linear cubic continuation of each
    boundary control-row derivative. The explicit multiplicity-three join
    permits exact concatenation; the physical first derivatives match.
    """
    chart=shared_box_chart(args)
    if type(side) is not int or not 0<=side<6:
        raise ValueError('Choose a shared Form Box face.')
    axis=side//2
    if (type(distance) not in (int,float) or not math.isfinite(distance)
            or not .01<=distance<=10000.-chart.size[axis]
            or chart.spans[axis]+3>MAX_SPANS):
        raise ValueError('Choose a positive extension within the shared cage span and size limits.')
    origin=np.asarray(chart.origin)
    size=np.asarray(chart.size)
    world=chart.points*size+origin
    rows=np.moveaxis(world,2-axis,0)
    old=chart.knots[axis]
    negative=side%2==0
    if negative:
        rows=rows[::-1]
        old=tuple(1.-t for t in reversed(old))
    ratio=float(distance/size[axis])
    denominator=old[-1]-old[-5]
    tangent=DEGREE*(rows[-1]-rows[-2])/denominator
    addition=np.stack([rows[-1]+tangent*(ratio*i/3.) for i in (1,2,3)])
    length=1.+ratio
    join=1./length
    knots=tuple(t/length for t in old[:-4])+(join,)*3+(1.,)*4
    rows=np.concatenate((rows,addition),axis=0)
    new_origin=origin.copy()
    new_size=size.copy()
    new_size[axis]+=distance
    if negative:
        new_origin[axis]-=distance
        knots=tuple(1.-t for t in reversed(knots))
        rows=rows[::-1]
    points=(np.moveaxis(rows,0,2-axis)-new_origin)/new_size
    all_knots=list(chart.knots)
    all_knots[axis]=knots
    result=deepcopy(args)
    result['origin']=new_origin.tolist()
    result['size']=new_size.tolist()
    result[SHARED_EXTENDED_CAGE]=True
    result=_with_net(result,all_knots,points)
    amended=shared_box_chart(result)
    if shared_box_volume(amended)<=shared_box_volume(chart):
        raise ValueError('The shared face continuation did not add positive volume.')
    return result
