"""Certified multiple disjoint interior sections of original polynomial charts.

A finite partition of the original affine chart covers the entire domain.
Each leaf proves either strictly positive height everywhere, or exactly one
strictly convex negative sublevel set with a positive boundary. Thus no
unreviewed zero component can hide between the native returned curves. The
stored chart partition, not a world bounding-box sort or an OCC seam, names
the independent reference branches on every rebuild.
"""
import math

import build123d as cad
import numpy as np
from OCP.Standard import Standard_Failure

from UI.model.tracked_convex_interior_section import (
    TRACKED_PARTITIONED_INTERIOR_SECTION, _full_polynomial_chart, _aligned_graphs,
    _positive_boundary_bound, _unique_closed_native, _validate_pinned_refs, _WITNESS, _GAP,
)

PARTITIONED_INTERIOR_ARCHIVE=907
PARTITIONED_CHART='partitioned_intersection_chart'
PARTITIONED_INTERIOR_LOST='Restore the original independently bounded closed interior intersection branches.'
_GRID=32
_MAX_DEPTH=8
_MAX_LOOPS=8
_MAX_LEAVES=24
_MAX_SEARCH=256
_ROOT=(0,_GRID,0,_GRID)
_KINDS=(cad.GeomType.BEZIER,cad.GeomType.BSPLINE)


def _topology(n):
    return [{'closed':True,'types':['BSPLINE']} for _ in range(n)]


def partitioned_scope(first,second,pieces):
    return (2<=len(pieces)<=_MAX_LOOPS and all(
        edge.geom_type==cad.GeomType.BSPLINE and edge.is_closed for edge in pieces)
        and all(face.geom_type in (*_KINDS,cad.GeomType.PLANE) for face in (first,second))
        and any(face.geom_type in _KINDS for face in (first,second)))


def _split_box(box,axis,cut):
    lo,hi=box[2*axis:2*axis+2]
    if type(cut) is not int or not lo<cut<hi:
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    left,right=list(box),list(box)
    left[2*axis+1]=cut;right[2*axis]=cut
    return tuple(left),tuple(right),(cut-lo)/(hi-lo)


def _tree_regions(tree,box=_ROOT,depth=0):
    if depth>_MAX_DEPTH or not isinstance(tree,list) or not tree:
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    if tree in (['positive'],['loop']):
        return [(tree[0],box)]
    if (len(tree)!=5 or tree[0]!='split' or type(tree[1]) is not int or tree[1] not in (0,1)):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    left,right,_=_split_box(box,tree[1],tree[2])
    regions=(*_tree_regions(tree[3],left,depth+1),*_tree_regions(tree[4],right,depth+1))
    if len(regions)>_MAX_LEAVES:raise ValueError(PARTITIONED_INTERIOR_LOST)
    return list(regions)


def validate_partitioned_link(link):
    record=link.get(PARTITIONED_CHART)
    if (not isinstance(record,dict) or set(record)!={'operand','alignment','sign','tree'}
            or type(record['operand']) is not int or record['operand'] not in (0,1)
            or type(record['sign']) is not int or record['sign'] not in (-1,1)):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    alignment=record['alignment']
    if alignment is not None and (record['operand']!=0 or not isinstance(alignment,list)
            or len(alignment)!=3 or any(type(bit) is not int or bit not in (0,1) for bit in alignment)):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    loops=[box for kind,box in _tree_regions(record['tree']) if kind=='loop']
    if not 2<=len(loops)<=_MAX_LOOPS or link.get('section_topology')!=_topology(len(loops)):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    try:_validate_pinned_refs(link)
    except ValueError as exc:raise ValueError(PARTITIONED_INTERIOR_LOST) from exc


def _split(net,axis,t):
    n=np.moveaxis(net,axis,0)
    left,right=[n[0]],[n[-1]]
    while len(n)>1:
        n=(1.-t)*n[:-1]+t*n[1:]
        left.append(n[0]);right.append(n[-1])
    return np.moveaxis(np.asarray(left),0,axis),np.moveaxis(np.asarray(right[::-1]),0,axis)


def _at(net,u,v):
    p,q=net.shape[0]-1,net.shape[1]-1
    a=np.asarray([math.comb(p,i)*u**i*(1.-u)**(p-i) for i in range(p+1)])
    b=np.asarray([math.comb(q,j)*v**j*(1.-v)**(q-j) for j in range(q+1)])
    return float(a@net@b)


