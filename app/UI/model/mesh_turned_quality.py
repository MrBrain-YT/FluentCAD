"""Conforming quality recovery on certified turned native solids.

A reviewed meridian defines cylindrical/conical walls and coaxial planar
annular shoulders or full disk caps. Each panel is exactly the chordal
approximation to one rotational support: the maximum sagitta is bounded
over its complete radial interval and the native surface is unchanged.
Shared angular indices and ring stations produce a closed oriented mesh.
"""
from math import asin,ceil,floor,isfinite,pi,sin,sqrt,tau

import numpy as np

from UI.model.mesh_rectangular_quality import UnsupportedRectangularMesh
from UI.model.mesh_export_quality import _encode_points,_measure


def _review_meridian(solid):
    from UI.model.stepped_round_offsets import _proved_meridian

    try:
        meridian=_proved_meridian(solid)
    except (ValueError,RuntimeError) as exc:
        raise UnsupportedRectangularMesh('Choose a certified coaxial turned solid.') from exc
    for segment in meridian.segments:
        first,last=segment.first[0],segment.last[0]
        if min(first,last)>1.e-6:
            continue
        if segment.face is None and max(first,last)<=1.e-6:
            continue  # artificial axis closure in a filled meridian
        if (min(first,last)<=1.e-6 and max(first,last)>1.e-6
                and abs(segment.first[1]-segment.last[1])<=1.e-7
                and abs(segment.outward[0])<=1.e-9):
            continue  # a complete disk, not a singular conical apex
        raise UnsupportedRectangularMesh('Turned quality recovery cannot certify a singular axis wall.')
    return meridian


def _min_sectors(radius,deviation,angle,max_edge):
    # Sagitta of the maximum radius circle, using sin² instead of 1-cos
    # to retain precision for a very small deviation.
    half=2.*asin(min(1.,sqrt(.8*deviation/(2.*radius))))
    if half<=1.e-12:
        raise UnsupportedRectangularMesh('The turned mesh angular budget is too small to represent.')
    count=max(8,ceil(pi/half),ceil(tau/angle))
    if max_edge is not None:
        fraction=min(1.,.75*max_edge/(2.*radius))
        if fraction<=1.e-12:
            raise UnsupportedRectangularMesh('The turned mesh edge-length budget is too small.')
        count=max(count,ceil(pi/asin(fraction)))
    return count


