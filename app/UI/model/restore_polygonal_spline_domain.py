"""Restore a precisely identified polygonal outer trim on a native spline chart."""

import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.Geom2d import Geom2d_BezierCurve, Geom2d_BSplineCurve, Geom2d_Line, Geom2d_TrimmedCurve
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.split_face_review import native_face_area

RESTORE_POLYGONAL_SPLINE_DOMAIN = 'restore_polygonal_native_spline_domain'
RESTORE_POLYGONAL_SPLINE_ARCHIVE = 485
RESTORE_HOLED_POLYGONAL_DOMAIN = 'restore_holed_polygonal_spline_domain'
RESTORE_HOLED_POLYGONAL_ARCHIVE = 486

_UV_TOL = 2.e-8
_MAX_EDGES = 32


def _uv_line(pcurve):
    curve = pcurve.BasisCurve() if isinstance(pcurve,Geom2d_TrimmedCurve) else pcurve
    if isinstance(curve,Geom2d_Line):
        return True
    return (isinstance(curve,(Geom2d_BezierCurve,Geom2d_BSplineCurve))
            and not curve.IsRational() and curve.Degree()==1 and curve.NbPoles()==2)


def native_trim_polygon(face, chart, *, allow_full=False):
    """Read the complete outer loop in its original native parameter space."""
    if (not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid()
            or face.inner_wires() or not 3<=len(face.edges())<=_MAX_EDGES):
        raise ValueError('Choose a finite spline face with one polygonal outer loop and no inner trims.')
    explorer = BRepTools_WireExplorer(face.outer_wire().wrapped,face.wrapped)
    pairs = []
    while explorer.More():
        edge = explorer.Current()
        low,high = BRep_Tool.Range_s(edge,face.wrapped)
        curve = BRep_Tool.CurveOnSurface_s(edge,face.wrapped,low,high)
        if (curve is None or not _uv_line(curve) or not math.isfinite(low) or not math.isfinite(high)
                or high<=low or BRep_Tool.Degenerated_s(edge)):
            raise ValueError('The outer trim must consist of exact straight native parameter edges.')
        ends = [np.array(chart.normalise(*curve.Value(t).Coord())) for t in (low,high)]
        if edge.Orientation()==TopAbs_REVERSED:
            ends.reverse()
        if any(np.any(point < -_UV_TOL) or np.any(point>1.+_UV_TOL) for point in ends):
            raise ValueError('The original trim is outside the verified finite spline domain.')
        if np.linalg.norm(ends[0]-ends[1])<=_UV_TOL:
            raise ValueError('The polygonal native trim has a degenerate edge.')
        pairs.append(tuple(ends))
        explorer.Next()
    if (len(pairs)!=len(face.edges())
            or any(np.linalg.norm(end-following[0])>_UV_TOL
                   for (_,end),following in zip(pairs,pairs[1:]+pairs[:1],strict=True))):
        raise ValueError('The polygonal native trim is open or ambiguous.')
    polygon = tuple(a for a,_ in pairs)
    double = sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(polygon,polygon[1:]+polygon[:1],strict=True))
    area = abs(float(double))*.5
    if area<=_UV_TOL or area>1.+_UV_TOL:
        raise ValueError('The polygonal native trim is open or ambiguous.')
    if area>=1.-_UV_TOL and not allow_full:
        raise ValueError('The selected outer boundary already covers the original spline domain.')
    return polygon


def polygonal_native_restore_source(source, *, preserve_holes=False):
    from UI.model.surface_body import SurfaceBody
    if (not isinstance(source,SurfaceBody) or
            source.face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)):
        raise ValueError('Choose a finite spline face with one polygonal outer loop and no inner trims.')
    face = source.face
    holes = tuple(face.inner_wires())
    if preserve_holes:
        from UI.model.restore_spline_domain import native_spline_outer
        if not 1<=len(holes)<=32 or not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid():
            raise ValueError('Choose a valid polygonally trimmed spline face with one to 32 intact holes.')
        outer = native_spline_outer(source).face
    else:
        outer = face
    chart = finite_polynomial_chart(outer)
    polygon = native_trim_polygon(outer,chart)
    for hole in holes:
        if not hole.is_closed:
            raise ValueError('Every original spline hole must remain strictly inside the finite domain.')
        limits = BRepTools.UVBounds_s(face.wrapped,hole.wrapped)
        minimum = chart.normalise(limits[0],limits[2])
        maximum = chart.normalise(limits[1],limits[3])
        if not all(math.isfinite(value) and _UV_TOL<value<1.-_UV_TOL for value in (*minimum,*maximum)):
            raise ValueError('Every original spline hole must remain strictly inside the finite domain.')
    return chart,polygon


