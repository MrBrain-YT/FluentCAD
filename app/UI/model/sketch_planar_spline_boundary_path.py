"""Exact nearest image of a finite exterior line on one native Bezier trim.

For projected source A+tD and rational boundary R(u)=A+H(u)/W(u),
the stationary condition is N(u)-t M(u)=0. Here N=H·G,
M=W(D·G), G=H'W-HW'. Certifying M>0 and (N/M)'>0 on the
*whole* finite boundary establishes a unique monotonically advancing
minimum for all points between the two independently reviewed end feet.
A conservative separation from every other trim excludes competing feet.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_OUT

from UI.model.curve_spans import curve_fraction_at_point,curve_interval
from UI.model.native_section_owner_references import donor_index,pin_edge,prove_native_endpoint,reference_kind
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_planar_native_closest import closest_native_planar_point
from UI.model.sketch_planar_native_ray import native_planar_ray_domain
from UI.model.sketch_spline_elliptic_closest import _strictly_positive
from UI.model.sketch_spline_polygon_closest import _derivative,_rational_derivative
from UI.model.variable_ring_loft import bernstein_product


PLANAR_SPLINE_BOUNDARY_WITNESS='planar_spline_boundary_witness'
PLANAR_SPLINE_BOUNDARY_ARCHIVE=883
PLANAR_SPLINE_BOUNDARY_PIPE_ARCHIVE=884
_WITNESS=2.e-6
_UNCERTAIN='Could not certify one continuous nearest path along the original planar spline boundary.'
_MAX_DEGREE=9


@dataclass(frozen=True)
class NativeSplineBoundaryPath:
    donor: cad.Edge
    edge: cad.Edge


def _positive(values,terms):
    # Bound floating-point cancellation against the actual polynomial
    # terms before subdivision, rather than estimating from a few samples.
    margin=512.*np.finfo(float).eps*max(1.,float(np.max(np.abs(terms))))
    try:
        _strictly_positive(values,margin,_UNCERTAIN)
    except ValueError as error:
        raise ValueError(_UNCERTAIN) from error


def _span_proof(edge,start,finish,normal):
    spans=_convert_edge(edge)
    if len(spans)!=1:
        raise ValueError(_UNCERTAIN)
    span,=spans
    weights=np.asarray(span.weights,dtype=float)
    relative=np.asarray([tuple(point-start) for point in span.poles],dtype=float)
    delta=np.asarray(tuple(finish-start))
    scale=max(1.,float(np.max(np.abs(relative))),float(np.max(np.abs(delta))))
    if (len(weights)>_MAX_DEGREE+1 or not np.isfinite(relative).all()
            or np.min(weights)<1.e-6):
        raise ValueError(_UNCERTAIN)
    homogeneous=relative/scale*weights[:,None]
    direction=delta/scale
    speed=np.asarray([_rational_derivative(axis,weights) for axis in homogeneous.T])
    numerator_terms=np.asarray([bernstein_product(axis,velocity) for axis,velocity in zip(
                                homogeneous.T,speed,strict=True)])
    numerator=numerator_terms.sum(axis=0)
    denominator=np.asarray(bernstein_product(weights,direction@speed))
    _positive(denominator,denominator)
    first=np.asarray(bernstein_product(_derivative(numerator),denominator))
    second=np.asarray(bernstein_product(numerator,_derivative(denominator)))
    _positive(first-second,np.abs(first)+np.abs(second))
    # Bound the entire native span away from the infinite source line.
    # This proves no material boundary crossing at any source station.
    side=np.asarray(tuple(normal.cross((finish-start).normalized())))
    height=homogeneous@side
    sign=1. if height[0]>0. else -1.
    _positive(sign*height,height)


def _other_edge_lower_bound(edge,frame,start,finish):
    local=edge.moved(frame.location.inverse())
    box=local.bounding_box(optimal=False)
    a,b=frame.to_local_coords(start),frame.to_local_coords(finish)
    if not all(math.isfinite(value) for value in (*box.min,*box.max,*a,*b)):
        raise ValueError(_UNCERTAIN)
    # OCCT's non-optimal bounding box includes the native curve control
    # envelope, so separation between these boxes is a lower bound.
    delta=[max(0.,lo-max(p,q),min(p,q)-hi) for lo,hi,p,q in zip(
              box.min,box.max,a,b,strict=True)]
    return math.hypot(*delta)


def closest_line_on_native_spline_boundary(source,face,*,expected_donor=None):
    if (not isinstance(source,cad.Edge) or source.geom_type!=cad.GeomType.LINE
            or not source.is_valid or source.is_closed):
        raise ValueError(_UNCERTAIN)
    region=native_planar_ray_domain(face)
    feet=[]
    planar=[]
    for t in (0.,1.):
        point=source.position_at(t)
        shadow=point-region.normal*(point-region.origin).dot(region.normal)
        if BRepClass_FaceClassifier(face.wrapped,shadow.to_pnt(),2.e-9).State()!=TopAbs_OUT:
            raise ValueError(_UNCERTAIN)
        planar.append(shadow)
        feet.append(closest_native_planar_point(point,face))
    start,finish=planar
    first,last=feet
    if (finish-start).length<=_WITNESS or (last-first).length<=_WITNESS:
        raise ValueError(_UNCERTAIN)
    bounds=tuple(face.edges())
    hits=tuple(edge for edge in bounds if edge.geom_type==cad.GeomType.BEZIER and not edge.is_closed
               and all(edge.distance_to(cad.Vertex(*foot))<=_WITNESS/2. for foot in feet))
    if len(hits)!=1:
        raise ValueError(_UNCERTAIN)
    donor,=hits
    if expected_donor is not None and not donor.is_same(expected_donor):
        raise ValueError(_UNCERTAIN)
    for foot in feet:
        prove_native_endpoint(donor,bounds,foot)
    oriented=donor if (donor.position_at(1.)-donor.position_at(0.)).dot(finish-start)>0. else donor.reversed()
    _span_proof(oriented,start,finish,region.normal)

    frame=cad.Plane(origin=start,x_dir=(finish-start).normalized(),z_dir=region.normal)
    # At any point of the source segment, either known endpoint foot is
    # a legal candidate. Each endpoint-distance maximum bounds that
    # fixed-foot distance over the entire line by convexity.
    upper=min(max((point-foot).length for point in planar) for foot in feet)
    if not math.isfinite(upper) or any(_other_edge_lower_bound(edge,frame,start,finish)<=upper+_WITNESS
                                      for edge in bounds if not edge.is_same(donor)):
        raise ValueError(_UNCERTAIN)
    lo,hi=(curve_fraction_at_point(oriented,point,require_unique=True) for point in feet)
    if not 0.<lo<hi<1.:
        raise ValueError(_UNCERTAIN)
    result=curve_interval(oriented,lo,hi)
    if (result.geom_type!=cad.GeomType.BEZIER or not result.is_valid or result.is_closed
            or result.length<=_WITNESS or any((result.position_at(t)-foot).length>_WITNESS
                                             for t,foot in enumerate(feet))):
        raise ValueError(_UNCERTAIN)
    return NativeSplineBoundaryPath(donor,result)

def validate_planar_spline_boundary_witness(link):
    face=link.get('target_face')
    edge=link.get(PLANAR_SPLINE_BOUNDARY_WITNESS)
    if (link.get('kind')!='sketch_curve' or not isinstance(face,dict)
            or face.get('kind')!='face' or face.get('version')!=3
            or face.get('body_frame') is not True or face.get('track_survivors') is not False
            or reference_kind(face)!='PLANE' or not isinstance(edge,dict)
            or edge.get('kind')!='edge' or edge.get('version')!=3
            or edge.get('body_frame') is not True or edge.get('track_survivors') is not False
            or reference_kind(edge)!='BEZIER'
            or any(not isinstance(face.get(field),str) or not face[field] or edge.get(field)!=face[field]
                   for field in ('feature_id','body_id'))):
        raise ValueError(_UNCERTAIN)


def native_spline_boundary_geometry(link,source,face,shape,names,*,creating=False):
    from UI.model.sketch_links import LinkedSketchGeometry

    if creating:
        proof=closest_line_on_native_spline_boundary(source,face)
        link[PLANAR_SPLINE_BOUNDARY_WITNESS]=pin_edge(proof.donor,link['target_face'],shape,names)
        validate_planar_spline_boundary_witness(link)
    else:
        validate_planar_spline_boundary_witness(link)
        index=donor_index(link[PLANAR_SPLINE_BOUNDARY_WITNESS],shape,names)
        donor=shape.edges()[index]
        proof=closest_line_on_native_spline_boundary(source,face,expected_donor=donor)
    return LinkedSketchGeometry(((f"{link['id']}:curve",proof.edge),),(),spatial=True,planar_spline_boundary=True)