def _positive_box(net,depth=0):
    if float(net.min())>_WITNESS:return True
    if (depth>=8 or float(net.max())<=_WITNESS or _at(net,.5,.5)<=_WITNESS
            or min(net[0,0],net[-1,0],net[0,-1],net[-1,-1])<=_WITNESS):
        return False
    # Subdivide where the Bernstein coefficient variation is largest.
    variations=[float(np.ptp(net,axis=axis).max()) for axis in (0,1)]
    a,b=_split(net,int(variations[1]>variations[0]),.5)
    return _positive_box(a,depth+1) and _positive_box(b,depth+1)


def _positive_boundary(net):
    margins=[_positive_boundary_bound(side) for side in (net[0,:],net[-1,:],net[:,0],net[:,-1])]
    return all(value is not None for value in margins)


def _hessian(net):
    p,q=net.shape[0]-1,net.shape[1]-1
    uu=p*(p-1)*np.diff(net,n=2,axis=0)
    vv=q*(q-1)*np.diff(net,n=2,axis=1)
    uv=p*q*np.diff(np.diff(net,axis=0),axis=1)
    return float(uu.min()),float(vv.min()),float(np.abs(uv).max())


def _one_loop(net):
    a,b,c=_hessian(net)
    if (not all(map(math.isfinite,(a,b,c))) or min(a,b)<=_WITNESS or a*b-c*c<=_WITNESS**2):
        return False
    # A negative interior witness and positive boundary plus strictly
    # positive Hessian imply precisely one smooth compact zero loop.
    if min(_at(net,u,v) for u in (.25,.5,.75) for v in (.25,.5,.75))>=-_WITNESS:
        return False
    return _positive_boundary(net)


def _bounds_in_chart(edge,frame,chart):
    local=frame.to_local_coords(edge).bounding_box(optimal=True)
    lo,hi=tuple(local.min),tuple(local.max)
    result=[]
    for axis in (0,1):
        a,b=float(chart[0,0,axis]),float(chart[-1,-1,axis])
        # Each coordinate is exactly affine in one of the source axes.
        if abs(b-a)<=_GAP:raise ValueError(PARTITIONED_INTERIOR_LOST)
        actual=sorted(((lo[axis]-a)/(b-a)*_GRID,(hi[axis]-a)/(b-a)*_GRID))
        result.append(tuple(actual))
    # If the chart is transposed, body-local X is V and Y is U.
    if abs(chart[-1,0,0]-chart[0,0,0])<=_GAP:result.reverse()
    if any(not math.isfinite(value) for pair in result for value in pair):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    return tuple(result)


def _inside(interval,box):
    # A tolerance-sized touch of a stored separator is not identity.
    return all(box[2*axis]+1.e-5<interval[axis][0]<=interval[axis][1]<box[2*axis+1]-1.e-5
               for axis in (0,1))


def _discover(net,intervals):
    attempts=0
    failed=set()
    def solve(h,box,entries,depth):
        nonlocal attempts
        key=(box,depth)
        if key in failed:return None
        attempts+=1
        if attempts>_MAX_SEARCH or depth>_MAX_DEPTH:return None
        if not entries:
            return ['positive'] if _positive_box(h) else None
        if len(entries)==1 and _one_loop(h):return ['loop']
        if depth==_MAX_DEPTH:return None
        options=[]
        curvature=_hessian(h)
        for axis in (0,1):
            lo,hi=box[2*axis:2*axis+2]
            for cut in range(lo+1,hi):
                lb,rb,t=_split_box(box,axis,cut)
                left=tuple(item for item in entries if _inside(item,lb))
                right=tuple(item for item in entries if _inside(item,rb))
                if len(left)+len(right)!=len(entries):continue
                gap=min(min(abs(cut-x) for x in item[axis]) for item in entries)
                # First separate independent components with the broadest
                # certified gap. For a single well shrink the region along
                # its weaker curvature axis, keeping a moderate margin.
                score=(not (left and right),abs(len(left)-len(right)),
                       0 if curvature[axis]<=_WITNESS else 1,
                       -gap if left and right else abs(gap-2.0),axis,cut)
                options.append((score,axis,cut,lb,rb,t,left,right))
        for _,axis,cut,lb,rb,t,left,right in sorted(options,key=lambda item:item[0]):
            a,b=_split(h,axis,t)
            separator=a[-1,:] if axis==0 else a[:,-1]
            if _positive_boundary_bound(separator) is None:continue
            # Prove a blank strip before spending search on the next well.
            if not left:
                one=solve(a,lb,left,depth+1)
                if one is None:continue
                two=solve(b,rb,right,depth+1)
            else:
                two=solve(b,rb,right,depth+1)
                if two is None:continue
                one=solve(a,lb,left,depth+1)
            if one is not None and two is not None:
                return ['split',axis,cut,one,two]
        failed.add(key)
        return None
    if any(not _inside(item,_ROOT) for item in intervals):
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    tree=solve(net,_ROOT,tuple(intervals),0)
    if tree is None:raise ValueError(PARTITIONED_INTERIOR_LOST)
    return tree


