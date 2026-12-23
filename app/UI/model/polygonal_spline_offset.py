"""Certified normal offset of a finite convex polygon-trimmed polynomial face."""

from dataclasses import dataclass
import math
from types import SimpleNamespace

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools,BRepTools_WireExplorer
from OCP.Geom import Geom_OffsetSurface
from OCP.Geom2d import Geom2d_BezierCurve
from OCP.GeomAbs import GeomAbs_C1
from OCP.Standard import Standard_Failure
from OCP.TColgp import TColgp_Array1OfPnt2d
from OCP.TopAbs import TopAbs_FORWARD,TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec

from UI.model.freeform_surface_offset import MAX_BREP_ERROR, _certify
from UI.model.polygonal_spline_range import _remove_collinear_edges
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.restore_polygonal_spline_domain import native_trim_polygon

POLYGON_SPLINE_OFFSET_KIND = 'offset_polygonal_native_spline'
POLYGON_SPLINE_OFFSET_ARCHIVE = 490
PRESERVE_POLYGON_OFFSET_HOLES = 'preserve_polygonal_spline_offset_holes'
PRESERVE_POLYGON_OFFSET_ARCHIVE = 491

_BOUNDARY_ERROR = 'The spline offset did not preserve the exact polygonal UV trim.'


@dataclass(frozen=True)
class PolygonalOffsetCertificate:
    chart: object
    region: tuple
    regular: object
    holes: tuple = ()

    @property
    def max_distance(self):
        return self.regular.max_distance


def _hole_pcurves(face,chart):
    face=cad.Face(TopoDS.Face_s(face.wrapped.Oriented(TopAbs_FORWARD)))
    holes = []
    for wire in face.inner_wires():
        bounds = BRepTools.UVBounds_s(face.wrapped,wire.wrapped)
        minimum = chart.normalise(bounds[0],bounds[2])
        maximum = chart.normalise(bounds[1],bounds[3])
        if (not wire.is_closed or not 1<=len(wire.edges())<=32
                or any(not math.isfinite(v) or not 2.e-7<v<1.-2.e-7 for v in (*minimum,*maximum))):
            raise ValueError('Every original spline offset hole must have a bounded native trim.')
        explorer = BRepTools_WireExplorer(wire.wrapped,face.wrapped)
        ring=[]
        while explorer.More():
            item=explorer.Current()
            first,last=BRep_Tool.Range_s(item,face.wrapped)
            curve=BRep_Tool.CurveOnSurface_s(item,face.wrapped,first,last)
            if (curve is None or BRep_Tool.Degenerated_s(item)
                    or not math.isfinite(first) or not math.isfinite(last) or last<=first):
                raise ValueError('Every original spline offset hole must have a bounded native trim.')
            ring.append((curve,first,last,item.Orientation()))
            explorer.Next()
        if len(ring)!=len(wire.edges()):
            raise ValueError('Every original spline offset hole must have a bounded native trim.')
        holes.append(tuple(ring))
    return tuple(holes)


