"""Replace one proven external round support without changing its end planes."""

from dataclasses import replace
import math

import build123d as cad
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt

from UI.model.round_surface_support import ROUND_SUPPORT_TYPES, band_face, round_band, support_of


def _close(a, b, tol):
    return math.isclose(a, b, rel_tol=2.e-8, abs_tol=tol)


def _cap_at(body, face, support, station):
    radius = support.radius(station)
    center = support.point(station)
    tol = support.tolerance
    if radius <= tol:
        return None  # The cone apex or a pole is a vertex, not a cap.
    candidates = []
    for patch in body.faces():
        if (patch.geom_type != cad.GeomType.PLANE or patch.inner_wires()
                or abs(patch.normal_at().dot(support.axis)) < 1. - 1.e-9
                or (patch.center(cad.CenterOf.MASS) - center).length > tol
                or not _close(patch.area, math.pi*radius**2, tol**2)):
            continue
        rims = patch.outer_wire().edges()
        if (len(rims) != 1 or not rims[0].is_closed or rims[0].geom_type != cad.GeomType.CIRCLE
                or not _close(rims[0].radius, radius, tol) or (rims[0].arc_center - center).length > tol
                or not any(rims[0].is_same(candidate) for candidate in face.edges())):
            continue
        candidates.append(patch)
    if len(candidates) != 1:
        raise ValueError('The round wall must meet its unchanged planar end in one exact circular rim.')
    return candidates[0]


def _band_volume(support, low, high):
    if support.kind != cad.GeomType.SPHERE:
        a, b = support.radius(low), support.radius(high)
        return math.pi * (high-low) * (a*a + a*b + b*b) / 3.
    r = support.base_radius
    return math.pi * (high-low) * (r*r - (high*high + high*low + low*low) / 3.)


def _prove_band(body, face, support, low, high):
    tol = support.tolerance
    if not support.full_wrap(face):
        raise ValueError('Select the full, unbroken outer round wall, not a sector or partly trimmed side.')
    if (len(body.shells()) != 1 or len([f for f in body.faces() if f.geom_type != cad.GeomType.PLANE]) != 1
            or not any(face.is_same(f) for f in body.faces())):
        raise ValueError('Replace Face requires one complete outer round wall with no unrelated features.')
    caps = [_cap_at(body, face, support, z) for z in (low, high)]
    if len(body.faces()) != 1 + sum(cap is not None for cap in caps):
        raise ValueError('Replace Face cannot remove unrelated trims, holes or additional end faces.')
    classifier = BRepClass3d_SolidClassifier(body.wrapped)
    classifier.Perform(gp_Pnt(*support.point((low+high)*.5)), tol)
    expected = _band_volume(support, low, high)
    if (classifier.State() != TopAbs_IN or expected <= tol**3
            or not _close(expected, body.volume, 1.e-7)):
        raise ValueError('The source body is not an exact filled round band.')


def _mapped_replacement(old, new, low, high, replacement, extend):
    tol = max(old.tolerance, new.tolerance)
    if old.kind == cad.GeomType.SPHERE or new.kind == cad.GeomType.SPHERE:
        if old.kind != new.kind or (old.center-new.center).length > tol:
            raise ValueError('A sphere can only be replaced by a concentric sphere.')
        if _close(old.base_radius, new.base_radius, tol):
            raise ValueError('The replacement already uses the selected sphere radius.')
        if not extend:
            complete = (new.full_wrap(replacement) and abs(new.start+new.base_radius) <= tol
                        and abs(new.end-new.base_radius) <= tol)
            if not complete:
                if new.axis.cross(old.axis).length > 1.e-9 or not new.full_wrap(replacement):
                    raise ValueError('Extend the spherical patch or choose one covering the same axial band.')
                bounds = sorted(old.station(new.point(z)) for z in (new.start, new.end))
                if bounds[0] > low+tol or bounds[1] < high-tol:
                    raise ValueError('The trimmed replacement does not cover the new spherical band.')
        # Use the old orientation. The plane of a spherical cap belongs to
        # the edited body, not to the oriented coordinate chart on the tool.
        return replace(old, base_radius=new.base_radius, start=low, end=high)

    if new.axis.cross(old.axis).length > 1.e-9 or (new.center-old.center).cross(old.axis).length > tol:
        raise ValueError('The replacement conical or cylindrical wall must use the same axis.')
    sense = new.axis.dot(old.axis)
    origin_station = new.station(old.center)
    base_radius = new.radius(origin_station)
    mapped = replace(old, kind=new.kind, base_radius=base_radius, slope=new.slope*sense,
                     start=low, end=high)
    if all(_close(old.radius(z), mapped.radius(z), tol) for z in (low, high)):
        raise ValueError('The replacement already uses this round support.')
    if not extend:
        bounds = sorted(old.station(new.point(z)) for z in (new.start, new.end))
        if not new.full_wrap(replacement) or bounds[0] > low+tol or bounds[1] < high-tol:
            raise ValueError('The trimmed replacement does not cover the new round wall; extend it or choose a larger surface.')
    return mapped


