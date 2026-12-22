"""Replace a proven prismatic end by one outward native analytic cap."""
from dataclasses import replace
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.heal_blind_pockets import _volume
from UI.model.prismatic_face_offset import _area_and_topology

from UI.model.replace_spline_cap import _covered_terminal,_spline_tool,_stock_profile,spline_iso_target
from UI.model.round_surface_support import ROUND_SUPPORT_TYPES,support_of

ROUND_PRISMATIC_CAP='round_prismatic_cap_replacement'
ROUND_PRISMATIC_CAP_ARCHIVE=402


def round_prism_cap_pair(source,tool):
    return (isinstance(source,cad.Face) and source.geom_type==cad.GeomType.PLANE
            and isinstance(tool,cad.Face) and tool.geom_type in ROUND_SUPPORT_TYPES)


def _bottom_corners(cap):
    frame=cad.Plane(cap)
    bbox=frame.to_local_coords(cap).bounding_box()
    return tuple(frame.from_local_coords((x,y,0.)) for x in (bbox.min.X,bbox.max.X) for y in (bbox.min.Y,bbox.max.Y))


def _upper_sphere(support,axis,bottom,corners,tolerance):
    radial=[]
    for point in corners:
        offset=point-support.center
        radial.append((offset-axis*offset.dot(axis)).length)
    greatest=max(radial)
    radius=support.base_radius
    if greatest>=radius-tolerance:
        raise ValueError('The spherical replacement does not span the complete cap footprint before its equator.')
    origin=(support.center-bottom.center()).dot(axis)
    low=origin+math.sqrt(radius*radius-greatest*greatest)
    high=origin+radius
    dome=cad.Solid.make_sphere(radius,cad.Plane(support.center,z_dir=axis),0.,90.,360.)
    return dome,low,high


def _upper_axial(support,axis,bottom,corners,tolerance):
    line=support.axis
    if abs(line.dot(axis))>1.e-9:
        raise ValueError('The cylinder or cone axis must be parallel to the unchanged prismatic end plane.')
    x=axis.cross(line).normalized()
    stations=[support.station(point) for point in corners]
    width=max(abs((point-support.center).dot(x)) for point in corners)
    a,b=min(stations),max(stations)
    radius=min(support.radius(a),support.radius(b))
    if radius<=width+tolerance:
        raise ValueError('The round replacement would miss the footprint or cross the apex or equator.')
    origin=(support.center-bottom.center()).dot(axis)
    low=origin+math.sqrt(radius*radius-width*width)
    high=origin+max(support.radius(a),support.radius(b))
    margin=max(2.e-6,8.*tolerance)
    a-=margin
    b+=margin
    if min(support.radius(a),support.radius(b))<=tolerance:
        raise ValueError('The reviewed cone reaches its apex at an end of the prismatic footprint.')
    plane=cad.Plane(support.point(a),x_dir=x,z_dir=line)
    if support.kind==cad.GeomType.CYLINDER:
        dome=cad.Solid.make_cylinder(support.base_radius,b-a,plane,180.)
    else:
        dome=cad.Solid.make_cone(support.radius(a),support.radius(b),b-a,plane,180.)
    return dome,low,high


def round_prism_cap_tool(tool,proof,*,fixed_bottom=True):
    """Certify a unique outward ray hit over the entire planar footprint."""
    support=support_of(tool)
    bottom=proof.caps[0]
    axis=proof.normal
    corners=_bottom_corners(bottom)
    if support.kind==cad.GeomType.SPHERE:
        dome,low,high=_upper_sphere(support,axis,bottom,corners,proof.tolerance)
    else:
        dome,low,high=_upper_axial(support,axis,bottom,corners,proof.tolerance)
    faces=[face for face in dome.faces() if face.geom_type==support.kind]
    if (len(faces)!=1 or not dome.is_valid or not all(math.isfinite(v) and abs(v)<=1.e6 for v in (low,high))
            or (fixed_bottom and low<=proof.tolerance)):
        raise ValueError('The reviewed analytic cap would reach the unchanged end plane or exceed the supported height.')
    return faces[0],low,high


