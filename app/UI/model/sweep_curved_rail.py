"""Exact profile scaling along a straight spine and a planar rational guide.

The guide controls the distance to the spine at a common axial station,
not at equal arc-length fractions. Every section is a positive affine
image of the starting face; monotone station height and a positive scale
prove that profiles (including all their holes) cannot cross each other.
Native rational Bezier surfaces represent the complete law, rather than
a series of interpolated sections.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierSurface
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from scipy.integrate import quad
from scipy.optimize import brentq

from UI.model.parallel_sweep_native import (
    BezierSpan, _cap, _native_area, _spans, certify_monotone_projection,
)
from UI.model.variable_ring_loft import sew_periodic_solid

CURVED_RAIL_SCALE = 'sweep_exact_curved_rail'
CURVED_RAIL_SCALE_ARCHIVE = 374
SPATIAL_RAIL_ROTATION = 'sweep_spatial_rail_rotation'
SPATIAL_RAIL_ROTATION_ARCHIVE = 453
_TOL = 1.e-7
_MAX_PATCHES = 640
_MIN_SCALE = .001
_MAX_SCALE = 1000.
_MAX_CERTIFICATE_DEPTH = 12
_MAX_CERTIFICATE_NODES = 4096


@dataclass(frozen=True)
class CurvedRailLaw:
    origin: cad.Vector
    axis: cad.Vector
    radial: cad.Vector
    radius: float
    length: float
    spans: tuple
    spatial: bool = False

    def height(self, point):
        return (point-self.origin).dot(self.axis)

    def scale(self, point):
        return (point-self.origin).dot(self.radial)/self.radius

    def components(self, point):
        lateral = self.axis.cross(self.radial)
        return self.scale(point), (point - self.origin).dot(lateral) / self.radius

    def area_factor(self, point, mode):
        if self.spatial:
            a, b = self.components(point)
            return a*a + b*b
        return self.scale(point)**(2 if mode == 'scale' else 1)


def validate_spatial_rail_rotation(args):
    if SPATIAL_RAIL_ROTATION not in args:
        return False
    if (args[SPATIAL_RAIL_ROTATION] is not True or args.get(CURVED_RAIL_SCALE) is not True
            or args.get('rail_scaling') != 'scale'):
        raise ValueError('Exact Spatial Rail rotation requires Exact Curved Rail with Scale.')
    return True


def curved_rail_law(profile, path, rail, *, spatial=False):
    from UI.model.sketch_sweep import _straight_section
    from UI.model.sweep_model_rail import collinear_rail_chain, oriented_native_wire

    if (not isinstance(profile,cad.Face) or profile.geom_type!=cad.GeomType.PLANE or not profile.is_valid
            or not path or not rail
            or any(not isinstance(edge,cad.Edge) or edge.is_closed for edge in (*path,*rail))):
        raise ValueError('Exact Curved Rail needs a valid planar profile, straight path and open guide.')
    path=collinear_rail_chain(path)
    origin,axis,length=_straight_section(profile,path,'Exact Curved Rail')
    ordered=oriented_native_wire(profile,path,rail)
    first=ordered.position_at(0.)
    edges=tuple(ordered.order_edges())
    if (edges[0].position_at(0.)-first).length>_TOL:
        edges=tuple(edge.reversed() for edge in reversed(edges))
    spans=_spans(edges)
    initial=spans[0].poles[0]-origin
    initial-=axis*initial.dot(axis)
    radius=initial.length
    if radius<=_TOL:
        raise ValueError('The curved guide must start away from the straight path.')
    radial=initial.normalized()
    lateral=axis.cross(radial).normalized()
    law=CurvedRailLaw(origin,axis,radial,radius,length,spans,spatial)
    tolerance=max(_TOL,2.e-9*max(length,radius))
    if (abs(law.height(spans[0].poles[0]))>tolerance
            or abs(law.height(spans[-1].poles[-1])-length)>tolerance):
        raise ValueError('The curved guide must meet both end planes of the complete path.')
    # Positive rational weights put the complete guide in the convex hull
    # of each span. The original planar mode keeps its bounded signed scale;
    # rotation mode instead certifies a strictly nonzero radial vector.
    if spatial:
        _certify_spatial_radius(law)
    else:
        for span in spans:
            if any(abs((point-origin).dot(lateral))>tolerance for point in span.poles):
                raise ValueError('The curved guide must stay in one axial plane without rotating around the path.')
            if any(not _MIN_SCALE<=law.scale(point)<=_MAX_SCALE for point in span.poles):
                raise ValueError('The curved guide scale must stay strictly positive and within 0.001 to 1000.')
    try:
        certify_monotone_projection(spans,origin,axis)
    except ValueError as exc:
        raise ValueError('The curved guide must advance strictly through the path stations.') from exc
    return law


def _homogeneous(span):
    return np.asarray([[*(float(coordinate)*weight for coordinate in point),weight]
                       for point,weight in zip(span.poles,span.weights,strict=True)])


def _casteljau(controls,t):
    result=controls.copy()
    while len(result)>1:
        result=(1.-t)*result[:-1]+t*result[1:]
    return result[0]


def _split_controls(controls, t):
    left, right = [controls[0]], [controls[-1]]
    while len(controls) > 1:
        controls = (1. - t)*controls[:-1] + t*controls[1:]
        left.append(controls[0])
        right.append(controls[-1])
    return np.asarray(left), np.asarray(right[::-1])


def _prefix_span(span,t):
    """Split the homogeneous native curve; its rational geometry is unchanged."""
    retained, _ = _split_controls(_homogeneous(span), t)
    weights=tuple(float(row[-1]) for row in retained)
    return BezierSpan(tuple(cad.Vector(*(row[:3]/row[-1])) for row in retained),weights)


def _certify_spatial_radius(law):
    # Certify the whole rational guide, including the space between samples.
    # A convex disk bounds norm from above; a supporting half-plane bounds
    # it from below. Subdivision tightens the proof without changing geometry.
    stack = []
    for span in reversed(law.spans):
        rows = []
        for point, weight in zip(span.poles, span.weights, strict=True):
            a, b = law.components(point)
            rows.append((a*weight, b*weight, weight))
        stack.append((np.asarray(rows), 0))
    visited = 0
    while stack:
        controls, depth = stack.pop()
        visited += 1
        poles = controls[:, :2] / controls[:, 2:3]
        radii = np.linalg.norm(poles, axis=1)
        if not np.isfinite(radii).all() or any(
                not _MIN_SCALE <= radii[i] <= _MAX_SCALE for i in (0, len(radii)-1)):
            raise ValueError('The spatial guide scaling must stay within 0.001 to 1000 without touching the path.')
        mid = _casteljau(controls, .5)
        radial = mid[:2] / mid[2]
        distance = np.linalg.norm(radial)
        if not _MIN_SCALE <= distance <= _MAX_SCALE:
            raise ValueError('The spatial guide scaling must stay within 0.001 to 1000 without touching the path.')
        if max(radii) <= _MAX_SCALE and min(poles @ (radial/distance)) >= _MIN_SCALE:
            continue
        if depth >= _MAX_CERTIFICATE_DEPTH or visited >= _MAX_CERTIFICATE_NODES:
            raise ValueError('Could not certify that the entire spatial guide stays away from the path.')
        left, right = _split_controls(controls, .5)
        stack.extend(((right, depth+1), (left, depth+1)))


def _point_at(span,t):
    row=_casteljau(_homogeneous(span),t)
    return cad.Vector(*(row[:3]/row[-1]))


def rail_prefix(law,fraction):
    if type(fraction) not in (int,float) or not math.isfinite(fraction) or not 0.<fraction<=1.:
        raise ValueError('Choose a finite curved rail path fraction above zero.')
    if fraction==1.:
        return law.spans
    target=law.length*fraction
    kept=[]
    for span in law.spans:
        lo,hi=law.height(span.poles[0]),law.height(span.poles[-1])
        if target>=hi:
            kept.append(span)
            if abs(target-hi)<=1.e-10:
                break
            continue
        if target<=lo:
            break
        t=brentq(lambda value:law.height(_point_at(span,value))-target,0.,1.,xtol=1.e-14)
        if not 0.<t<1.:
            raise ValueError('Could not retain the exact curved guide fraction.')
        kept.append(_prefix_span(span,t))
        break
    if not kept or abs(law.height(kept[-1].poles[-1])-target)>_TOL:
        raise ValueError('Could not retain the exact curved guide fraction.')
    return tuple(kept)


def _section_point(point, law, station, mode):
    scale = law.scale(station)
    if law.spatial:
        # The guide's two radial coordinates implement a complex similarity.
        # Unlike normalized sin/cos, this matrix is rational in the native
        # guide parameter even when it turns through more than one quadrant.
        a, b = law.components(station)
        return point*a + law.axis.cross(point)*b
    if mode=='scale':
        return point*scale
    return point+law.radial*(point.dot(law.radial)*(scale-1.))


def _curve_patch(section,rail,law,mode):
    count_u,count_v=len(section.poles),len(rail.poles)
    poles=TColgp_Array2OfPnt(1,count_u,1,count_v)
    weights=TColStd_Array2OfReal(1,count_u,1,count_v)
    for i,(point,section_weight) in enumerate(zip(section.poles,section.weights,strict=True),1):
        for j,(guide,rail_weight) in enumerate(zip(rail.poles,rail.weights,strict=True),1):
            # For rational profile P(u), guide R(v), and affine station law
            # A(R) P + h(R), the tensor sum is rational with denominator
            # W_profile(u) W_rail(v), and these exact homogeneous poles.
            moved=_section_point(point,law,guide,mode)+law.axis*law.height(guide)
            poles.SetValue(i,j,moved.to_pnt())
            weights.SetValue(i,j,section_weight*rail_weight)
    maker=BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles,weights),0.,1.,0.,1.,_TOL)
    if not maker.IsDone() or not cad.Face(maker.Face()).is_valid:
        raise ValueError('Could not construct an exact curved rail profile patch.')
    return maker.Face()


def _section_spans(profile,law):
    result=[]
    for boundary in (profile.outer_wire(),*profile.inner_wires()):
        spans=_spans(boundary.order_edges())
        if ((spans[-1].poles[-1]-spans[0].poles[0]).length>_TOL
                or any(abs(law.height(point))>_TOL for span in spans for point in span.poles)):
            raise ValueError('The curved rail profile needs closed native planar contours.')
        result.append(tuple(span.shifted(-law.origin) for span in spans))
    return result


def _volume_integral(law,spans,mode,area):
    total=0.
    for span in spans:
        controls=_homogeneous(span)
        degree=len(controls)-1
        velocity=degree*(controls[1:]-controls[:-1])
        def integrand(t):
            row=_casteljau(controls,t)
            derivative=_casteljau(velocity,t)
            point=row[:3]/row[-1]
            speed=(derivative[:3]-point*derivative[-1])/row[-1]
            return law.area_factor(cad.Vector(*point),mode)*cad.Vector(*speed).dot(law.axis)
        result,error=quad(integrand,0.,1.,epsabs=1.e-9,epsrel=2.e-10,limit=96)
        if not math.isfinite(result) or not math.isfinite(error) or result<=0. or error>1.e-7*max(1.,result):
            raise ValueError('Could not independently integrate the curved guide section law.')
        total+=result
    return area*total


def exact_curved_rail_sweep(profile,path,rail,scaling,fraction=1., *, spatial=False):
    if scaling not in ('scale','stretch'):
        raise ValueError('Exact Curved Rail requires Scale or Stretch.')
    if type(spatial) is not bool or spatial and scaling != 'scale':
        raise ValueError('Exact Spatial Rail rotation requires Exact Curved Rail with Scale.')
    law=curved_rail_law(profile,path,rail,spatial=spatial)
    spans=rail_prefix(law,fraction)
    section=_section_spans(profile,law)
    if sum(map(len,section))*len(spans)>_MAX_PATCHES:
        raise ValueError('Exact Curved Rail exceeds the native patch budget.')
    last=spans[-1].poles[-1]
    travel=law.axis*law.height(last)
    final=[tuple(BezierSpan(tuple(_section_point(point,law,last,scaling) for point in span.poles),span.weights)
                 for span in boundary) for boundary in section]
    cap_start,cap_end=_cap(section,cad.Vector(0,0,0)),_cap(final,travel)
    area=_native_area(profile)
    expected_final=area*law.area_factor(last,scaling)
    if (area<=1.e-9 or abs(_native_area(cap_start)-area)>2.e-6*max(1.,area)
            or abs(_native_area(cap_end)-expected_final)>2.e-6*max(1.,expected_final)):
        raise ValueError('The curved guide changed the expected affine section area.')
    sides=[_curve_patch(boundary,guide,law,scaling) for loop in section for boundary in loop for guide in spans]
    try:
        solid=sew_periodic_solid([*sides,cap_start.wrapped,cap_end.wrapped],_TOL)
    except (ValueError,RuntimeError) as exc:
        raise ValueError('Could not sew the exact curved rail profile.') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in solid.vertices())):
        raise ValueError('The exact curved rail seam exceeds the native geometry tolerance.')
    output=solid.translate(law.origin)
    expected=_volume_integral(law,spans,scaling,area)
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,props,1.e-10)
    actual=props.Mass()
    if (not output.is_valid or len(output.solids())!=1 or not math.isfinite(actual) or actual<=1.e-9
            or abs(actual-expected)>2.e-6*max(1.,expected)):
        raise ValueError('The exact curved rail sweep did not preserve the certified section law.')
    return output
