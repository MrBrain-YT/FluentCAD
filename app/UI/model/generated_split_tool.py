"""Extend certified generated surfaces for a finite native Split Body."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.Geom import Geom_SurfaceOfLinearExtrusion,Geom_SurfaceOfRevolution,Geom_RectangularTrimmedSurface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.Standard import Standard_Failure

from UI.model.boundary_fill import _corners
from UI.model.generated_isocurve_support import _generator_spans,certify_generated_surface_range
from UI.model.parametric_surface_extension import _support,_build_face
from UI.model.surface_body import SurfaceBody

GENERATED_SPLIT_TOOL='generated_split_tool'
GENERATED_SPLIT_ARCHIVE=384
SPLINE_RANGE_SPLIT_TOOL='spline_range_split_tool'
HOLED_SPLINE_SPLIT_TOOL = 'holed_spline_split_tool'
HOLED_SPLINE_SPLIT_ARCHIVE = 420
_MAX_EXTENSION=1.e6
_TOL=2.e-7


def generated_split_supported(face):
    return isinstance(face,cad.Face) and face.geom_type in (cad.GeomType.EXTRUSION,cad.GeomType.REVOLUTION)


def spline_range_split_supported(face):
    return isinstance(face,cad.Face) and face.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE)


def generated_split_archive_used(manifest, *, holed=False):
    from UI.model.snapshot import _feature_records
    found=False
    for args in _feature_records(manifest,'split_body'):
        flags=[key for key in (GENERATED_SPLIT_TOOL, SPLINE_RANGE_SPLIT_TOOL, HOLED_SPLINE_SPLIT_TOOL) if key in args]
        if flags:
            if (len(flags)!=1 or args[flags[0]] is not True or args.get('extend_tool') is not True
                    or 'surface_tool' not in args or 'analytic_tool' in args or 'toroidal_tool' in args):
                raise ValueError('Invalid generated splitting tool archive settings.')
            found |= (flags[0] == HOLED_SPLINE_SPLIT_TOOL) == holed
    return found


def extend_generated_split_tool(face,original):
    """Cover stock axial extent while retaining the finite exact generator.

    A certified rational control hull gives the complete generator's
    projection onto the extrusion axis. The bounding-box corner projections
    conservatively bound every point of the selected stock. Their difference
    gives sufficient native V stations, without a sampled surface fit.
    """
    if not generated_split_supported(face) or not isinstance(original,cad.Solid) or not original.is_valid:
        raise ValueError('Choose a certified native spline extrusion or revolution and one solid body.')
    try:
        support=_support(SurfaceBody(face),generated=True)
        if isinstance(support.geometry,Geom_SurfaceOfRevolution):
            return _complete_revolution(support)
        surface=BRep_Tool.Surface_s(face.wrapped)
        while isinstance(surface,Geom_RectangularTrimmedSurface):
            surface=surface.BasisSurface()
        if not isinstance(surface,Geom_SurfaceOfLinearExtrusion):
            raise ValueError('The selected tool has no native linear extrusion support.')
        axis=cad.Vector(surface.Direction().Coord()).normalized()
        basis=surface.BasisCurve()
        u0,u1=basis.FirstParameter(),basis.LastParameter()
        if not math.isfinite(u0) or not math.isfinite(u1) or u1-u0<=1.e-9:
            raise ValueError('The original spline generator has no finite reusable range.')
        original_bounds=((u0,u1),(support.trim[2],support.trim[3]))
        spans=_generator_spans(surface,original_bounds,0)
        generator=[point.dot(axis) for span in spans for point in span.poles]
        stock=[point.dot(axis) for point in _corners(original.bounding_box())]
        if not generator or not stock or not all(math.isfinite(x) for x in (*generator,*stock)):
            raise ValueError('Could not bound the native generator and the selected stock.')
        margin=max(1.,.05*(max(stock)-min(stock)))
        v0=min(support.trim[2],min(stock)-max(generator)-margin)
        v1=max(support.trim[3],max(stock)-min(generator)+margin)
        if support.trim[2]-v0>_MAX_EXTENSION or v1-support.trim[3]>_MAX_EXTENSION:
            raise ValueError('The generated splitting tool exceeds its one-million-mm extension budget.')
        bounds=(u0,u1,v0,v1)
        if all(abs(a-b)<=_TOL for a,b in zip(bounds,support.trim,strict=True)):
            return face
        return _build_face(support,bounds,growing=True)
    except Standard_Failure as error:
        raise ValueError('Could not extend the exact native generated surface across the stock.') from error


def _revolved_face(support,bounds):
    maker=BRepBuilderAPI_MakeFace(support.geometry,*bounds,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not construct the exact revolved splitting face.')
    native=maker.Face()
    native.Location(support.location)
    native.Orientation(support.face.wrapped.Orientation())
    result=cad.Face(native)
    if not result.is_valid or result.inner_wires() or result.area<=_TOL:
        raise ValueError('Could not construct a regular revolved native splitting face.')
    actual=BRepTools.UVBounds_s(native)
    angular_shift=round((actual[0]-bounds[0])/math.tau)*math.tau
    expected=(bounds[0]+angular_shift,bounds[1]+angular_shift,bounds[2],bounds[3])
    if any(abs(a-b)>_TOL for a,b in zip(actual,expected,strict=True)):
        raise ValueError('The complete revolution changed its original native parameter domain.')
    return result,actual


def _complete_revolution(support):
    """Retain the complete finite meridian and exactly one angular period.

    Certify a half-period of the complete generator first. Its strict
    monotone meridian witness and positive radial distance certify all
    angular copies. A true periodic seam is allowed exactly once here;
    the ordinary rectangular range editor still refuses a full turn.
    """
    basis=support.geometry.BasisCurve()
    low,high=basis.FirstParameter(),basis.LastParameter()
    if not all(map(math.isfinite,(low,high))) or high-low<=1.e-9:
        raise ValueError('The generated revolution has no finite reusable meridian.')
    start=0.  # Canonical period; OCC reuses the actual seam only at this chart.
    half,(a,b,c,d)=_revolved_face(support,(start,start+math.pi,low,high))
    certify_generated_surface_range(half,((a,b),(c,d)))
    complete,bounds=_revolved_face(support,(start,start+math.tau,low,high))
    if not math.isclose(complete.area,2.*half.area,rel_tol=1.e-8,abs_tol=1.e-6):
        raise ValueError('The exact full-turn tool area does not match the certified meridian.')
    edges=complete.edges()
    seams=[edge for edge in edges if BRep_Tool.IsClosed_s(edge.wrapped,complete.wrapped)]
    circles=[edge for edge in edges if edge.is_closed and edge.geom_type==cad.GeomType.CIRCLE]
    if len(seams)!=1 or len(circles)!=2 or not complete.outer_wire().is_closed:
        raise ValueError('The full-turn tool does not have one native seam and two circular rims.')
    return complete

def extend_spline_range_split_tool(face, *, preserve_holes=False):
    """Recover the original finite nonperiodic spline domain, retaining holes when reviewed."""
    if not spline_range_split_supported(face):
        raise ValueError('Choose a bounded native Bézier or B-spline face.')
    try:
        source = SurfaceBody(face)
        if preserve_holes:
            from UI.model.restore_spline_domain import native_spline_outer, restore_spline_domain

            outer = native_spline_outer(source)
            support = _support(outer, generated=False)
            if support.domain == support.trim:
                return face
            return restore_spline_domain(source).face
        support = _support(source, generated=False)
        if support.domain == support.trim:
            return face
        return _build_face(support,support.domain,growing=True)
    except Standard_Failure as error:
        raise ValueError('Could not recover the complete native spline domain.') from error