def _split_verified_native(blank,surface):
    stock,tool=(BRepBuilderAPI_Copy(item.wrapped,True,False) for item in (blank,surface))
    if not stock.IsDone() or not tool.IsDone():
        raise ValueError('Could not isolate the exact analytic replacement and its blank.')
    splitter=BOPAlgo_Splitter()
    splitter.SetNonDestructive(True)
    splitter.AddArgument(stock.Shape())
    splitter.AddTool(tool.Shape())
    splitter.Perform()
    if splitter.HasErrors() or splitter.Shape().IsNull():
        raise ValueError('Could not partition the original extrusion by the analytic cap.')
    pieces=tuple(cad.Compound(splitter.Shape()).solids())
    if (len(pieces)!=2 or not all(piece.is_valid for piece in pieces)
            or not math.isclose(sum(_volume(piece) for piece in pieces),_volume(blank),rel_tol=5.e-8,abs_tol=1.e-7)):
        raise ValueError('The analytic replacement did not conserve the original extended stock volume.')
    return pieces


def _native_analytic_partition(blank,surface,proof,*,original_cap=None):
    pieces=_split_verified_native(blank,surface)
    cap=proof.caps[0] if original_cap is None else original_cap
    kept=[(piece,face) for piece in pieces for face in piece.faces()
          if face.geom_type==cad.GeomType.PLANE and _area_and_topology(cap,face,proof.tolerance)]
    if len(kept)!=1:
        raise ValueError('The unchanged planar end did not survive the analytic cap replacement.')
    result,bottom=kept[0]
    end=[face for face in result.faces() if _covered_terminal(face,surface)]
    if len(end)!=1 or len(result.faces())!=len(proof.faces) or len(result.shells())!=1:
        raise ValueError('The analytic cap did not retain the exact surrounding prismatic topology.')
    terminal,=end
    # A periodic native seam can turn a hole loop into a single boundary
    # chain in UV, so certify through openings by original bottom rims and
    # continuous lateral wall incidence rather than counting UV wires.
    others=[face for face in result.faces() if not face.is_same(bottom) and not face.is_same(terminal)]
    walls=[]
    for edge in bottom.edges():
        matches=[face for face in others if any(e.is_same(edge) for e in face.edges())]
        if len(matches)!=1:
            raise ValueError('An original footprint rim no longer reaches exactly one side wall.')
        walls.append(matches[0])
    if set(walls)!=set(others) or any(
            not any(a.is_same(b) for a in wall.edges() for b in terminal.edges()) for wall in others):
        raise ValueError('The analytic cap did not retain every original through wall.')
    return result,terminal


def replace_prismatic_cap_with_round(body,source,tool,*,extend=False):
    """Use one exact outward half of the same analytic support, never a fit."""
    if type(extend) is not bool or not round_prism_cap_pair(source,tool):
        raise ValueError('Choose a planar prismatic cap and a cylindrical, conical or spherical surface.')
    try:
        proof=_stock_profile(body,source)
        surface,_,height=round_prism_cap_tool(tool,proof)
        blank=cad.Solid.extrude(proof.caps[0],proof.normal*(height+max(1.,.05*height)))
        if not blank.is_valid or len(blank.faces())!=len(proof.faces):
            raise ValueError('Could not retain all original prismatic walls before the round cap cut.')
        result,end=_native_analytic_partition(blank,surface,proof)
        if not extend and not _covered_terminal(end,tool):
            raise ValueError('The finite round replacement does not cover the exact outward cap; enable Extend or choose a larger face.')
        return result
    except (Standard_Failure,StopIteration) as error:
        raise ValueError('Could not verify the exact outward analytic cap on the reviewed prism.') from error