def _prove_tree(net,tree,box=_ROOT):
    if tree==['positive']:
        if not _positive_box(net):raise ValueError(PARTITIONED_INTERIOR_LOST)
        return ()
    if tree==['loop']:
        if not _one_loop(net):raise ValueError(PARTITIONED_INTERIOR_LOST)
        return (box,)
    axis,cut=tree[1:3]
    left,right,t=_split_box(box,axis,cut)
    a,b=_split(net,axis,t)
    if _positive_boundary_bound(a[-1,:] if axis==0 else a[:,-1]) is None:
        raise ValueError(PARTITIONED_INTERIOR_LOST)
    return (*_prove_tree(a,tree[3],left),*_prove_tree(b,tree[4],right))


def _chart_data(faces,bodies):
    planar=sum(face.geom_type==cad.GeomType.PLANE for face in faces)==1
    operand=0 if not planar or faces[1].geom_type==cad.GeomType.PLANE else 1
    frame=cad.Plane(bodies[operand].location)
    _,points,_=_full_polynomial_chart(faces[operand],frame)
    chart=np.asarray([[tuple(frame.to_local_coords(tuple(p))) for p in row] for row in points])
    if planar:
        plane=faces[1-operand]
        normal=np.asarray(tuple(plane.normal_at()))
        origin=np.asarray(tuple(plane.center()))
        height=(points-origin)@normal
        alignment=None
    else:
        alignment,height=_aligned_graphs(*faces,frame)
        alignment=list(alignment)
    if not np.isfinite(height).all():raise ValueError(PARTITIONED_INTERIOR_LOST)
    return operand,alignment,frame,chart,height,planar


def partitioned_geometry(link,pieces,faces,bodies,*,creating):
    from UI.model.sketch_links import LinkedSketchGeometry
    try:
        if not partitioned_scope(*faces,pieces):raise ValueError(PARTITIONED_INTERIOR_LOST)
        operand,alignment,frame,chart,height,planar=_chart_data(faces,bodies)
        intervals=[_bounds_in_chart(edge,frame,chart) for edge in pieces]
        signs=[sign for sign in (-1,1) if _positive_boundary(sign*height)]
        if len(signs)!=1:raise ValueError(PARTITIONED_INTERIOR_LOST)
        sign=signs[0]
        if creating:
            tree=_discover(sign*height,intervals)
            record={'operand':operand,'alignment':alignment,'sign':sign,'tree':tree}
            recipe={**link,PARTITIONED_CHART:record,'section_topology':_topology(len(pieces))}
            validate_partitioned_link(recipe)
        else:
            validate_partitioned_link(link)
            record=link[PARTITIONED_CHART]
            if (record['operand'],record['alignment'],record['sign'])!=(operand,alignment,sign):
                raise ValueError(PARTITIONED_INTERIOR_LOST)
            tree=record['tree']
        regions=_prove_tree(sign*height,tree)
        if len(regions)!=len(pieces):raise ValueError(PARTITIONED_INTERIOR_LOST)
        ordered=[]
        for box in regions:
            hits=[edge for edge,interval in zip(pieces,intervals,strict=True) if _inside(interval,box)]
            if len(hits)!=1 or any(hits[0].is_same(old) for old in ordered):
                raise ValueError(PARTITIONED_INTERIOR_LOST)
            edge=hits[0]
            _unique_closed_native(edge,faces,planar=planar)
            if any(not math.isfinite(distance:=edge.distance_to(old)) or distance<=_GAP for old in ordered):
                raise ValueError(PARTITIONED_INTERIOR_LOST)
            ordered.append(edge)
        if creating:
            link.update(direction_mode=TRACKED_PARTITIONED_INTERIOR_SECTION,
                        section_topology=_topology(len(pieces)),**{PARTITIONED_CHART:record})
        return LinkedSketchGeometry(tuple((f"{link['id']}:section:{i}:1",edge)
                                          for i,edge in enumerate(ordered,1)),(),spatial=True,
                                    interior_reference_section=True)
    except (ValueError,RuntimeError,Standard_Failure) as exc:
        raise ValueError(PARTITIONED_INTERIOR_LOST) from exc
