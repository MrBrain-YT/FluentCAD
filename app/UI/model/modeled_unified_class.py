"""Explicit ideal modeled pitch target from the historical NBS Circular 479.

This is geometry against a selected reference interval, not a current
ASME/ISO manufacturing/gage certification. The legacy tables apply at
nominal diameter engagement. The length of a modeled threaded zone is not
an assertion about the installed engagement or the manufactured thread.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepIntCurveSurface import BRepIntCurveSurface_Inter
from OCP.TopAbs import TopAbs_IN,TopAbs_OUT
from OCP.gp import gp_Dir,gp_Lin,gp_Pnt

from UI.model.thread_library import UNIFIED_THREADS
from UI.model.unified_class_reference import CIRCULAR_479_URL
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class

MODELED_UNIFIED_CLASS='legacy_unified_modeled_profile'
NBS_PITCH_MIDPOINT='nbs_circular_479_pitch_midpoint'
MODELED_UNIFIED_CLASS_ARCHIVE=908
_MAX_TURNS=40
_MIN_TURNS=4
_UNAVAILABLE='A modeled historical class requires a reviewed NBS size, class, and complete cylinder.'
_PROOF_FAILED='The modeled thread failed its native axial pitch and flank geometry review.'
# NBS Circular 479 (1949), Tables 4 and 6, printed pages 22 and 26.
# Actual external maximum minor diameters [in], classes 1A/2A then 3A.
# Do not infer the maximum root for sizes from a different publication.
_ROOT_MAX={
    '1/4-20 UNC':(.1876,.1887),
    '5/16-18 UNC':(.2431,.2443),
    '3/8-16 UNC':(.2970,.2983),
    '7/16-14 UNC':(.3485,.3499),
    '9/16-12 UNC':(.4587,.4603),
    '5/8-11 UNC':(.5119,.5135),
    '3/4-10 UNC':(.6255,.6273),
    '7/8-9 UNC':(.7368,.7387),
    '1/4-28 UNF':(.2052,.2062),
    '5/16-24 UNF':(.2603,.2614),
    '3/8-24 UNF':(.3228,.3239),
    '7/16-20 UNF':(.3749,.3762),
    '1/2-20 UNF':(.4374,.4387),
    '9/16-18 UNF':(.4929,.4943),
    '5/8-18 UNF':(.5554,.5568),
    '3/4-16 UNF':(.6718,.6733),
    '7/8-14 UNF':(.7858,.7874),
}


@dataclass(frozen=True)
class ModeledClassProfile:
    designation:str
    tolerance:str
    internal:bool
    pitch:float
    crest_minimum:float
    crest_maximum:float
    pitch_minimum:float
    pitch_maximum:float
    target_pitch:float
    root_minimum:float
    root_maximum:float
    target_root:float
    stock:float
    crest_half:float
    root_half:float


def modeled_class_available(designation,tolerance,internal):
    if not isinstance(designation,str) or designation not in _ROOT_MAX or type(internal) is not bool:
        return False
    return tolerance in (('1B','2B','3B') if internal else ('1A','2A','3A'))


def modeled_class_profile(designation,tolerance,internal,stock):
    if (type(internal) is not bool or not modeled_class_available(designation,tolerance,internal)
            or type(stock) not in (int,float) or not math.isfinite(stock) or stock<=0.):
        raise ValueError(_UNAVAILABLE)
    preset=UNIFIED_THREADS[designation];pitch=preset.pitch
    record=unified_internal_class(designation,tolerance) if internal else unified_external_class(designation,tolerance)
    if record.reference.url!=CIRCULAR_479_URL or not record.reference.nominal_engagement:
        raise ValueError(_UNAVAILABLE)
    low,high=record.pitch_minimum,record.pitch_maximum
    target=(low+high)*.5
    # Circular 479 Table 4 note 2 and Table 5 note 2 specify tool-form
    # limits on the root. The ideal flat-bottom design is centered at the
    # chosen pitch diameter and is not an inferred rounded-tool profile.
    if internal:
        crest_low,crest_high=record.minor_minimum,record.minor_maximum
        root_low,root_high=preset.diameter,high+.7939*pitch
        root=target+.6495*pitch
    else:
        crest_low,crest_high=record.major_minimum,record.major_maximum
        root_low,root_high=low-.6495*pitch,_ROOT_MAX[designation][tolerance=='3A']*25.4
        root=target-.6495*pitch
    if not crest_low-1.e-6<=stock<=crest_high+1.e-6:
        raise ValueError('The selected cylinder is outside the historical class crest limits.')
    if not root_low<root<root_high or min(root,target,stock)<=0:
        raise ValueError(_UNAVAILABLE)
    if not (stock<target<root if internal else root<target<stock):
        raise ValueError(_UNAVAILABLE)
    # A true 60-degree axial groove has half-width P/4 at the pitch
    # radius. Its flanks are not derived from stock or root depth alone.
    crest_half=pitch/4+abs(stock-target)/(2*math.sqrt(3))
    root_half=pitch/4-abs(root-target)/(2*math.sqrt(3))
    if not 1.e-5<root_half<crest_half<pitch/2-1.e-5:
        raise ValueError('The class target does not fit a non-overlapping axial thread profile.')
    return ModeledClassProfile(designation,tolerance,internal,pitch,crest_low,crest_high,low,high,target,
                               root_low,root_high,root,stock,crest_half,root_half)


def validate_modeled_class_recipe(parameters):
    """Absence preserves old basic and cosmetic histories exactly."""
    if MODELED_UNIFIED_CLASS not in parameters:return False
    if (parameters[MODELED_UNIFIED_CLASS]!=NBS_PITCH_MIDPOINT or parameters.get('modeled') is not True
            or parameters.get('thread_standard')!='unified_inch'
            or parameters.get('thread_face_set') or not isinstance(parameters.get('designation'),str)
            or parameters['designation'] not in _ROOT_MAX
            or parameters.get('tolerance') not in ('1A','2A','3A','1B','2B','3B')):
        raise ValueError(_UNAVAILABLE)
    return True


def axial_material_intervals(shape,frame,radius,angle,lo,hi):
    """Classify actual native BRep line intervals, never a tessellated trace."""
    if len(shape.solids())!=1 or not 0<radius or not lo<hi:
        raise ValueError(_PROOF_FAILED)
    solid=shape.solids()[0]
    radial=frame.x_dir*math.cos(angle)+frame.y_dir*math.sin(angle)
    point=frame.origin+radial*radius
    inter=BRepIntCurveSurface_Inter()
    inter.Init(solid.wrapped,gp_Lin(gp_Pnt(*point),gp_Dir(*frame.z_dir)),2.e-7)
    values=[lo,hi]
    while inter.More():
        station=inter.W()
        if not math.isfinite(station):
            raise ValueError(_PROOF_FAILED)
        if lo+1.e-6<station<hi-1.e-6:values.append(station)
        if len(values)>4*_MAX_TURNS+32:raise ValueError(_PROOF_FAILED)
        inter.Next()
    positions=[]
    for station in sorted(values):
        if not positions or station-positions[-1]>1.e-6:positions.append(station)
    classifier=BRepClass3d_SolidClassifier(solid.wrapped)
    rows=[]
    for a,b in zip(positions,positions[1:]):
        middle=point+frame.z_dir*((a+b)/2)
        classifier.Perform(gp_Pnt(*middle),2.e-7)
        state=classifier.State()
        if state==TopAbs_IN:
            if rows and abs(rows[-1][1]-a)<1.e-6:rows[-1]=(rows[-1][0],b)
            else:rows.append((a,b))
        elif state!=TopAbs_OUT:
            raise ValueError(_PROOF_FAILED)
    return tuple(rows)


def _cycles(rows,lo,hi,expected,pitch,tol):
    full=tuple((a,b) for a,b in rows if a>lo+tol and b<hi-tol)
    if (len(full)<2 or any(abs(b-a-expected)>tol for a,b in full)
            or any(abs(c-a-pitch)>tol for (a,b),(c,d) in zip(full,full[1:]))):
        raise ValueError(_PROOF_FAILED)
    # Partial cycles at the actual inspection interval ends may be short,
    # but must not be larger than any complete thread crest.
    if any(b-a>expected+tol for a,b in rows):
        raise ValueError(_PROOF_FAILED)
    return full


def verify_modeled_class(shape,profile,frame,length,left):
    """Check actual sampled native axial widths, pitch, hand, and root sides.

    This proves the modeled fixture's ideal reference target at independent
    sections; it is deliberately not a functional gage or production fit
    certificate. Angular phase itself is free.
    """
    p=profile.pitch;rp=profile.target_pitch/2;root=profile.target_root/2;crest=profile.stock/2
    tol=max(4.e-5,p*1.e-4)
    if 2*tol*math.sqrt(3)>=profile.pitch_maximum-profile.pitch_minimum:
        raise ValueError(_PROOF_FAILED)
    lo,hi=.35*p,length-.35*p
    sign=1 if profile.internal else -1
    angles=(.19,.96)
    sections=[]
    for angle in angles:
        rows=axial_material_intervals(shape,frame,rp,angle,lo,hi)
        full=_cycles(rows,lo,hi,p/2,p,tol)
        # Convert the observed material width at target into its implied
        # 60-degree pitch-diameter witness. Never trust parameters alone.
        for a,b in full:
            inferred=profile.target_pitch-sign*math.sqrt(3)*((b-a)-p/2)
            if not profile.pitch_minimum<inferred<profile.pitch_maximum:
                raise ValueError(_PROOF_FAILED)
        sections.append(full)
    a=sections[0][0];b=sections[1][0]
    delta=((sum(b)-sum(a))/2-(-1 if left else 1)*p*(angles[1]-angles[0])/math.tau)
    if abs(delta-round(delta/p)*p)>2*tol:
        raise ValueError(_PROOF_FAILED)
    shift=min(.03,p*.04,abs(crest-rp)/3,abs(root-rp)/3)
    _cycles(axial_material_intervals(shape,frame,rp+shift,angles[1],lo,hi),
            lo,hi,p/2+sign*2*shift/math.sqrt(3),p,tol)
    # For both sides of the designed root, independently verify material
    # on the deeper side and true removed groove on the shallower side.
    epsilon=min(.005,p*.008,(profile.target_root-profile.root_minimum)/4,
                (profile.root_maximum-profile.target_root)/4)
    if epsilon<=3*tol:
        raise ValueError(_PROOF_FAILED)
    full=axial_material_intervals(shape,frame,root+sign*epsilon,angles[1],lo,hi)
    if len(full)!=1 or abs(full[0][0]-lo)>tol or abs(full[0][1]-hi)>tol:
        raise ValueError(_PROOF_FAILED)
    half=profile.root_half+epsilon/math.sqrt(3)
    _cycles(axial_material_intervals(shape,frame,root-sign*epsilon,angles[1],lo,hi),
            lo,hi,p-2*half,p,tol)
    # The cylinder on the void side of the original crest must not
    # contain material. The material-side crest also has periodic lobes,
    # confirmed using a line sufficiently clear of the trimmed surface.
    ep=min(.005,p*.008)
    if axial_material_intervals(shape,frame,crest-sign*ep,angles[1],lo,hi):
        raise ValueError(_PROOF_FAILED)
    _cycles(axial_material_intervals(shape,frame,crest+sign*ep,angles[1],lo,hi),
            lo,hi,p-2*(profile.crest_half-ep/math.sqrt(3)),p,tol)


def cut_modeled_class(shape,face,offset,length,left,*,designation,tolerance,reverse=False,
                      station_start=None,station_end=None):
    """Produce a separate one-body helix cut, re-proving the actual result."""
    from UI.model.solid_details import thread_span, _solid_result
    from UI.model.thread_face_sets import complete_thread_cylinder

    if not complete_thread_cylinder(face) or len(shape.solids())!=1:
        raise ValueError(_UNAVAILABLE)
    axis,start,radius,_,internal,pitch,_,length=thread_span(
        face,None,None,offset,length,designation=designation,tolerance=tolerance,
        reverse=reverse,standard='unified_inch',station_start=station_start,station_end=station_end,cosmetic=True)
    spec=modeled_class_profile(designation,tolerance,internal,2*radius)
    if not _MIN_TURNS-1.e-8<=length/pitch<=_MAX_TURNS+1.e-8:
        raise ValueError('A verified historical modeled class requires between 4 and 40 complete turns.')
    depth=abs(spec.target_root-spec.stock)/2
    allowance=min(depth/5,pitch/20)
    opening=spec.crest_half+allowance/math.sqrt(3)
    # Outside the crest the sweep may overlap in empty space. Avoid
    # self-contact even in the native cutter, not only its final Boolean.
    if opening>=pitch/2-1.e-6:
        allowance=(pitch/2-spec.crest_half)*math.sqrt(3)/2
        opening=spec.crest_half+allowance/math.sqrt(3)
    if allowance<=1.e-6:raise ValueError(_UNAVAILABLE)
    origin=start-axis.direction*(pitch/2)
    spine=cad.Helix(pitch,length+pitch,radius,center=origin,direction=axis.direction,lefthand=left)
    point=spine.position_at(0)
    radial=(point-origin).normalized()*(1 if internal else -1)
    corners=(point-radial*allowance-axis.direction*opening,
             point+radial*depth-axis.direction*spec.root_half,
             point+radial*depth+axis.direction*spec.root_half,
             point-radial*allowance+axis.direction*opening)
    profile=cad.Face(cad.Wire.make_polygon(corners))
    frame=cad.Plane(start,z_dir=axis.direction)
    clip=cad.Solid.make_cylinder(radius+depth+allowance,length,frame)
    cutter=cad.sweep(profile,path=spine,is_frenet=True)
    for phase in ((77.,0.,137.) if internal else (0.,77.,137.)):
        try:
            branch=cutter.rotate(axis,phase) if phase else cutter
            tool=_solid_result(branch.intersect(clip))
            if tool is None or not tool.solids():continue
            result=_solid_result(shape.cut(tool))
            if (result is None or len(result.solids())!=1 or not result.is_valid
                    or shape.volume-result.volume<=max(1.e-8,shape.volume*1.e-10)):
                continue
            verify_modeled_class(result,spec,frame,length,left)
            return result
        except (ValueError,RuntimeError):
            continue
    raise ValueError(_PROOF_FAILED)