SPHERICAL_BAND_TRANSITION='spherical_band_transition'
SPHERICAL_BAND_TRANSITION_ARCHIVE=400


def spherical_band_transition(source,replacement):
    return (isinstance(source,cad.Face) and isinstance(replacement,cad.Face)
            and source.geom_type in ROUND_SUPPORT_TYPES and replacement.geom_type in ROUND_SUPPORT_TYPES
            and (source.geom_type==cad.GeomType.SPHERE)!=(replacement.geom_type==cad.GeomType.SPHERE))


def _transition_support(old,new,replacement,extend):
    """Match two fixed end planes to another full coaxial analytic wall."""
    tolerance=max(old.tolerance,new.tolerance)
    low,high=old.start,old.end
    if min(old.radius(low),old.radius(high))<=tolerance:
        raise ValueError('A mixed spherical transition requires two unchanged planar circular ends.')
    if (new.center-old.center).cross(old.axis).length>tolerance:
        raise ValueError('The replacement center must lie on the reviewed round band axis.')
    if new.kind==cad.GeomType.SPHERE:
        if not extend:
            whole=(new.full_wrap(replacement) and abs(new.start+new.base_radius)<=tolerance
                   and abs(new.end-new.base_radius)<=tolerance)
            if not whole:
                if new.axis.cross(old.axis).length>1.e-9 or not new.full_wrap(replacement):
                    raise ValueError('The finite spherical replacement does not cover the complete fixed band.')
                bounds=sorted(old.station(new.point(z)) for z in (new.start,new.end))
                if bounds[0]>low+tolerance or bounds[1]<high-tolerance:
                    raise ValueError('The finite spherical replacement does not cover the complete fixed band.')
        shift=old.station(new.center)
        low,high=low-shift,high-shift
        if low<=-new.base_radius+tolerance or high>=new.base_radius-tolerance:
            raise ValueError('A fixed end plane lies at or beyond the replacement sphere pole.')
        mapped=replace(old,kind=new.kind,center=new.center,base_radius=new.base_radius,slope=0.,start=low,end=high)
    else:
        if new.axis.cross(old.axis).length>1.e-9:
            raise ValueError('The cylindrical or conical replacement must use the reviewed band axis.')
        if not extend:
            bounds=sorted(old.station(new.point(z)) for z in (new.start,new.end))
            if not new.full_wrap(replacement) or bounds[0]>low+tolerance or bounds[1]<high-tolerance:
                raise ValueError('The finite replacement does not cover the complete fixed band.')
        base=new.radius(new.station(old.center))
        mapped=replace(old,kind=new.kind,base_radius=base,slope=new.slope*new.axis.dot(old.axis),start=low,end=high)
    if min(mapped.radius(low),mapped.radius(high))<=tolerance:
        raise ValueError('The replacement would collapse an original circular end.')
    return mapped,low,high


def replace_round_band(body, source_face, replacement, *, extend=False,transition=False):
    """Replace a cylinder/cone/frustum or a sphere/one spherical band.

    Cylinders and cones may replace each other. Only one reviewed wall per
    body is accepted; no internal bores or incidental neighbors are removed.
    """
    if (type(extend) is not bool or type(transition) is not bool or not body.is_valid or source_face.geom_type not in ROUND_SUPPORT_TYPES
            or not isinstance(replacement, cad.Face) or replacement.geom_type not in ROUND_SUPPORT_TYPES):
        raise ValueError('Choose two supported solid or native analytic round faces.')
    try:
        old, new = support_of(source_face), support_of(replacement)
        low, high = old.start, old.end
        _prove_band(body, source_face, old, low, high)
        if transition:
            if not spherical_band_transition(source_face,replacement):
                raise ValueError('The reviewed spherical band and replacement types changed.')
            mapped,a,b=_transition_support(old,new,replacement,extend)
            result=round_band(mapped,a,b)
            _prove_band(result,band_face(result,mapped.kind),replace(mapped,restored_sweep=math.tau),a,b)
            return result
        whole_sphere = (old.kind == cad.GeomType.SPHERE and len(body.faces()) == 1
                        and abs(low+old.base_radius) <= old.tolerance and abs(high-old.base_radius) <= old.tolerance)
        if whole_sphere:
            low, high = -new.base_radius, new.base_radius
        mapped = _mapped_replacement(old, new, low, high, replacement, extend)
        if mapped.kind != cad.GeomType.SPHERE:
            for z in (low, high):
                if (old.radius(z) > old.tolerance) != (mapped.radius(z) > max(old.tolerance, new.tolerance)):
                    raise ValueError('The replacement must preserve each planar end or cone apex.')
        elif not whole_sphere:
            for z in (low, high):
                if (old.radius(z) > old.tolerance) != (mapped.radius(z) > max(old.tolerance, new.tolerance)):
                    raise ValueError('The replacement must preserve each planar spherical end.')
        result = round_band(mapped, low, high)
        face = band_face(result, mapped.kind)
        verified = replace(mapped, restored_sweep=math.tau)
        _prove_band(result, face, verified, low, high)
        return result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not rebuild the exact reviewed round support.') from exc
