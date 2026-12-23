"""Certified normal wall over a convex polygonal polynomial spline trim."""

import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepLib import BRepLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeThickSolid
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN,TopAbs_OUT,TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt,gp_Pnt2d

from UI.model.freeform_surface_offset import MAX_BREP_ERROR
from UI.model.freeform_surface_thicken import _patch_state
from UI.model.polygonal_spline_offset import (
    certified_polygonal_offset,polygonal_spline_offset,_verify_holes,_verify_region,
)
from UI.model.polynomial_surface_restriction import validated_convex_polygon
from UI.model.restore_polygonal_spline_domain import _uv_line

POLYGON_SPLINE_THICKEN_KIND = 'thicken_polygonal_native_spline'
POLYGON_SPLINE_THICKEN_ARCHIVE = 492
PRESERVE_POLYGON_THICKEN_HOLES = 'preserve_polygonal_spline_thicken_holes'
PRESERVE_POLYGON_THICKEN_ARCHIVE = 493
_TUBE_ERROR = 'The thickness exceeds the certified nonintersecting normal-segment distance.'
_WALL_ERROR = 'The spline wall did not preserve the complete polygonal offset and its normal side strips.'
_VOLUME_ERROR = 'The polygonal spline wall did not pass the independent normal-volume check.'
_WALL_TOL = 1.2e-5


def _clip_axis(polygon,axis,limit,sign):
    if not polygon:
        return ()
    output=[]
    a=polygon[-1]
    va=sign*(a[axis]-limit)
    for b in polygon:
        vb=sign*(b[axis]-limit)
        inside_a,inside_b=va>=-1.e-12,vb>=-1.e-12
        if inside_a!=inside_b:
            fraction=va/(va-vb)
            output.append(a+fraction*(b-a))
        if inside_b:
            output.append(b)
        a,va=b,vb
    return tuple(output)


def _uv_native_triangles(chart,region):
    original=tuple(np.array(point) for point in region)
    u,v=tuple(sorted(set(chart.knots[0]))),tuple(sorted(set(chart.knots[1])))
    if (len(u)-1)*(len(v)-1)>64:
        raise ValueError('The polygonal spline wall crosses too many verified knot cells.')
    output=[]
    for u0,u1 in zip(u,u[1:]):
        for v0,v1 in zip(v,v[1:]):
            clipped=original
            for axis,limit,sign in ((0,u0,1.),(0,u1,-1.),(1,v0,1.),(1,v1,-1.)):
                clipped=_clip_axis(clipped,axis,limit,sign)
            if len(clipped)<3:
                continue
            native=tuple(np.array(chart.native_uv(*point)) for point in clipped)
            a=native[0]
            for b,c in zip(native[1:],native[2:]):
                uvec,vvec=b-a,c-a
                det=abs(float(uvec[0]*vvec[1]-uvec[1]*vvec[0]))
                if det>1.e-14:
                    output.append((a,uvec,vvec,det))
    if not output or len(output)>256:
        raise ValueError('The polygonal spline wall crosses too many verified knot cells.')
    return tuple(output)


def _polygonal_wall_holes(certificate):
    polygons=[]
    for ring in certificate.holes:
        pairs=[]
        for curve,low,high,orientation in ring:
            if not _uv_line(curve):
                raise ValueError('Polygonal spline walls require convex inner polygons with straight native trim sides.')
            ends=[certificate.chart.normalise(*curve.Value(t).Coord()) for t in (low,high)]
            if orientation==TopAbs_REVERSED:
                ends.reverse()
            pairs.append(tuple(ends))
        if any(math.dist(pair[1],following[0])>2.e-7
               for pair,following in zip(pairs,pairs[1:]+pairs[:1],strict=True)):
            raise ValueError('The polygonal spline wall has an open or ambiguous hole trim.')
        try:
            empty=validated_convex_polygon(tuple(pair[0] for pair in pairs))
        except ValueError as error:
            raise ValueError('Polygonal spline walls require convex inner polygons with straight native trim sides.') from error
        polygons.append(empty)
    return tuple(polygons)


