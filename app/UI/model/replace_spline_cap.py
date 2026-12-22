"""Replace one proven prismatic cap by a finite affine-chart spline wall."""
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Geom import Geom_BezierSurface,Geom_BSplineSurface,Geom_RectangularTrimmedSurface
from OCP.Standard import Standard_Failure

from UI.model.heal_prismatic_openings import _profile
from UI.model.parametric_surface_extension import _support,_build_face
from UI.model.prismatic_face_offset import _area_and_topology
from UI.model.spline_iso_vector import _affine_chart,spline_iso_target
from UI.model.split_body_surface import split_body_with_surface
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import SurfaceBody

SPLINE_CAP_REPLACEMENT='spline_cap_replacement'
SPLINE_CAP_REPLACEMENT_ARCHIVE=401


def _stock_profile(body,source):
    if (not isinstance(body,cad.Solid) or not body.is_valid or len(body.shells())!=1
            or source.geom_type!=cad.GeomType.PLANE or len(body.faces())>64
            or not any(source.is_same(face) for face in body.faces())):
        raise ValueError('Choose one complete planar end cap of a single uniform extrusion.')
    copier=BRepBuilderAPI_Copy(body.wrapped,True,False)
    if not copier.IsDone() or copier.Shape().IsNull():
        raise ValueError('Could not isolate the reviewed prismatic source.')
    isolated=cad.Solid(copier.Shape())
    mapped=copier.ModifiedShape(source.wrapped)
    faces=tuple(isolated.faces())
    target=[i for i,f in enumerate(faces) if f.wrapped.IsSame(mapped)]
    if len(target)!=1:
        raise ValueError('Could not identify the reviewed planar cap on the isolated stock.')
    t,=target
    opposite=[]
    tolerance=max(2.e-7,1.e-9*isolated.bounding_box().size.length)
    for i,candidate in enumerate(faces):
        if i==t or candidate.geom_type!=cad.GeomType.PLANE or len(candidate.inner_wires())!=len(source.inner_wires()):
            continue
        proof=_profile(isolated,faces,i,t,tolerance)
        if proof is not None:
            opposite.append(proof)
    if len(opposite)!=1:
        raise ValueError('The selected cap must have one opposite footprint and uninterrupted extrusion walls.')
    return opposite[0]


def _chart_surface(tool):
    native=BRep_Tool.Surface_s(tool.wrapped)
    while isinstance(native,Geom_RectangularTrimmedSurface):
        native=native.BasisSurface()
    if not isinstance(native,(Geom_BezierSurface,Geom_BSplineSurface)):
        raise ValueError('The replacement is not a native Bézier or B-spline face.')
    return native


def _cap_uv_bounds(cap,coordinates):
    # This bounding rectangle is conservative even for round/wavy
    # perimeters. A valid affine chart contains every point of the section
    # if it contains all four corners of this exact planar bounding box.
    frame=cad.Plane(cap)
    bbox=frame.to_local_coords(cap).bounding_box()
    return tuple(coordinates(frame.from_local_coords(corner)) for corner in
                 ((bbox.min.X,bbox.min.Y,0.),(bbox.min.X,bbox.max.Y,0.),
                  (bbox.max.X,bbox.min.Y,0.),(bbox.max.X,bbox.max.Y,0.)))


def _trimmed_heights(surface,bounds,origin,axis):
    patch=surface.Copy()
    if isinstance(patch,Geom_BezierSurface):
        patch.Segment(*bounds)
    else:
        patch.Segment(*bounds,1.e-10,1.e-10)
    heights=[(cad.Vector(patch.Pole(i,j).Coord())-origin).dot(axis)
             for i in range(1,patch.NbUPoles()+1) for j in range(1,patch.NbVPoles()+1)]
    if not heights or not all(math.isfinite(z) and abs(z)<=1.e6 for z in heights):
        raise ValueError('The replacement spline cap exceeds the supported height range.')
    return min(heights),max(heights)


def _spline_tool(face,proof,extend,*,fixed_bottom=True):
    support=_support(SurfaceBody(face),generated=False)
    bounds=support.trim
    tool=face
    if extend and support.domain!=support.trim:
        tool=_build_face(support,support.domain,growing=True)
        bounds=support.domain
    surface=_chart_surface(tool)
    coordinates,_transverse=_affine_chart(surface,proof.normal)
    cap=proof.caps[0]
    uv=_cap_uv_bounds(cap,coordinates)
    for i,(low,high) in enumerate(zip(bounds[::2],bounds[1::2],strict=True)):
        if min(point[i] for point in uv)<low-1.e-8 or max(point[i] for point in uv)>high+1.e-8:
            raise ValueError('The finite spline replacement does not cover the complete cap footprint.')
    low,high=_trimmed_heights(surface,bounds,cap.center(),proof.normal)
    if fixed_bottom and low<=proof.tolerance:
        raise ValueError('The spline replacement would reach or cross the unchanged end plane.')
    if high-low<=proof.tolerance:
        raise ValueError('Choose a nonplanar spline cap, not a flat replacement.')
    return tool,low,high