def certified_polygonal_offset(face, *, preserve_holes=False):
    if (not isinstance(face,cad.Face) or not face.is_valid
            or face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError('Choose a supported convex polygonal spline face.')
    holes=face.inner_wires()
    if preserve_holes:
        if not 1<=len(holes)<=16:
            raise ValueError('Choose a polygonal spline face with one to sixteen native offset holes.')
        from UI.model.restore_spline_domain import native_spline_outer
        from UI.model.surface_body import SurfaceBody

        outer=native_spline_outer(SurfaceBody(face)).face
    else:
        if holes:
            raise ValueError('Choose a supported convex polygonal spline face without holes.')
        outer=face
    chart = finite_polynomial_chart(outer)
    region = _remove_collinear_edges(native_trim_polygon(outer,chart))
    regular = _certify(SimpleNamespace(face=face,geometry=chart.support))
    return PolygonalOffsetCertificate(chart,region,regular,_hole_pcurves(face,chart))


def _from_pcurve(geometry,curve,first,last,orientation=None):
    maker = BRepBuilderAPI_MakeEdge(curve.Copy(),geometry,first,last)
    if not maker.IsDone():
        raise ValueError(_BOUNDARY_ERROR)
    edge = maker.Edge()
    if not BRepLib.BuildCurve3d_s(edge,5.e-8,GeomAbs_C1,14,48):
        raise ValueError(_BOUNDARY_ERROR)
    BRepLib.SameParameter_s(edge,2.e-7)
    if orientation is not None:
        edge.Orientation(orientation)
    return cad.Edge(edge)


def _offset_edge(geometry, first, last):
    uv = TColgp_Array1OfPnt2d(1,2)
    uv.SetValue(1,gp_Pnt2d(*first))
    uv.SetValue(2,gp_Pnt2d(*last))
    return _from_pcurve(geometry,Geom2d_BezierCurve(uv),0.,1.)


def _offset_polygon(geometry,certificate,orientation,expected_type=cad.GeomType.OFFSET):
    region = certificate.region
    edges = tuple(_offset_edge(geometry,certificate.chart.native_uv(*first),certificate.chart.native_uv(*last))
                  for first,last in zip(region,region[1:]+region[:1],strict=True))
    wire = cad.Wire(edges,sequenced=True)
    maker = BRepBuilderAPI_MakeFace(geometry,wire.wrapped,True)
    if not maker.IsDone():
        raise ValueError(_BOUNDARY_ERROR)
    for ring in certificate.holes:
        inner=cad.Wire([_from_pcurve(geometry,*record) for record in ring],sequenced=True)
        if not inner.is_closed:
            raise ValueError(_BOUNDARY_ERROR)
        maker.Add(inner.wrapped)
    if not maker.IsDone():
        raise ValueError(_BOUNDARY_ERROR)
    native = maker.Face()
    native.Orientation(orientation)
    face = cad.Face(native)
    if (face.geom_type!=expected_type or len(face.outer_wire().edges())!=len(edges)
            or len(face.inner_wires())!=len(certificate.holes)
            or not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid()
            or any(not BRep_Tool.SameParameter_s(edge.wrapped) or not BRep_Tool.SameRange_s(edge.wrapped)
                   or not 0.<=BRep_Tool.Tolerance_s(edge.wrapped)<=MAX_BREP_ERROR for edge in face.edges())):
        raise ValueError(_BOUNDARY_ERROR)
    return face


def _verify_region(source,result,certificate,distance):
    from UI.model.restore_spline_domain import _outer_only

    chart,region=certificate.chart,certificate.region
    actual = _remove_collinear_edges(native_trim_polygon(_outer_only(result),chart))
    if len(actual)!=len(region) or any(sum(math.dist(reference,point)<=2.e-7 for point in actual)!=1
                                       for reference in region):
        raise ValueError(_BOUNDARY_ERROR)
    target = BRep_Tool.Surface_s(result.wrapped)
    sign = -1. if source.wrapped.Orientation()==TopAbs_REVERSED else 1.
    center = np.mean(region,axis=0)
    stations = [center]
    for first,last in zip(region,region[1:]+region[:1],strict=True):
        for t in (0.,.25,.55,.8):
            boundary = (1.-t)*np.array(first)+t*np.array(last)
            stations.extend((boundary,.65*center+.35*boundary))
    for point in stations:
        uv = chart.native_uv(*point)
        p,du,dv = gp_Pnt(),gp_Vec(),gp_Vec()
        chart.support.D1(*uv,p,du,dv)
        normal = np.cross(du.Coord(),dv.Coord())
        n = np.linalg.norm(normal)
        if not math.isfinite(n) or n<=1.e-12:
            raise ValueError(_BOUNDARY_ERROR)
        expected = np.asarray(p.Coord())+normal*(sign*distance/n)
        if np.linalg.norm(np.asarray(target.Value(*uv).Coord())-expected)>MAX_BREP_ERROR:
            raise ValueError('The spline offset did not retain the requested normal displacement.')


def _verify_holes(result,certificate):
    actual=_hole_pcurves(result,certificate.chart)
    if len(actual)!=len(certificate.holes):
        raise ValueError(_BOUNDARY_ERROR)

    def signature(edge):
        curve,first,last,_ = edge
        return np.array([curve.Value(first+(last-first)*t).Coord() for t in (0.,.17,.39,.65,.87,1.)])

    remaining=[list(map(signature,ring)) for ring in actual]
    for expected in certificate.holes:
        values=list(map(signature,expected))
        matches=[]
        for index,ring in enumerate(remaining):
            if len(ring)!=len(values):
                continue
            candidate=[{j for j,path in enumerate(ring)
                        if min(np.max(np.abs(path-reference)),np.max(np.abs(path[::-1]-reference)))<=2.e-7}
                       for reference in values]
            if candidate and all(len(group)==1 for group in candidate) and len(set.union(*candidate))==len(values):
                matches.append(index)
        if len(matches)!=1:
            raise ValueError('Could not preserve every original spline hole in the normal offset.')
        del remaining[matches[0]]


def polygonal_spline_offset(face,distance,*,preserve_holes=False,canonical_zero=False):
    certificate = certified_polygonal_offset(face,preserve_holes=preserve_holes)
    certificate.regular.check_distance(distance)
    try:
        if distance==0. and canonical_zero:
            # A wall needs identical canonical parameter orientation on its
            # caps. Rebuild only the boundary representation, not the support.
            result=_offset_polygon(certificate.chart.support.Copy(),certificate,face.wrapped.Orientation(),
                                   expected_type=face.geom_type)
        elif distance==0.:
            copy=BRepBuilderAPI_Copy(face.wrapped,True,False)
            if not copy.IsDone() or copy.Shape().IsNull():
                raise ValueError(_BOUNDARY_ERROR)
            result=cad.Face(TopoDS.Face_s(copy.Shape()))
        else:
            signed = -distance if face.wrapped.Orientation()==TopAbs_REVERSED else distance
            support = Geom_OffsetSurface(certificate.chart.support.Copy(),signed)
            result = _offset_polygon(support,certificate,face.wrapped.Orientation())
        if result.is_same(face) or not result.is_valid or not math.isfinite(result.area) or result.area<=1.e-9:
            raise ValueError(_BOUNDARY_ERROR)
        _verify_region(face,result,certificate,distance)
        _verify_holes(result,certificate)
        return result
    except Standard_Failure as error:
        raise ValueError(_BOUNDARY_ERROR) from error



def rebuild_polygonal_offset(source,identity,args,names,number):
    from UI.model.freeform_surface_offset import rebuild_freeform_offset

    preserve=args.get(PRESERVE_POLYGON_OFFSET_HOLES) is True
    clean={key:value for key,value in args.items() if key != PRESERVE_POLYGON_OFFSET_HOLES} if preserve else args
    return rebuild_freeform_offset(source,identity,clean,names,number,
                                  build=lambda face,distance:polygonal_spline_offset(face,distance,preserve_holes=preserve),
                                  kind=POLYGON_SPLINE_OFFSET_KIND)