def integrated_polygon_normal_volume(face,certificate,low,high,order,holes=()):
    """Independent cap-to-cap swept Jacobian integral over native knot cells."""
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    sign=-1. if face.wrapped.Orientation()==TopAbs_REVERSED else 1.
    nodes,weights=np.polynomial.legendre.leggauss(order)
    nodes,weights=.5*(nodes+1.),.5*weights
    through=np.array((high-low,.5*(high*high-low*low),(high**3-low**3)/3.))
    total=0.
    regions=((1.,certificate.region),*((-1.,polygon) for polygon in holes))
    triangles=tuple((weight,*item) for weight,region in regions
                    for item in _uv_native_triangles(certificate.chart,region))
    if len(triangles)>384:
        raise ValueError('The polygonal spline wall crosses too many verified knot cells.')
    for weight,origin,uvec,vvec,det in triangles:
        for r,w_r in zip(nodes,weights,strict=True):
            for t,w_t in zip(nodes,weights,strict=True):
                # Duffy transform integrates each exact triangle, including
                # knot-cut cells, without substituting a triangulated wall.
                uv=origin+r*uvec+(1.-r)*t*vvec
                du,dv,n,nu,nv=_patch_state(adaptor,*uv,sign,second=True)
                coefficients=sign*np.array((np.dot(np.cross(du,dv),n),
                                            np.dot(np.cross(nu,dv)+np.cross(du,nv),n),
                                            np.dot(np.cross(nu,nv),n)))
                value=float(coefficients@through)
                if not math.isfinite(value) or value<=0.:
                    raise ValueError(_VOLUME_ERROR)
                total+=weight*w_r*w_t*(1.-r)*det*value
    if not math.isfinite(total) or total<=1.e-9:
        raise ValueError(_VOLUME_ERROR)
    return float(total)


def _caps(solid,face,certificate,low,high):
    output=[]
    for target in (low,high):
        matches=[]
        for candidate in solid.faces():
            expected_type=cad.GeomType.OFFSET if target else face.geom_type
            if candidate.geom_type!=expected_type:
                continue
            aligned=cad.Face(TopoDS.Face_s(candidate.wrapped.Oriented(face.wrapped.Orientation())))
            try:
                _verify_region(face,aligned,certificate,target)
                _verify_holes(aligned,certificate)
            except (ValueError,RuntimeError,Standard_Failure):
                continue
            sign_matches = candidate.wrapped.Orientation()==face.wrapped.Orientation()
            if sign_matches==(target==high):
                matches.append(candidate)
        if len(matches)!=1:
            raise ValueError(_WALL_ERROR)
        output.append(matches[0])
    if output[0].is_same(output[1]):
        raise ValueError(_WALL_ERROR)
    return tuple(output)


def _uv_edge(face,edge):
    first,last=BRep_Tool.Range_s(edge.wrapped,face.wrapped)
    curve=BRep_Tool.CurveOnSurface_s(edge.wrapped,face.wrapped,first,last)
    if curve is None or last<=first:
        raise ValueError(_WALL_ERROR)
    return tuple(np.array(curve.Value(first+(last-first)*fraction).Coord()) for fraction in (0.,.25,.5,.75,1.))


def _same_trace(a,b):
    return min(max(np.linalg.norm(x-y) for x,y in zip(a,other,strict=True))
               for other in (b,b[::-1]))<=2.e-7


def _verify_strips(face,solid,low,high,caps):
    bottom,top=caps
    side_faces=[item for item in solid.faces() if not item.is_same(bottom) and not item.is_same(top)]
    upper=[(edge,_uv_edge(top,edge)) for edge in top.edges()]
    count=len(bottom.edges())
    if len(upper)!=count or len(side_faces)!=count:
        raise ValueError(_WALL_ERROR)
    visited=set()
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    sign=-1. if face.wrapped.Orientation()==TopAbs_REVERSED else 1.
    for edge in bottom.edges():
        trace=_uv_edge(bottom,edge)
        matches=[candidate for candidate,uv in upper if _same_trace(trace,uv)]
        if len(matches)!=1:
            raise ValueError(_WALL_ERROR)
        upper_edge,=matches
        matches=[i for i,side in enumerate(side_faces)
                 if any(e.is_same(edge) for e in side.edges()) and any(e.is_same(upper_edge) for e in side.edges())]
        if len(matches)!=1 or matches[0] in visited:
            raise ValueError(_WALL_ERROR)
        index,=matches
        visited.add(index)
        side=side_faces[index]
        if len(side.edges())!=4 or not side.outer_wire().is_closed or side.inner_wires():
            raise ValueError(_WALL_ERROR)
        for uv in trace:
            base,normal=_patch_state(adaptor,*uv,sign)
            for fraction in (.2,.55,.8):
                point=base+(low+(high-low)*fraction)*normal
                if side.distance_to(cad.Vertex(*point))>_WALL_TOL:
                    raise ValueError(_WALL_ERROR)
        if len([candidate for candidate in side.edges()
                if not candidate.is_same(edge) and not candidate.is_same(upper_edge)
                and abs(candidate.length-(high-low))<=_WALL_TOL])!=2:
            raise ValueError(_WALL_ERROR)


