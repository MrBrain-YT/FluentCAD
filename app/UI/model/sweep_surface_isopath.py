"""Associative exact parametric Sweep paths on named independent curved faces."""
import math

import build123d as cad
from OCP.Precision import Precision
from OCP.Standard import Standard_Failure

from UI.model.spline_isocurve_trim import _IsoLine, _make_segment, _periodic_intervals
from UI.model.sweep_interior_guide import INTERIOR_GUIDE, _surface_review
from UI.model.sweep_surface_guide import is_independent_guide, validate_independent_guide
from UI.model.sweep_model_rail import MODEL_GUIDE_RAIL

ISO_GUIDE_PATH = 'sweep_surface_iso_path'
ISO_GUIDE_PATH_ARCHIVE = 382
ISO_PATH_FIELDS = ('constant', 'start', 'end')
MIN_PARAMETER_SPAN = 1.e-6


def _valid_expression(value):
    return ((type(value) in (float,int) and math.isfinite(value))
            or (isinstance(value,str) and 1 <= len(value.strip()) <= 1024))


def validate_iso_guide_path(args):
    if ISO_GUIDE_PATH not in args:
        return None
    ref = validate_independent_guide(args)
    record = args[ISO_GUIDE_PATH]
    if (ref is None or ref['geometry']=='PLANE' or args.get(INTERIOR_GUIDE) is not True
            or not isinstance(record,dict) or set(record)!=set(ISO_PATH_FIELDS)|{'family'}
            or record.get('family') not in ('u','v')
            or any(not _valid_expression(record.get(field)) for field in ISO_PATH_FIELDS)
            or args.get('path') or args.get('solid_path') or args.get('guide')
            or MODEL_GUIDE_RAIL in args):
        raise ValueError('Choose an exact interior independent surface isocurve instead of another path or rail.')
    return record


def iso_guide_path_archive_used(manifest):
    from UI.model.snapshot import _feature_records

    found=False
    for args in _feature_records(manifest,'sweep'):
        if validate_iso_guide_path(args) is not None:
            found=True
    return found


def isopath_available(selection):
    if not is_independent_guide(selection):
        return False
    return selection.get('reference',{}).get('geometry') in (
        'CYLINDER','CONE','BEZIER','BSPLINE','EXTRUSION','REVOLUTION','SPHERE','TORUS')


def _normalized_values(record,number):
    try:
        constant,start,end=(number(record[field]) for field in ISO_PATH_FIELDS)
    except (ValueError,TypeError,KeyError,OverflowError) as exc:
        raise ValueError('Invalid native path station expression.') from exc
    if (not all(type(t) in (float,int) and math.isfinite(t) for t in (constant,start,end))
            or not MIN_PARAMETER_SPAN < constant < 1.-MIN_PARAMETER_SPAN
            or not 0.<=start<=1. or not 0.<=end<=1.
            or abs(end-start)<=MIN_PARAMETER_SPAN):
        raise ValueError('Use an interior constant between 0 and 1 and distinct path ends within 0 to 1.')
    return constant,start,end


def native_isopath(face,record,number):
    """Build exactly one requested finite subarc, not a sampled approximation.

    Fractions address the native UV domain. Start > end gives the reverse
    sense; no implicit periodic wrap or choosing a different trimmed segment.
    A cutout or singularity in the requested interval is an error.
    """
    constant,start,end=_normalized_values(record,number)
    if record.get('family') not in ('u','v'):
        raise ValueError('Choose the native U or V constant family.')
    try:
        adaptor,surface,bounds,periods,trims=_surface_review(face)
        axis=0 if record['family']=='u' else 1
        fixed_low,fixed_high=bounds[axis]
        low,high=bounds[1-axis]
        fixed=fixed_low+(fixed_high-fixed_low)*constant
        a,b=sorted((low+(high-low)*start,low+(high-low)*end))
        resolution=min(adaptor.UResolution(2.e-7),adaptor.VResolution(2.e-7))
        tolerance=max(Precision.PConfusion_s(),min(resolution,max(high-low,fixed_high-fixed_low)*1.e-8))
        if min(fixed-fixed_low,fixed_high-fixed)<=4.*tolerance or b-a<=8.*tolerance:
            raise ValueError('The selected native path station or span is too close to a trim boundary.')
        line=_IsoLine(axis,fixed,low,high,tolerance)
        intervals=_periodic_intervals(face,line,trims,periods[1-axis])
        offsets=(0.,) if periods[1-axis] is None else (-periods[1-axis],0.,periods[1-axis])
        matches=[(a+shift,b+shift) for shift in offsets
                 for x,y in intervals
                 if x-tolerance<=a+shift<b+shift<=y+tolerance]
        if len(matches)!=1:
            raise ValueError('The exact requested path crosses a trim hole or leaves one continuous native guide interval.')
        q,r=matches[0]
        curve=surface.UIso(fixed) if axis==0 else surface.VIso(fixed)
        edge=_make_segment(adaptor,line,curve,q,r)
        if edge.is_closed:
            raise ValueError('A closed native isocurve is not an open Sweep path. Reduce its parameter interval.')
        return edge if start<end else edge.reversed()
    except Standard_Failure as exc:
        raise ValueError('Could not construct an exact native surface isocurve path.') from exc


def guide_path_for_section(face,record,number,profile):
    edge=native_isopath(face,record,number)
    start=edge.position_at(0.)
    normal=profile.normal_at()
    if (abs((start-profile.center()).dot(normal))>1.e-6
            or abs(edge.tangent_at(0.).dot(normal))<=1.e-6):
        raise ValueError('The authored isocurve start must lie on the section plane and leave it at that point.')
    return [edge]
