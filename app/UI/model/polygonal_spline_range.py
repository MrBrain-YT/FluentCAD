"""Move one finite polygonal spline trim side without refitting its support."""

from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepTools import BRepTools
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import build_polynomial_polygon, validated_convex_polygon
from UI.model.restore_polygonal_spline_domain import native_trim_polygon
from UI.model.split_face_review import native_face_area

_MOVE_TOL = 1.e-8
_KEY_TOL = 1.e-7


@dataclass(frozen=True)
class PolygonSplineSide:
    starts: tuple
    ends: tuple
    midpoint: tuple
    outward_mm: float
    inward_mm: float
    required_mm: float = 0.

    def reference(self):
        return {'start':list(self.starts),'end':list(self.ends)}


def merge_native_straight_spans(polygon):
    values = [np.asarray(point) for point in polygon]
    while len(values)>3:
        cancelled=False
        for i,point in enumerate(values):
            before = point-values[i-1]
            after = values[(i+1)%len(values)]-point
            if abs(_determinant(before,after))<=_MOVE_TOL*np.linalg.norm(before)*np.linalg.norm(after) and before@after>0.:
                values.pop(i)
                cancelled=True
                break
        if not cancelled:
            break
    return tuple(tuple(point) for point in values)


def _remove_collinear_edges(polygon):
    return validated_convex_polygon(merge_native_straight_spans(polygon))


def _determinant(a,b):
    return float(a[0]*b[1]-a[1]*b[0])


def _line(a,b):
    delta=np.asarray(b)-a
    left=np.array((-delta[1],delta[0]))/np.linalg.norm(delta)
    return left,float(left@a)


def _cross(first,second,offsets):
    if abs(_determinant(first,second))<=1.e-6:
        raise ValueError('The selected spline trim side has nearly parallel neighbouring sides.')
    return np.linalg.solve(np.vstack((first,second)),offsets)


def _native_polygonal_range(surface, *, preserve_holes=False):
    from UI.model.surface_body import SurfaceBody
    if not isinstance(surface,SurfaceBody):
        raise ValueError('Choose one convex polygonal spline face.')
    if preserve_holes:
        from UI.model.restore_spline_domain import native_spline_outer

        outer=native_spline_outer(surface).face
    elif surface.face.inner_wires():
        raise ValueError('Choose one convex polygonal spline face without holes.')
    else:
        outer=surface.face
    chart=finite_polynomial_chart(outer)
    raw=native_trim_polygon(outer,chart,allow_full=True)
    holes=[]
    for hole in surface.face.inner_wires():
        u0,u1,v0,v1=BRepTools.UVBounds_s(surface.face.wrapped,hole.wrapped)
        minimum=chart.normalise(u0,v0)
        maximum=chart.normalise(u1,v1)
        if not hole.is_closed or not all(math.isfinite(q) and _MOVE_TOL<q<1.-_MOVE_TOL for q in (*minimum,*maximum)):
            raise ValueError('Every original spline hole must remain strictly inside the finite domain.')
        holes.extend((u,v) for u in (minimum[0],maximum[0]) for v in (minimum[1],maximum[1]))
    return chart,_remove_collinear_edges(raw),tuple(np.asarray(value) for value in holes)


def _bound_motion(point,velocity):
    bounds=[]
    for a,b in zip(point,velocity,strict=True):
        if b>_MOVE_TOL:
            bounds.append((1.-a)/b)
        elif b<-_MOVE_TOL:
            bounds.append(-a/b)
    return max(0.,min(bounds,default=0.))


def _side_motion(polygon,i,chart):
    lines=tuple(_line(a,b) for a,b in zip(polygon,polygon[1:]+polygon[:1],strict=True))
    active,offset=lines[i]
    prior,past=lines[i-1]
    next_normal,next_offset=lines[(i+1)%len(lines)]
    metric=np.linalg.norm(np.linalg.pinv(chart.frame).T@active)
    before=_cross(prior,active,(past,offset))
    after=_cross(active,next_normal,(offset,next_offset))
    delta_a=-_cross(prior,active,(0.,metric))
    delta_b=-_cross(active,next_normal,(metric,0.))
    return before,after,delta_a,delta_b,lines


def _inward_limit(before,after,da,db,lines,index):
    candidates=[]
    for point,velocity in ((before,-da),(after,-db)):
        for j,(normal,offset) in enumerate(lines):
            if j==index:
                continue
            clearance=float(normal@point-offset)
            closing=float(normal@velocity)
            if closing<-_MOVE_TOL and clearance>_MOVE_TOL:
                candidates.append(clearance/-closing)
    extent=min(candidates,default=0.)
    return max(0.,min(extent,_bound_motion(before,-da),_bound_motion(after,-db)))


def _hole_inward_limit(lines,index,chart,holes):
    if not holes:
        return math.inf
    active,offset=lines[index]
    metric=np.linalg.norm(np.linalg.pinv(chart.frame).T@active)
    return max(0.,min(float(active@point-offset)-4.*_MOVE_TOL for point in holes)/metric)


