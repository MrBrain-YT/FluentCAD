"""Bounded nominal modeled NPT geometry for a complete simple or countersunk tapered bore.

This is geometry, not an ASME gauge or manufacturing-fit certification.
The native conical helix has the basic axial pitch and 1:16 diameter
taper. The trapezoidal helical groove uses a bounded nominal flank and
root. Native boolean, axial and handedness witnesses prevent accepting
a smooth enlarged bore or a wrong helical branch as a modeled thread.
"""
import math

import build123d as cad

from UI.model.solid_operations import _solid_result
from UI.model.taper_pipe_threads import taper_thread_tool,tapered_tap_lengths,countersink_taper_depth

MODELED_TAPER_TAP='modeled_taper'
MODELED_TAPER_TAP_ARCHIVE=369
MODELED_TAPER_SINK_ARCHIVE=373
MAX_MODELED_TURNS=12
_TOL=1.e-7


def _axial_radial(point,plane):
    delta=point-plane.origin
    z=delta.dot(plane.z_dir)
    return z,(delta-plane.z_dir*z).length


def _helix(thread,plane,length,left):
    pitch=thread.pitch
    angle=-math.degrees(math.atan(1./32.))
    # OCCT's cone V parameter lies along the generator, not the axis.
    # Compensate the generator-space pitch to retain true axial pitch.
    origin=plane.origin-plane.z_dir*pitch
    path=cad.Helix(pitch/math.cos(math.radians(angle)),length+2.*pitch,
                   thread.minor_radius(-pitch),center=origin,direction=plane.z_dir,
                   cone_angle=angle,lefthand=left)
    if not path.is_valid or path.length<=_TOL:
        raise ValueError('Could not construct a valid nominal tapered thread helix.')
    radial=(path.position_at(0.)-origin).normalized()
    first=path.position_at(0.)
    last=path.position_at(1.)
    a,r0=_axial_radial(first,plane)
    b,r1=_axial_radial(last,plane)
    for actual,expected in ((a,-pitch),(b,length+pitch),
                            (r0,thread.minor_radius(-pitch)),(r1,thread.minor_radius(length+pitch))):
        if abs(actual-expected)>1.e-6:
            raise ValueError('The native tapered helix changed the axial pitch or taper.')
    return path,radial


def _groove(thread,plane,length,left,start=0.):
    path,radial=_helix(thread,plane,length,left)
    p=thread.pitch
    depth=thread.basic_thread_depth
    # Keep a short inward extension beneath the nominal minor envelope
    # to guarantee a positive overlap, without widening the flank.
    root=.018*p
    opening=root+depth/math.sqrt(3.)
    allowance=.15*p
    if opening>=.5*p:
        raise ValueError('The nominal taper thread groove would overlap the adjacent turn.')
    point=path.position_at(0.)
    local=((-allowance,-opening),(0.,-opening),(depth,-root),(depth,root),(0.,opening),(-allowance,opening))
    corners=[point+radial*r+plane.z_dir*z for r,z in local]
    section=cad.Face(cad.Wire.make_polygon(corners))
    try:
        swept=cad.sweep(section,path=path,is_frenet=True)
        if not swept.is_valid or len(swept.solids())!=1:
            raise ValueError('The nominal tapered thread sweep self-intersects.')
        # Clip axially without using a coincident conical outer surface:
        # kernel coincident-face ambiguity can replace a groove with a
        # complete frustum. Angular witnesses below refuse that result.
        clip_plane=cad.Plane(plane.origin+plane.z_dir*start,x_dir=plane.x_dir,z_dir=plane.z_dir)
        axial_limit=cad.Solid.make_cylinder(thread.minor_radius()+depth+p,length-start,clip_plane)
        clipped=_solid_result(swept.intersect(axial_limit))
        if (clipped is None or not clipped.is_valid or len(clipped.solids())!=1
                or not _TOL<clipped.volume<swept.volume-_TOL):
            raise ValueError('Could not clip the nominal tapered thread to its finite length.')
    except RuntimeError as exc:
        raise ValueError('Could not construct the nominal tapered thread groove.') from exc
    return clipped,radial


def _inside(tool,plane,z,theta,radius,radial):
    tangent=plane.z_dir.cross(radial).normalized()
    point=plane.origin+plane.z_dir*z+radius*(radial*math.cos(theta)+tangent*math.sin(theta))
    return tool.is_inside(point,tolerance=1.e-7)