def _panel_test(segment,sectors,subdivisions):
    # Test the first, central and final panels of an integral candidate.
    # This is only a sizing heuristic; every encoded triangle is reviewed
    # after choosing the grid, before writing or displaying the mesh.
    first,last=segment.first,segment.last
    stations=np.asarray(sorted({0,subdivisions//2,subdivisions-1}),dtype=float)/subdivisions
    a=first[None,:]+stations[:,None]*(last-first)[None,:]
    b=a+(last-first)[None,:]/subdivisions
    theta=tau/sectors
    radial=np.array((np.cos(theta),np.sin(theta)))
    panels=[]
    for q,r in zip(a,b,strict=True):
        corners=((q[0],0.,q[1]),(radial[0]*q[0],radial[1]*q[0],q[1]),
                 (radial[0]*r[0],radial[1]*r[0],r[1]),(r[0],0.,r[1]))
        panels.extend((corners[0],corners[1],corners[2],corners[0],corners[2],corners[3]))
    points=np.asarray(panels)
    facets=np.arange(len(points)).reshape(-1,3)
    lengths,aspects=_measure(points,facets)
    return float(lengths.max()),float(aspects.max())


def _axis_closure(segment):
    return segment.face is None


def _disk(segment):
    return min(segment.first[0],segment.last[0])<=1.e-6 and not _axis_closure(segment)


def _disk_template(sectors,radius,max_edge,max_aspect,budget):
    """Quality triangulate the flat inscribed disk with its fixed hull.

    Every interior seed lies strictly inside the regular outer polygon.
    Delaunay is used only in this certified planar convex region; its
    quality, complete hull edge set and manifold winding are independently
    checked. Outer vertices are never moved or duplicated.
    """
    from scipy.spatial import Delaunay,QhullError

    angle=np.arange(sectors,dtype=float)*tau/sectors
    boundary=np.column_stack((np.cos(angle),np.sin(angle)))
    preferred=max(2,round(sectors/tau))
    # Even our coarsest ring pattern needs O(N²) cap faces. Refuse
    # excessive cap budgets before allocating candidate point arrays.
    if sectors*max(1,preferred-4)>2*budget:
        raise UnsupportedRectangularMesh('The planar disk cap exceeds the export triangle budget.')
    best=None
    for levels in range(max(2,preferred-3),preferred+5):
        for phase in (0.,.25,.5):
            interior=1+sum(max(6,round(sectors*j/levels)) for j in range(1,levels))
            expected=sectors+2*interior-2
            if expected>budget or best is not None and expected>=best[0]:
                continue
            rings=[boundary]
            for j in range(1,levels):
                r=j/levels
                if r>=np.cos(pi/sectors)-1.e-9:
                    break
                m=max(6,round(sectors*r))
                t=(np.arange(m)+phase*(j%2))*tau/m
                rings.append(r*np.column_stack((np.cos(t),np.sin(t))))
            else:
                rings.append(np.zeros((1,2)))
                points=np.vstack(rings)
                try:
                    facets=Delaunay(points).simplices
                except QhullError:
                    continue
                if len(facets)!=expected or len(np.unique(facets))!=len(points):
                    continue
                lengths,aspects=_measure(np.column_stack((points*radius,np.zeros(len(points)))),facets)
                if aspects.max()>max_aspect or max_edge is not None and lengths.max()>max_edge:
                    continue
                pairs=np.sort(facets[:,(0,1,1,2,2,0)].reshape(-1,2),axis=1)
                unique,counts=np.unique(pairs,axis=0,return_counts=True)
                outer={tuple(row) for row in unique[counts==1]}
                required={(i,i+1) for i in range(sectors-1)}|{(0,sectors-1)}
                if outer!=required or np.any(counts>2):
                    continue
                best=expected,points,facets
    if best is None:
        raise UnsupportedRectangularMesh('No conforming planar disk cap meets the requested quality.')
    return best[1:]


def _meridian_counts(meridian,sectors,max_edge,max_aspect,budget):
    counts=[]
    remaining=budget//(2*sectors)
    for segment in meridian.segments:
        if _axis_closure(segment):
            counts.append(0)
            continue
        if _disk(segment):
            counts.append(0)
            continue
        length=float(np.linalg.norm(segment.last-segment.first))
        radius=sqrt(float(segment.first[0]*segment.last[0]))
        spacing=2.*radius*sin(pi/sectors)
        ideal=length/spacing
        minimum=max(1,ceil(length/(.7*max_edge))) if max_edge is not None else 1
        if minimum>remaining:
            return None
        candidates={minimum}
        for seed in (floor(ideal),ceil(ideal),minimum):
            candidates.update(i for i in range(max(minimum,seed-10),seed+11) if i<=remaining)
        chosen=None
        for n in sorted(candidates):
            edge,aspect=_panel_test(segment,sectors,n)
            if aspect<=max_aspect and (max_edge is None or edge<=max_edge):
                chosen=n
                break
        if chosen is None:
            return None
        counts.append(chosen)
        remaining-=chosen
        if remaining<0:
            return None
    cap_budget=budget-2*sectors*sum(counts)
    try:
        for segment in meridian.segments:
            if _disk(segment):
                _,facets=_disk_template(sectors,max(segment.first[0],segment.last[0]),max_edge,max_aspect,cap_budget)
                cap_budget-=len(facets)
    except UnsupportedRectangularMesh:
        return None
    return tuple(counts)


def _grid_counts(meridian,deviation,angle,max_edge,max_aspect,budget):
    if (max_aspect<2. or not isfinite(deviation) or deviation<=0. or not isfinite(angle)
            or not 0.<angle<pi):
        raise UnsupportedRectangularMesh('This turned ring grid needs aspect at least two and positive tolerances.')
    radius=max(float(segment.first[0]) for segment in meridian.segments)
    lower=_min_sectors(radius,deviation,angle,max_edge)
    upper=min(lower+128,budget//(2*len(meridian.segments)))
    for sectors in range(lower,upper+1):
        counts=_meridian_counts(meridian,sectors,max_edge,max_aspect,budget)
        if counts is not None:
            return sectors,counts
    raise UnsupportedRectangularMesh('No conforming turned grid fits the requested quality and export budget.')


def _grid(meridian,sectors,counts,*,max_edge=None,max_aspect=3.,budget=1000000):
    if any(n==0 for n in counts):
        return _grid_with_disks(meridian,sectors,counts,max_edge,max_aspect,budget)
    theta=np.arange(sectors,dtype=float)*tau/sectors
    x_axis=np.asarray(tuple(meridian.support.x_axis))
    axis=np.asarray(tuple(meridian.support.axis))
    y_axis=np.cross(axis,x_axis)
    origin=np.asarray(tuple(meridian.support.center))
    radial=np.cos(theta)[:,None]*x_axis+np.sin(theta)[:,None]*y_axis
    mid=np.cos(theta+pi/sectors)[:,None]*x_axis+np.sin(theta+pi/sectors)[:,None]*y_axis
    rings=[]
    for segment,n in zip(meridian.segments,counts,strict=True):
        for k in range(n):
            radius,station=segment.first+(segment.last-segment.first)*(k/n)
            rings.append(origin+axis*station+radial*radius)
    points=np.concatenate(rings,axis=0)
    total=2*sectors*sum(counts)
    facets=np.empty((total,3),dtype=np.int64)
    normals=np.empty((total,3),dtype=float)
    sector=np.arange(sectors,dtype=np.int64)
    following=(sector+1)%sectors
    ring=0
    for segment,n in zip(meridian.segments,counts,strict=True):
        radial_normal,axial_normal=segment.outward
        wanted=mid*radial_normal+axis*axial_normal
        for _ in range(n):
            a=ring*sectors
            b=((ring+1)%len(rings))*sectors
            left,right,far,near=a+sector,a+following,b+following,b+sector
            cross=np.cross(points[right]-points[left],points[far]-points[left])
            backwards=np.einsum('ij,ij->i',cross,wanted)<0.
            first=np.column_stack((left,np.where(backwards,far,right),np.where(backwards,right,far)))
            second=np.column_stack((left,np.where(backwards,near,far),np.where(backwards,far,near)))
            offset=2*sectors*ring
            facets[offset:offset+2*sectors:2]=first
            facets[offset+1:offset+2*sectors:2]=second
            normals[offset:offset+2*sectors:2]=wanted
            normals[offset+1:offset+2*sectors:2]=wanted
            ring+=1
    return points,facets,normals


def _grid_with_disks(meridian,sectors,counts,max_edge,max_aspect,budget):
    theta=np.arange(sectors,dtype=float)*tau/sectors
    origin=np.asarray(tuple(meridian.support.center))
    x_axis=np.asarray(tuple(meridian.support.x_axis))
    axis=np.asarray(tuple(meridian.support.axis))
    y_axis=np.cross(axis,x_axis)
    radial=np.cos(theta)[:,None]*x_axis+np.sin(theta)[:,None]*y_axis
    mid=np.cos(theta+pi/sectors)[:,None]*x_axis+np.sin(theta+pi/sectors)[:,None]*y_axis
    blocks=[];facets=[];normals=[]
    point_count=0;triangle_count=0
    def add_points(points):
        nonlocal point_count
        indices=np.arange(point_count,point_count+len(points),dtype=np.int64)
        point_count+=len(points)
        blocks.append(points)
        return indices
    def ring(r,z):
        points=origin+axis*z+radial*r
        return add_points(points),points
    # Positive-radius meridian vertices get one shared boundary ring.
    endpoints=[]
    for segment in meridian.segments:
        r,z=segment.first
        endpoints.append(ring(r,z) if r>1.e-6 else None)
    for i,(segment,n) in enumerate(zip(meridian.segments,counts,strict=True)):
        if _axis_closure(segment):
            continue
        start,end=endpoints[i],endpoints[(i+1)%len(endpoints)]
        if _disk(segment):
            outer=start if start is not None else end
            if outer is None:
                raise UnsupportedRectangularMesh('The planar disk cap has no native boundary ring.')
            radius=max(segment.first[0],segment.last[0])
            z=segment.first[1]
            local,tri=_disk_template(sectors,radius,max_edge,max_aspect,budget-triangle_count)
            interior=origin+axis*z+radius*(local[sectors:,0,None]*x_axis+local[sectors:,1,None]*y_axis)
            ids=np.r_[outer[0],add_points(interior)]
            xy=local[tri]
            cross=(xy[:,1,0]-xy[:,0,0])*(xy[:,2,1]-xy[:,0,1])-(xy[:,1,1]-xy[:,0,1])*(xy[:,2,0]-xy[:,0,0])
            flip=cross*segment.outward[1]<0.
            tri=tri.copy()
            tri[flip]=tri[flip][:,::-1]
            facets.append(ids[tri])
            normals.append(np.tile(axis*segment.outward[1],(len(tri),1)))
            triangle_count+=len(tri)
            continue
        if start is None or end is None or n<=0:
            raise UnsupportedRectangularMesh('The turned wall has no certified endpoint ring.')
        current_ids,current=start
        wanted=mid*segment.outward[0]+axis*segment.outward[1]
        following=np.roll(np.arange(sectors),-1)
        for k in range(1,n+1):
            if k==n:
                next_ids,next_points=end
            else:
                radius,z=segment.first+(segment.last-segment.first)*(k/n)
                next_ids,next_points=ring(radius,z)
            left,right,far,near=current_ids,current_ids[following],next_ids[following],next_ids
            cross=np.cross(current[following]-current,next_points[following]-current)
            flip=np.einsum('ij,ij->i',cross,wanted)<0.
            first=np.column_stack((left,np.where(flip,far,right),np.where(flip,right,far)))
            second=np.column_stack((left,np.where(flip,near,far),np.where(flip,far,near)))
            facets.extend((first,second))
            normals.extend((wanted,wanted))
            triangle_count+=2*sectors
            current_ids,current=next_ids,next_points
    if not facets or triangle_count>budget:
        raise UnsupportedRectangularMesh('The turned disk and wall grid exceeds the export budget.')
    return np.vstack(blocks),np.vstack(facets),np.vstack(normals)


def _review_output(solid,meridian,sectors,points,facets,expected_normals,format_name,deviation,angle,max_edge,max_aspect,budget):
    if len(facets)>budget:
        raise UnsupportedRectangularMesh('The turned grid exceeds the export triangle budget.')
    encoded=_encode_points(points,format_name)
    if len(np.unique(encoded,axis=0))!=len(points):
        raise UnsupportedRectangularMesh('The turned grid collapses at output precision.')
    try:
        lengths,aspects=_measure(encoded,facets)
    except ValueError as exc:
        raise UnsupportedRectangularMesh('The encoded turned grid contains degenerate facets.') from exc
    if aspects.max()>max_aspect or max_edge is not None and lengths.max()>max_edge:
        raise UnsupportedRectangularMesh('The encoded turned grid exceeds the requested mesh aspect or edge bound.')
    radius=max(float(segment.first[0]) for segment in meridian.segments)
    sagitta=2.*radius*sin(pi/(2.*sectors))**2
    rounding=float(np.linalg.norm(encoded.astype(np.float64)-points,axis=1).max())
    if sagitta+rounding>deviation:
        raise UnsupportedRectangularMesh('The turned grid exceeds the requested native surface deviation.')
    # Every directed edge has exactly one reverse incident edge.
    pairs=facets[:,(0,1,1,2,2,0)].reshape(-1,2)
    order=np.lexsort((pairs[:,1],pairs[:,0]))
    reverse=pairs[:,::-1]
    rev_order=np.lexsort((reverse[:,1],reverse[:,0]))
    if (not np.array_equal(pairs[order],reverse[rev_order])
            or np.any(np.all(pairs[order][1:]==pairs[order][:-1],axis=1))):
        raise UnsupportedRectangularMesh('The turned mesh is not a closed oriented manifold.')
    local=encoded.astype(np.float64)-np.asarray(tuple(meridian.support.center))
    a,b,c=local[facets].transpose(1,0,2)
    normal=np.cross(b-a,c-a)
    normal/=np.linalg.norm(normal,axis=1)[:,None]
    error=np.arccos(np.clip(np.einsum('ij,ij->i',normal,expected_normals),-1.,1.))
    # The normal field of a planar meridian segment rotates over at most
    # half the panel angle away from its midpoint normal.
    if float(error.max())+pi/sectors>angle+1.e-9:
        raise UnsupportedRectangularMesh('The encoded turned grid exceeds the requested native normal deviation.')
    actual=float(np.einsum('ij,ij->i',a,np.cross(b,c)).sum()/6.)
    # Each ring is the same inscribed regular polygon. Its cross-sectional
    # area is N sin(2pi/N)/(2pi) times the exact circular area, and linear
    # meridians integrate that ratio exactly over height.
    expected=solid.volume*sectors*sin(tau/sectors)/tau
    if actual<=0. or not np.isclose(actual,expected,rtol=2.e-5,atol=1.e-7):
        raise UnsupportedRectangularMesh('The encoded turned grid changed the signed chordal volume.')
    return encoded,facets


def turned_quality_grid(solid,format_name,max_edge,max_aspect,budget,deviation,normal_angle):
    meridian=_review_meridian(solid)
    sectors,counts=_grid_counts(meridian,deviation,normal_angle,max_edge,max_aspect,budget)
    points,facets,normals=_grid(meridian,sectors,counts,max_edge=max_edge,max_aspect=max_aspect,budget=budget)
    return _review_output(solid,meridian,sectors,points,facets,normals,format_name,deviation,
                          normal_angle,max_edge,max_aspect,budget)