def polygonal_spline_sides(surface, *, preserve_holes=False):
    chart,polygon,holes=_native_polygonal_range(surface,preserve_holes=preserve_holes)
    options=[]
    for i,(a,b) in enumerate(zip(polygon,polygon[1:]+polygon[:1],strict=True)):
        before,after,da,db,lines=_side_motion(polygon,i,chart)
        outward=min(_bound_motion(before,da),_bound_motion(after,db))
        inward=min(_inward_limit(before,after,da,db,lines,i),_hole_inward_limit(lines,i,chart,holes))
        uv=chart.native_uv(*(.5*(np.asarray(a)+b)))
        midpoint=chart.support.Value(*uv).Coord()
        options.append(PolygonSplineSide(tuple(a),tuple(b),tuple(midpoint),float(outward),float(inward)))
    return tuple(options)


def _resolve_side(reference,polygon):
    if not isinstance(reference,dict) or set(reference)!={'start','end'}:
        raise ValueError('Choose one persistent native polygonal trim side.')
    vertices=[]
    for key in ('start','end'):
        point=reference[key]
        if (not isinstance(point,(list,tuple)) or len(point)!=2
                or any(type(number) not in (int,float) or not math.isfinite(number)
                       or not 0.<=number<=1. for number in point)):
            raise ValueError('Choose one persistent native polygonal trim side.')
        vertices.append(np.asarray(point,dtype=float))
    a,b=vertices
    matches=[]
    for i,(start,end) in enumerate(zip(polygon,polygon[1:]+polygon[:1],strict=True)):
        if any(max(np.linalg.norm(p-start),np.linalg.norm(q-end))<=_KEY_TOL for p,q in ((a,b),(b,a))):
            matches.append(i)
    if len(matches)!=1:
        raise ValueError('The saved native spline trim side is missing or ambiguous.')
    return matches[0]


def _clip_unit(point):
    if any(not -_MOVE_TOL<=value<=1.+_MOVE_TOL for value in point):
        raise ValueError('The requested spline trim edit would leave the finite native domain.')
    return tuple(float(value) for value in np.clip(point,0.,1.))


def _positive_distance(distance):
    return (type(distance) in (int,float) and math.isfinite(distance) and distance>1.e-6)


def _move_polygon(chart,polygon,index,distance,outward,holes):
    before,after,da,db,lines=_side_motion(polygon,index,chart)
    reach=(min(_bound_motion(before,da),_bound_motion(after,db)) if outward
           else _inward_limit(before,after,da,db,lines,index))
    if distance>=reach-1.e-7:
        raise ValueError('The distance would leave the native domain or collapse an adjacent trim side.')
    if not outward and distance>=_hole_inward_limit(lines,index,chart,holes)-1.e-7:
        raise ValueError('The selected polygonal spline edit would touch or change an original hole.')
    delta=distance if outward else -distance
    next_before,next_after=_clip_unit(before+delta*da),_clip_unit(after+delta*db)
    changed=list(polygon)
    changed[index]=next_before
    changed[(index+1)%len(changed)]=next_after
    strip=(_clip_unit(before),_clip_unit(after),next_after,next_before)
    return validated_convex_polygon(changed),strip


def shift_polygonal_spline_sides(surface,moves,*,outward,preserve_holes=False):
    """Move reviewed sides atomically, in a canonical source-loop order.

    Every move translates a supporting line and leaves all other lines
    fixed. For same-direction changes the intermediate regions are nested,
    so the exact changed strips have disjoint interiors.
    """
    from UI.model.surface_body import SurfaceBody
    if (type(outward) is not bool or not isinstance(moves,(tuple,list)) or not 1<=len(moves)<=8
            or any(not isinstance(entry,(tuple,list)) or len(entry)!=2 or not _positive_distance(entry[1])
                   for entry in moves)):
        raise ValueError('Choose one to eight spline trim sides with finite positive distances.')
    chart,polygon,holes=_native_polygonal_range(surface,preserve_holes=preserve_holes)
    plan=tuple(sorted((_resolve_side(reference,polygon),distance) for reference,distance in moves))
    if len({index for index,_ in plan})!=len(plan):
        raise ValueError('A native polygonal trim side may only be adjusted once per operation.')
    strips=[]
    changed=polygon
    for index,distance in plan:
        changed,strip=_move_polygon(chart,changed,index,distance,outward,holes)
        strips.append(strip)
    if holes:
        face,strip_faces=_polygonal_faces_with_holes(surface,changed,strips)
    else:
        face=build_polynomial_polygon(chart,changed)
        strip_faces=tuple(build_polynomial_polygon(chart,strip) for strip in strips)
    old_area=native_face_area(surface.face)
    new_area=native_face_area(face)
    changed_area=(new_area-old_area) if outward else (old_area-new_area)
    strip_area=math.fsum(native_face_area(strip) for strip in strip_faces)
    if changed_area<=1.e-8 or not math.isclose(changed_area,strip_area,rel_tol=8.e-8,abs_tol=1.e-7):
        raise ValueError('The exact spline edit did not preserve the unchanged portion of the face.')
    orientation=surface.face.wrapped.Orientation()
    face=cad.Face(TopoDS.Face_s(face.wrapped.Oriented(orientation)))
    exact=tuple(cad.Face(TopoDS.Face_s(strip.wrapped.Oriented(orientation))) for strip in strip_faces)
    review=exact[0] if len(exact)==1 else cad.Compound(exact)
    return SurfaceBody(face,surface.operation),review


