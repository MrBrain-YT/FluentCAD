"""Recover a finite native spline domain while keeping the original inner trims."""
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.ShapeBuild import ShapeBuild_ReShape
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD,TopAbs_WIRE
from OCP.TopoDS import TopoDS,TopoDS_Iterator
from OCP.TopLoc import TopLoc_Location

from UI.model.parametric_surface_extension import _support,_build_face,_uv_scale
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND,SurfaceBody

RESTORE_NATIVE_SPLINE_DOMAIN='restore_native_spline_domain'
RESTORE_NATIVE_SPLINE_ARCHIVE=395


def _outer_only(face):
    holes=tuple(face.inner_wires())
    if not holes:
        return face
    rewrite=ShapeBuild_ReShape()
    for hole in holes:
        rewrite.Remove(hole.wrapped)
    shape=rewrite.Apply(face.wrapped)
    if shape.IsNull():
        raise ValueError('Could not isolate the original native spline outer trim.')
    outer=cad.Face(TopoDS.Face_s(shape))
    if not outer.is_valid or outer.inner_wires():
        raise ValueError('Could not isolate the original native spline outer trim.')
    return outer


def _restore_support(source):
    if (not isinstance(source,SurfaceBody) or not source.face.is_valid
            or source.face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
            or len(source.face.inner_wires())>32):
        raise ValueError('Choose a finite native Bézier or B-spline face with up to 32 intact inner loops.')
    outer=_outer_only(source.face)
    support=_support(SurfaceBody(outer),generated=False)
    if all(abs(a-b)<=_uv_scale(support.domain) for a,b in zip(support.trim,support.domain,strict=True)):
        raise ValueError('The selected outer boundary already covers the original spline domain.')
    return support


def can_restore_spline_domain(source):
    try:
        _restore_support(source)
    except (ValueError,RuntimeError,Standard_Failure):
        return False
    return True


def _local_holes(face):
    forward=face.wrapped.Oriented(TopAbs_FORWARD)
    # Iterate local child wires without compounding parent orientation or
    # location; the reconstructed face will reuse exactly that frame.
    outer=BRepTools.OuterWire_s(face.wrapped)
    native=TopoDS_Iterator(forward,False,False)
    holes=[]
    while native.More():
        child=native.Value()
        if child.ShapeType()==TopAbs_WIRE and not child.IsPartner(outer):
            holes.append(TopoDS.Wire_s(child))
        native.Next()
    if len(holes)!=len(face.inner_wires()):
        raise ValueError('Could not preserve each original native inner trim wire.')
    return holes


def native_spline_outer(source):
    if (not isinstance(source,SurfaceBody) or not source.face.is_valid
            or source.face.geom_type not in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)
            or not 1<=len(source.face.inner_wires())<=32):
        raise ValueError('Choose a finite native spline face with one to 32 intact inner loops.')
    return SurfaceBody(_outer_only(source.face),source.operation)


def edit_native_spline_outer(source,build_outer,kind):
    """Reuse the original native holes after one exact outer-range edit."""
    try:
        copy=BRepBuilderAPI_Copy(source.face.wrapped,True,False)
        if not copy.IsDone() or copy.Shape().IsNull():
            raise ValueError('Could not isolate the exact original spline face.')
        current=cad.Face(TopoDS.Face_s(copy.Shape()))
        saved=SurfaceBody(current,source.operation)
        outer_before=native_spline_outer(saved)
        support=_support(outer_before,generated=False)
        outer=build_outer(outer_before)
        bounds=BRepTools.UVBounds_s(outer.wrapped)
        epsilon=_uv_scale(support.domain)
        for hole in current.inner_wires():
            uv=BRepTools.UVBounds_s(current.wrapped,hole.wrapped)
            if any(not math.isfinite(value) or (value<=limit+epsilon if i%2==0 else value>=limit-epsilon)
                   for i,(value,limit) in enumerate(zip(uv,bounds,strict=True))):
                raise ValueError('The selected spline range would change or touch an original inner trim.')
        base=outer.wrapped.Located(TopLoc_Location())
        builder=BRepBuilderAPI_MakeFace(TopoDS.Face_s(base.Oriented(TopAbs_FORWARD)))
        for hole in _local_holes(current):
            builder.Add(hole)
        if not builder.IsDone():
            raise ValueError('Could not retain the native inner wires on the full spline support.')
        native=builder.Face()
        native.Location(support.location)
        native.Orientation(current.wrapped.Orientation())
        result=cad.Face(native)
        holes=tuple(result.inner_wires())
        original=tuple(current.inner_wires())
        if (not result.is_valid or result.geom_type!=current.geom_type or len(holes)!=len(original)
                or any(sum({e for e in hole.edges()}=={e for e in prior.edges()} for hole in holes)!=1 for prior in original)):
            raise ValueError('Restoring the spline domain changed an original internal trim.')
        expected=native_face_area(outer)-native_face_area(outer_before.face)
        actual=native_face_area(result)-native_face_area(current)
        if abs(expected)<=1.e-8 or not math.isclose(actual,expected,rel_tol=5.e-8,abs_tol=1.e-7):
            raise ValueError('The spline range edit did not change only the outer region.')
        return SurfaceBody(result,kind)
    except Standard_Failure as error:
        raise ValueError('Could not preserve the original native spline inner trims.') from error


def restore_spline_domain(source):
    """Expand only the rectangular outer border to the existing finite domain."""
    support=_restore_support(source)
    if not source.face.inner_wires():
        try:
            return SurfaceBody(_build_face(support,support.domain,growing=True),RESTORE_OUTER_TRIM_KIND)
        except Standard_Failure as error:
            raise ValueError('Could not restore the full finite native spline domain.') from error

    def complete(body):
        plan=_restore_support(body)
        return _build_face(plan,plan.domain,growing=True)

    return edit_native_spline_outer(source,complete,RESTORE_OUTER_TRIM_KIND)