def _helical_witnesses(tool,thread,plane,length,left,radial,phase,start=0.):
    p=thread.pitch
    depth=thread.basic_thread_depth
    sign=-1. if left else 1.
    # Review multiple angular witnesses on each full turn, including
    # contrasting material at the opposite phase. A straight or enlarged
    # tapered bore cannot pass. The taper, length, handedness and actual
    # intervening crest are verified independently of displayed triangles.
    count=max(4,math.ceil((length-start)/p)*2)
    for i in range(count):
        z=start+(length-start)*(i+.35)/count
        expected=math.radians(phase)+sign*math.tau*(z+p)/p
        r=thread.minor_radius(z)+.45*depth
        if not _inside(tool,plane,z,expected,r,radial):
            return False
        if _inside(tool,plane,z,expected+math.pi,r,radial):
            return False
        if _inside(tool,plane,z,expected,thread.minor_radius(z)+depth+.08*p,radial):
            return False
    return True


def modeled_taper_thread_tool(thread,plane,depth,length=None,*,left=False,head_diameter=0.,head_angle=None):
    # Construct and certify in the canonical local spindle plane. A rigid
    # native placement then avoids unstable booleans on the conical seam
    # in arbitrary world orientations.
    tool=_modeled_taper_local(thread,cad.Plane.XY,depth,length,left=left,
                              head_diameter=head_diameter,head_angle=head_angle)
    placed=plane.from_local_coords(tool)
    if not placed.is_valid or not math.isclose(placed.volume,tool.volume,rel_tol=1.e-7,abs_tol=1.e-7):
        raise ValueError('The modeled taper thread could not retain its geometry under placement.')
    return placed


def _modeled_taper_local(thread,plane,depth,length=None,*,left=False,head_diameter=0.,head_angle=None):
    depth,length=tapered_tap_lengths(thread,depth,length)
    if type(left) is not bool or length/thread.pitch>MAX_MODELED_TURNS+1.e-8:
        raise ValueError(f'Modeled NPT supports 2 to {MAX_MODELED_TURNS} turns.')
    start = 0. if head_angle is None else countersink_taper_depth(thread,length,head_diameter,head_angle)
    if length-start < 2.*thread.pitch-1.e-8:
        raise ValueError('Modeled NPT countersink must leave at least two full turns below its head.')
    base=taper_thread_tool(thread,plane,depth,length,head_diameter=head_diameter,head_angle=head_angle)
    groove,radial=_groove(thread,plane,length,left,start)
    error=None
    for phase in (77.,137.,0.,23.):
        try:
            branch=groove.rotate(cad.Axis(plane.origin,plane.z_dir),phase) if phase else groove
            shared=_solid_result(base.intersect(branch))
            if shared is None or not _TOL<shared.volume<branch.volume-_TOL:
                continue
            result=_solid_result(base.fuse(branch))
            expected=base.volume+branch.volume-shared.volume
            if (result is None or not result.is_valid or len(result.solids())!=1
                    or not math.isclose(result.volume,expected,rel_tol=2.e-5,abs_tol=1.e-4)
                    or result.volume<=base.volume+_TOL):
                continue
            solid=result.solids()[0]
            if not _helical_witnesses(solid,thread,plane,length,left,radial,phase,start):
                continue
            if start>0.:
                valid_head=True
                for fraction in (.15,.45,.8):
                    z=start*fraction
                    r=head_diameter/2.-z*math.tan(math.radians(head_angle/2.))
                    for theta in (0.,math.pi/2.,math.pi,3.*math.pi/2.):
                        if (not _inside(solid,plane,z,theta,r-.001,radial)
                                or _inside(solid,plane,z,theta,r+.001,radial)):
                            valid_head=False
                            break
                if not valid_head:
                    continue
            # At the pilot beyond the thread, the major radius must not
            # extend the tapered groove. A finite native solid check.
            if depth-length>1.e-5:
                z=(depth+length)*.5
                if _inside(solid,plane,z,0.,thread.minor_radius(length)+.1*thread.pitch,radial):
                    continue
            return solid
        except (ValueError,RuntimeError) as exc:
            error=exc
    raise ValueError('Could not verify the nominal modeled tapered thread; shorten the length or use cosmetic NPT.') from error


def review_modeled_taper_tools(shape,tools,scope=None):
    """Review full coverage by precisely one chosen solid per modeled bore."""
    bodies=tuple(shape.solids())
    eligible=set(range(len(bodies))) if scope is None else set(scope)
    for i,tool in enumerate(tools):
        if any(tool.distance_to(previous)<=_TOL for previous in tools[:i]):
            raise ValueError('Modeled taper holes must be separate, non-touching tools.')
        owners=[]
        for j,body in enumerate(bodies):
            if j not in eligible:
                continue
            overlap=_solid_result(body.intersect(tool))
            volume=0. if overlap is None else sum(solid.volume for solid in overlap.solids())
            if volume>_TOL:
                owners.append((j,volume))
        if len(owners)!=1 or not math.isclose(owners[0][1],tool.volume,rel_tol=2.e-5,abs_tol=1.e-4):
            raise ValueError('A modeled taper hole needs one completely covered solid bore in the reviewed stock.')
    return True