def _classifier_check(solid,face,certificate,low,high,holes):
    adaptor=BRepAdaptor_Surface(face.wrapped,True)
    sign=-1. if face.wrapped.Orientation()==TopAbs_REVERSED else 1.
    classifier=BRepClass3d_SolidClassifier(solid.wrapped)
    margin=min(.1*(high-low),.5*(certificate.regular.tube_distance-max(abs(low),abs(high))))
    if margin<=4.*_WALL_TOL:
        raise ValueError(_TUBE_ERROR)
    center=np.mean(certificate.region,axis=0)
    points=[center,*[.5*center+.5*np.asarray(vertex) for vertex in certificate.region]]
    points.extend(np.mean(hole,axis=0) for hole in holes)
    active=0
    for uv in points:
        native=certificate.chart.native_uv(*uv)
        state=BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(*native),1.e-7).State()
        if state not in (TopAbs_IN,TopAbs_OUT):
            continue
        active+=state==TopAbs_IN
        p,n=_patch_state(adaptor,*native,sign)
        for distance,expected in ((low-margin,TopAbs_OUT),(.5*(low+high),state),(high+margin,TopAbs_OUT)):
            classifier.Perform(gp_Pnt(*(p+distance*n)),MAX_BREP_ERROR)
            if classifier.State()!=expected:
                raise ValueError(_WALL_ERROR)
    if not active:
        raise ValueError(_WALL_ERROR)


def certified_polygonal_wall(face,*,preserve_holes=False):
    certificate=certified_polygonal_offset(face,preserve_holes=preserve_holes)
    return certificate,_polygonal_wall_holes(certificate)


def polygonal_spline_thicken(face,thickness,*,symmetric=False,preserve_holes=False):
    certificate,holes=certified_polygonal_wall(face,preserve_holes=preserve_holes)
    if (type(symmetric) is not bool or type(thickness) not in (int,float)
            or not math.isfinite(thickness) or abs(thickness)<1.e-4 or symmetric and thickness<=0.):
        raise ValueError('Enter a nonzero signed thickness, or a positive symmetric total thickness.')
    low,high=(-.5*thickness,.5*thickness) if symmetric else sorted((0.,thickness))
    if max(abs(low),abs(high))>=certificate.regular.tube_distance:
        raise ValueError(_TUBE_ERROR)
    start,end=(high,low) if high==0. else (low,high)
    try:
        first=polygonal_spline_offset(face,start,preserve_holes=preserve_holes,canonical_zero=preserve_holes)
        polygonal_spline_offset(face,end,preserve_holes=preserve_holes)
        maker=BRepOffsetAPI_MakeThickSolid()
        maker.MakeThickSolidBySimple(first.wrapped,end-start)
        if not maker.IsDone():
            raise ValueError(_WALL_ERROR)
        items=cad.Compound(maker.Shape()).solids()
        if len(items)!=1:
            raise ValueError(_WALL_ERROR)
        wrapped=items[0].wrapped
        if not BRepLib.OrientClosedSolid_s(wrapped):
            raise ValueError(_WALL_ERROR)
        solid=cad.Solid(wrapped)
        count=len(first.edges())
        if (not BRepCheck_Analyzer(wrapped,True,False,True).IsValid() or len(solid.shells())!=1
                or len(solid.faces())!=count+2 or len(solid.edges())!=3*count or len(solid.vertices())!=2*count
                or any(BRep_Tool.Tolerance_s(edge.wrapped)>MAX_BREP_ERROR
                       or sum(any(e.is_same(edge) for e in part.edges()) for part in solid.faces())!=2
                       for edge in solid.edges())):
            raise ValueError(_WALL_ERROR)
        _verify_strips(face,solid,low,high,_caps(solid,face,certificate,low,high))
        _classifier_check(solid,face,certificate,low,high,holes)
        coarse=integrated_polygon_normal_volume(face,certificate,low,high,6,holes)
        fine=integrated_polygon_normal_volume(face,certificate,low,high,10,holes)
        properties=GProp_GProps()
        estimated=BRepGProp.VolumePropertiesGK_s(wrapped,properties,1.e-8,True,False,False,False,False)
        measured=properties.Mass()
        if (not math.isfinite(estimated) or not 0.<=estimated<=1.e-6 or not math.isfinite(measured) or abs(coarse-fine)>max(1.e-7,1.e-6*fine)
                or abs(measured-fine)>max(1.e-6,2.e-5*fine)):
            raise ValueError(_VOLUME_ERROR)
        return solid
    except Standard_Failure as error:
        raise ValueError(_WALL_ERROR) from error