def can_restore_polygonal_domain(source):
    try:
        face = getattr(source,'face',None)
        polygonal_native_restore_source(source,preserve_holes=bool(face is not None and face.inner_wires()))
    except (ValueError, RuntimeError, Standard_Failure):
        return False
    return True


def restore_polygonal_domain(source, *, preserve_holes=False):
    from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND, SurfaceBody
    try:
        chart,_ = polygonal_native_restore_source(source,preserve_holes=preserve_holes)
        if preserve_holes:
            return _restore_with_holes(source,chart)
        copy = chart.support.Copy()
        maker = BRepBuilderAPI_MakeFace(copy,*chart.domain,1.e-7)
        if not maker.IsDone():
            raise ValueError('Could not restore the original polygon-trimmed spline domain.')
        face = cad.Face(maker.Face())
        if (not BRepCheck_Analyzer(face.wrapped,True,False,True).IsValid()
                or len(face.edges())!=4 or face.inner_wires() or face.geom_type!=source.face.geom_type
                or native_face_area(face)<=native_face_area(source.face)+1.e-8):
            raise ValueError('Could not restore the original polygon-trimmed spline domain.')
        # The copied support has the identical point and derivative chart.
        # Reuse its original topological sign, not a sampled trim normal.
        face = cad.Face(TopoDS.Face_s(face.wrapped.Oriented(source.face.wrapped.Orientation())))
        return SurfaceBody(face,RESTORE_OUTER_TRIM_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not restore the original polygon-trimmed spline domain.') from error



def _restore_with_holes(source,chart):
    from UI.model.restore_spline_domain import _local_holes, native_spline_outer
    from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND, SurfaceBody

    clone = BRepBuilderAPI_Copy(source.face.wrapped,True,False)
    if not clone.IsDone() or clone.Shape().IsNull():
        raise ValueError('Could not copy the original polygonal spline and its inner trim wires.')
    saved = cad.Face(TopoDS.Face_s(clone.Shape()))
    loc = saved.wrapped.Location()
    local = TopoDS.Face_s(saved.wrapped.Located(TopLoc_Location()))
    native = BRep_Tool.Surface_s(local)
    outer = BRepBuilderAPI_MakeFace(native,*chart.domain,1.e-7)
    if not outer.IsDone():
        raise ValueError('Could not restore the original polygon-trimmed spline domain.')
    outside = outer.Face()
    add = BRepBuilderAPI_MakeFace(outside)
    for wire in _local_holes(saved):
        add.Add(wire)
    if not add.IsDone():
        raise ValueError('Could not keep all original holes in the polygonal spline domain.')
    result = cad.Face(TopoDS.Face_s(add.Face().Located(loc).Oriented(saved.wrapped.Orientation())))
    original_holes = saved.inner_wires()
    final_holes = result.inner_wires()
    if (not BRepCheck_Analyzer(result.wrapped,True,False,True).IsValid()
            or len(result.outer_wire().edges()) != 4 or len(original_holes)!=len(final_holes)
            or any(sum(hole.wrapped.IsPartner(before.wrapped) for hole in final_holes)!=1
                   for before in original_holes)):
        raise ValueError('Could not keep all original holes in the polygonal spline domain.')
    outer_before = native_spline_outer(SurfaceBody(saved,source.operation)).face
    expected = native_face_area(cad.Face(outside))-native_face_area(outer_before)
    actual = native_face_area(result)-native_face_area(saved)
    if expected<=1.e-8 or not math.isclose(actual,expected,rel_tol=5.e-8,abs_tol=1.e-7):
        raise ValueError('The polygonal spline restore did not change only the exterior region.')
    return SurfaceBody(result,RESTORE_OUTER_TRIM_KIND)