def _trim_target(mode,tool,proof,extend,*,lower=False):
    if mode=='round':
        reference=replace(proof,cap_indices=tuple(reversed(proof.cap_indices)),normal=-proof.normal) if lower else proof
        surface,low,high=round_prism_cap_tool(tool,reference,fixed_bottom=False)
        return (surface,proof.height-high,proof.height-low) if lower else (surface,low,high)
    return _spline_tool(tool,proof,extend,fixed_bottom=False)


def _assert_original_tool_coverage(end,tool,extend):
    if not extend and not _covered_terminal(end,tool):
        raise ValueError('The finite selected replacement does not cover its complete native end cap.')


def _joined_both_ends(result,upper,lower,proof):
    u=[f for f in result.faces() if _covered_terminal(f,upper)]
    l=[f for f in result.faces() if _covered_terminal(f,lower)]
    if (len(u)!=1 or len(l)!=1 or u[0].is_same(l[0]) or len(result.faces())!=len(proof.faces)
            or len(result.shells())!=1 or not result.is_valid):
        raise ValueError('Both reviewed native cap interfaces must survive on one valid solid.')
    upper_face,lower_face=u[0],l[0]
    walls=[f for f in result.faces() if not (f.is_same(upper_face) or f.is_same(lower_face))]
    if any(not all(any(a.is_same(b) for a in wall.edges() for b in cap.edges())
                   for cap in (upper_face,lower_face)) for wall in walls):
        raise ValueError('Both caps must retain every original prismatic side wall and bore.')
    return upper_face,lower_face


def replace_mixed_prismatic_caps(body,jobs):
    """Replace both opposite ends with analytic or spline targets atomically."""
    if len(jobs)!=2 or any(type(extend) is not bool for _,_,extend,_ in jobs):
        raise ValueError('Choose exactly two complete prismatic end replacements.')
    (top,upper,extend_top,mode_top),(bottom,lower,extend_bottom,mode_bottom)=jobs
    for target,mode in ((upper,mode_top),(lower,mode_bottom)):
        if not (mode=='round' and isinstance(target,cad.Face) and target.geom_type in ROUND_SUPPORT_TYPES
                or mode=='spline' and spline_iso_target(target)):
            raise ValueError('Choose supported native analytic or spline targets for both caps.')
    try:
        proof=_stock_profile(body,top)
        base=proof.caps[0]
        if (bottom.geom_type!=cad.GeomType.PLANE or not any(bottom.is_same(f) for f in body.faces())
                or bottom.normal_at().dot(base.normal_at())<1.-1.e-9 or not _area_and_topology(bottom,base,proof.tolerance)):
            raise ValueError('Both reviewed sources must be opposite complete prismatic end caps.')
        upper_tool,upper_low,upper_high=_trim_target(mode_top,upper,proof,extend_top)
        lower_tool,lower_low,lower_high=_trim_target(mode_bottom,lower,proof,extend_bottom,lower=True)
        if lower_high>=upper_low-proof.tolerance:
            raise ValueError('The reviewed end supports do not certify positive thickness everywhere.')
        margin=max(1.,.05*(upper_high-lower_low))
        seed=base.moved(cad.Location(proof.normal*(lower_low-margin)))
        blank=cad.Solid.extrude(seed,proof.normal*(upper_high-lower_low+2.*margin))
        if not blank.is_valid or len(blank.faces())!=len(proof.faces):
            raise ValueError('Could not retain the unchanged native walls between both ends.')
        front,_=_native_analytic_partition(blank,upper_tool,proof,original_cap=seed)
        pieces=_split_verified_native(front,lower_tool)
        keep=[solid for solid in pieces if any(_covered_terminal(f,upper_tool) for f in solid.faces())]
        if len(keep)!=1:
            raise ValueError('The reviewed pair of replacements did not preserve one central solid.')
        result,=keep
        top_face,bottom_face=_joined_both_ends(result,upper_tool,lower_tool,proof)
        _assert_original_tool_coverage(top_face,upper,extend_top)
        _assert_original_tool_coverage(bottom_face,lower,extend_bottom)
        return result
    except Standard_Failure as error:
        raise ValueError('Could not verify both exact reviewed prismatic caps together.') from error