def _closest_partition(blank,tool,proof,*,original_cap=None):
    cap=proof.caps[0] if original_cap is None else original_cap
    part=split_body_with_surface(cad.Part([blank]),0,tool)
    pieces=tuple(part.solids())
    if len(pieces)!=2:
        raise ValueError('The replacement spline must split the extended extrusion into exactly two parts.')
    kept=[piece for piece in pieces if any(f.geom_type==cad.GeomType.PLANE
          and _area_and_topology(f,cap,proof.tolerance) for f in piece.faces())]
    if len(kept)!=1:
        raise ValueError('The unchanged end cap did not survive the spline replacement.')
    result,=kept
    trimmed=[f for f in result.faces() if f.geom_type==tool.geom_type]
    if (not result.is_valid or len(result.shells())!=1 or len(result.faces())!=len(proof.faces)
            or len(trimmed)!=1 or len(trimmed[0].inner_wires())!=len(cap.inner_wires())):
        raise ValueError('The spline cap did not preserve the reviewed walls and through openings.')
    actual=trimmed[0]
    if not _covered_terminal(actual,tool):
        raise ValueError('The rebuilt end is not fully covered by the original native replacement.')
    return result


def replace_prismatic_cap_with_spline(body,source,tool,*,extend=False):
    """Keep the original prismatic footprint/walls below one native spline cap."""
    if type(extend) is not bool or not spline_iso_target(tool):
        raise ValueError('Choose a finite native spline cap replacement.')
    try:
        proof=_stock_profile(body,source)
        surface,_,high=_spline_tool(tool,proof,extend)
        margin=max(1.,high*.05)
        blank=cad.Solid.extrude(proof.caps[0],proof.normal*(high+margin))
        if not blank.is_valid or len(blank.faces())!=len(proof.faces):
            raise ValueError('Could not extend the unchanged native prismatic walls.')
        return _closest_partition(blank,surface,proof)
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not rebuild the reviewed native spline cap.') from error


def _covered_terminal(face,tool):
    if face.geom_type!=tool.geom_type:
        return False
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    # Compare both sides with the same adaptive surface quadrature.
    # Default integration differs across curved bore trim representations.
    left,right=(BRepBuilderAPI_Copy(item.wrapped,True,False) for item in (face,tool))
    if not left.IsDone() or not right.IsDone():
        return False
    common=BRepAlgoAPI_Common(left.Shape(),right.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        return False
    coverage=sum(native_face_area(patch) for patch in cad.Compound(common.Shape()).faces())
    return math.isclose(coverage,native_face_area(face),rel_tol=3.e-7,abs_tol=1.e-7)


def replace_both_prismatic_caps_with_splines(body,jobs):
    """Replace two opposite native caps in one checked final extrusion.

    Both affine charts must cover the same complete footprint. Their
    control hulls prove a positive thickness everywhere before either
    Boolean is evaluated. Keep the one central cell bounded by the two
    exact native targets, not the result of an unconstrained local edit.
    """
    if (len(jobs)!=2 or any(not isinstance(source,cad.Face) or not spline_iso_target(tool)
                           or type(extend) is not bool for source,tool,extend in jobs)):
        raise ValueError('Choose two opposite planar caps and two finite native spline replacements.')
    (top,upper,extend_upper),(bottom,lower,extend_lower)=jobs
    try:
        proof=_stock_profile(body,top)
        base=proof.caps[0]
        if (not any(bottom.is_same(face) for face in body.faces()) or bottom.geom_type!=cad.GeomType.PLANE
                or bottom.normal_at().dot(base.normal_at())<1.-1.e-9 or not _area_and_topology(bottom,base,proof.tolerance)):
            raise ValueError('Both reviewed sources must be the opposite complete caps of the same extrusion.')
        upper_tool,upper_low,upper_high=_spline_tool(upper,proof,extend_upper,fixed_bottom=False)
        lower_tool,lower_low,lower_high=_spline_tool(lower,proof,extend_lower,fixed_bottom=False)
        if lower_high>=upper_low-proof.tolerance:
            raise ValueError('The two spline caps do not certify a strictly positive thickness everywhere.')
        margin=max(1.,.05*(upper_high-lower_low))
        seed=base.moved(cad.Location(proof.normal*(lower_low-margin)))
        blank=cad.Solid.extrude(seed,proof.normal*(upper_high-lower_low+2.*margin))
        if not blank.is_valid or len(blank.faces())!=len(proof.faces):
            raise ValueError('Could not reconstruct the unchanged native extrusion walls.')
        front=_closest_partition(blank,upper_tool,proof,original_cap=seed)
        ends=[face for face in front.faces() if _covered_terminal(face,upper_tool)]
        if len(ends)!=1:
            raise ValueError('The exact first spline cap did not survive the partition.')
        upper_area=native_face_area(ends[0])
        split=split_body_with_surface(cad.Part([front]),0,lower_tool)
        solids=tuple(split.solids())
        if len(solids)!=2:
            raise ValueError('The second spline cap did not divide the reconstructed extrusion.')
        candidates=[solid for solid in solids if sum(
            _covered_terminal(face,upper_tool) and math.isclose(native_face_area(face),upper_area,rel_tol=3.e-7,abs_tol=1.e-7)
            for face in solid.faces())==1]
        if len(candidates)!=1:
            raise ValueError('Could not establish one central solid between both reviewed spline caps.')
        result,=candidates
        a=[face for face in result.faces() if _covered_terminal(face,upper_tool)]
        b=[face for face in result.faces() if _covered_terminal(face,lower_tool)]
        if (not result.is_valid or len(result.shells())!=1 or len(result.faces())!=len(proof.faces)
                or len(a)!=1 or len(b)!=1 or a[0].is_same(b[0])
                or any(len(face.inner_wires())!=len(base.inner_wires()) for face in (*a,*b))):
            raise ValueError('Both native spline end interfaces and all original through openings must survive.')
        return result
    except Standard_Failure as error:
        raise ValueError('OpenCascade could not rebuild both reviewed native spline caps.') from error