def shift_polygonal_spline_side(surface,reference,distance,*,outward,preserve_holes=False):
    """One side, measured between parallel supporting lines in the corner projection."""
    if not _positive_distance(distance):
        raise ValueError('Choose a finite positive distance for the spline trim edit.')
    return shift_polygonal_spline_sides(surface,((reference,distance),),outward=outward,
                                      preserve_holes=preserve_holes)


def _polygonal_faces_with_holes(source,changed,strips):
    from UI.model.restore_spline_domain import _local_holes

    clone=BRepBuilderAPI_Copy(source.face.wrapped,True,False)
    if not clone.IsDone() or clone.Shape().IsNull():
        raise ValueError('Could not copy the original polygonal spline and its inner trim wires.')
    saved=cad.Face(TopoDS.Face_s(clone.Shape()))
    location=saved.wrapped.Location()
    local=cad.Face(TopoDS.Face_s(saved.wrapped.Located(TopLoc_Location())))
    chart=finite_polynomial_chart(local)
    exterior=build_polynomial_polygon(chart,changed)
    builder=BRepBuilderAPI_MakeFace(exterior.wrapped)
    for hole in _local_holes(saved):
        builder.Add(hole)
    if not builder.IsDone():
        raise ValueError('Could not keep all original holes in the polygonal spline domain.')
    result=cad.Face(TopoDS.Face_s(builder.Face().Located(location).Oriented(saved.wrapped.Orientation())))
    holes=saved.inner_wires()
    remaining=result.inner_wires()
    if (not BRepCheck_Analyzer(result.wrapped,True,False,True).IsValid()
            or len(holes)!=len(remaining)
            or any(sum(hole.wrapped.IsPartner(original.wrapped) for hole in remaining)!=1 for original in holes)):
        raise ValueError('Could not keep all original holes in the polygonal spline domain.')
    strips=tuple(build_polynomial_polygon(chart,points) for points in strips)
    return result,tuple(cad.Face(TopoDS.Face_s(strip.wrapped.Located(location))) for strip in strips)


POLYGON_SPLINE_SIDE_KIND = 'adjust_native_polygon_spline_side'
POLYGON_SPLINE_SIDE_ARCHIVE = 487
PRESERVE_POLYGON_SPLINE_HOLES = 'preserve_native_polygon_spline_holes'
PRESERVE_POLYGON_SPLINE_ARCHIVE = 488
POLYGON_SPLINE_MULTI_SIDE_ARCHIVE = 489


def polygon_spline_record(args):
    multi=isinstance(args,dict) and 'sides' in args
    allowed={'sides','distances','outward'} if multi else {'side','distance','outward'}
    if isinstance(args,dict) and args.get(PRESERVE_POLYGON_SPLINE_HOLES) is True:
        allowed.add(PRESERVE_POLYGON_SPLINE_HOLES)
    if not isinstance(args,dict) or set(args)!=allowed or type(args['outward']) is not bool:
        raise ValueError('Choose persistent native polygonal trim sides and distances.')
    if multi:
        sides,distances=args['sides'],args['distances']
        if (not isinstance(sides,list) or not isinstance(distances,list)
                or not 2<=len(sides)==len(distances)<=8
                or any(not isinstance(side,dict) for side in sides)
                or any(type(value) not in (int,float,str) for value in distances)):
            raise ValueError('Choose two to eight distinct trim sides and one distance per side.')
        return tuple(zip(sides,distances,strict=True)),args['outward']
    if not isinstance(args['side'],dict) or type(args['distance']) not in (int,float,str):
        raise ValueError('Choose one persistent native polygonal trim side and a distance.')
    return ((args['side'],args['distance']),),args['outward']


def rebuild_polygon_spline_side(source,args,evaluate):
    from UI.model.surface_body import PolygonalSplineEditBody

    rows,outward=polygon_spline_record(args)
    result,strip=shift_polygonal_spline_sides(source,tuple((side,evaluate(raw)) for side,raw in rows),
                                            outward=outward,
                                            preserve_holes=args.get(PRESERVE_POLYGON_SPLINE_HOLES) is True)
    return PolygonalSplineEditBody(result.face,POLYGON_SPLINE_SIDE_KIND,strip)
