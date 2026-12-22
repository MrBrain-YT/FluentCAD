"""Exact convex straight-edge offset law for fixed-frame tapered Sweep.

Every side translates parallel to itself by the signed perpendicular
offset. Each corner is the intersection of its two moving support lines,
hence moves affinely in normal height. The profile's complete straight
polygon boundary and its reviewed convex holes remain native straight
segments at every section; no corner rounding or topology inference.
"""
import math

import build123d as cad

from UI.model.polygon_point_loft import certify_polygon_interval

POLYGON_PARALLEL_TAPER = 'exact_parallel_polygon_taper'
POLYGON_PARALLEL_TAPER_ARCHIVE = 343
_TOL = 1.e-7


def _dot(a,b):
    return math.fsum(x*y for x,y in zip(a,b,strict=True))


def _area(points):
    origin=points[0]
    return .5*math.fsum((a[0]-origin[0])*(b[1]-origin[1])-(a[1]-origin[1])*(b[0]-origin[0])
                         for a,b in zip(points,(*points[1:],origin),strict=True))


def _move(points,rates,height):
    return tuple((x+vx*height,y+vy*height) for (x,y),(vx,vy) in zip(points,rates,strict=True))


def _normals(points):
    result=[]
    sense=1. if _area(points)>0. else -1.
    for a,b in zip(points,(*points[1:],points[0]),strict=True):
        dx,dy=b[0]-a[0],b[1]-a[1]
        size=math.hypot(dx,dy)
        if size<=_TOL:
            raise ValueError('The polygon taper has a collapsed edge.')
        result.append((-sense*dy/size,sense*dx/size))
    return tuple(result)


def _offset_rates(normals,rate):
    velocities=[]
    for a,b in zip((*normals[-1:],*normals[:-1]),normals,strict=True):
        det=a[0]*b[1]-a[1]*b[0]
        if abs(det)<=1.e-8:
            raise ValueError('Polygon taper requires distinct, noncollinear adjacent sides.')
        velocity=(rate*(b[1]-a[1])/det,rate*(a[0]-b[0])/det)
        if max(map(abs,velocity))>1.e6:
            raise ValueError('Polygon taper corner displacement is numerically unresolved.')
        velocities.append(velocity)
    return tuple(velocities)


def _separated(first,last,axis,side):
    p,q=first
    p2,q2=last
    def gap(a,b):
        return min(_dot(axis,x) for x in b)-max(_dot(axis,x) for x in a)
    return min(gap(p,q),gap(p2,q2))>_TOL if side else min(gap(q,p),gap(q2,p2))>_TOL


def certify_nested_polygons(wires):
    """Certify fixed moving support planes at both endpoints.

    Every corner and every polygon-edge support station is affine in height;
    checking both endpoints proves containment everywhere. For two holes,
    require one fixed separating direction and sense at both endpoints.
    This conservative restriction rejects unproved moving separating axes.
    """
    outer_start,outer_end,outer_normals=wires[0]
    for i,(start,end,normals) in enumerate(wires[1:],1):
        for outer,inner in ((outer_start,start),(outer_end,end)):
            for point,axis in zip(outer,outer_normals,strict=True):
                if min(_dot(axis,(v[0]-point[0],v[1]-point[1])) for v in inner)<=_TOL:
                    raise ValueError('Polygon taper would make a hole touch or cross the outer wall.')
        for other_start,other_end,other_normals in wires[1:i]:
            if not any(_separated((start,other_start),(end,other_end),axis,side)
                       for axis in (*normals,*other_normals) for side in (False,True)):
                raise ValueError('Could not certify separation of polygon Sweep holes throughout the taper.')


def polygon_parallel_taper_laws(boundaries, normal, height, angle):
    """Return exact per-pole transverse velocities, cap wires, and volume."""
    if not math.isfinite(angle) or not -89.<angle<89.:
        raise ValueError('Sweep taper must be between −89° and 89°.')
    if len(boundaries)>5:
        raise ValueError('Exact Polygon Taper supports up to four convex polygon holes.')
    if any(not 3<=len(wire)<=32 or any(len(span.poles)!=2 for span in wire) for wire in boundaries):
        raise ValueError('Exact Polygon Taper needs three to 32 straight sides per closed polygon.')
    direction=(boundaries[0][0].poles[1]-boundaries[0][0].poles[0]).normalized()
    frame=cad.Plane(origin=(0.,0.,0.),x_dir=direction,z_dir=normal)
    rate=math.tan(math.radians(angle))
    reviewed,all_rates,final_wires,areas=[],[],[],[]
    for index,wire in enumerate(boundaries):
        local=[frame.to_local_coords(span.poles[0]) for span in wire]
        points=tuple((p.X,p.Y) for p in local)
        normals=_normals(points)
        velocities=_offset_rates(normals,rate if index==0 else -rate)
        final=_move(points,velocities,height)
        # Exact half-plane certificate over the interpolation interval.
        if _area(points)>0.:
            certify_polygon_interval(points,final,_TOL)
        else:
            certify_polygon_interval(points[::-1],final[::-1],_TOL)
        # Explicitly verify each moved side is parallel to its source and
        # both terminal corners satisfy its expected offset support.
        target=rate*height if index==0 else -rate*height
        for i,(point,normal2) in enumerate(zip(points,normals,strict=True)):
            j=(i+1)%len(points)
            for vertex in (final[i],final[j]):
                if abs(_dot(normal2,(vertex[0]-point[0],vertex[1]-point[1]))-target)>_TOL:
                    raise ValueError('Polygon taper did not retain the exact side offset.')
        reviewed.append((points,final,normals))
        vectors=tuple(frame.x_dir*x+frame.y_dir*y for x,y in velocities)
        row=[]
        finish=[]
        for i,span in enumerate(wire):
            j=(i+1)%len(wire)
            laws=(vectors[i],vectors[j])
            row.append(laws)
            from UI.model.parallel_sweep_native import BezierSpan
            finish.append(BezierSpan(tuple(p+v*height for p,v in zip(span.poles,laws,strict=True)),span.weights))
        all_rates.append(tuple(row))
        final_wires.append(tuple(finish))
        mid=_move(points,velocities,height*.5)
        areas.append(tuple(abs(_area(row)) for row in (points,mid,final)))
    certify_nested_polygons(reviewed)
    area_start,area_mid,area_end=(areas[0][i]-math.fsum(row[i] for row in areas[1:]) for i in range(3))
    if min(area_start,area_mid,area_end)<=1.e-9:
        raise ValueError('The polygon taper collapses the sheet section.')
    # The shoelace area is quadratic in physical height. Simpson's exact
    # polynomial integral is independent of the rational native skin.
    volume=height*(area_start+4*area_mid+area_end)/6.
    return all_rates,final_wires,area_start,area_end,volume
