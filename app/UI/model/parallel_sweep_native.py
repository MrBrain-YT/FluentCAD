"""Fixed-orientation native translational Sweep on monotone spatial paths.

For a planar trimmed face F and a path P, this is F + P(t) - P(0).
Strict station-height monotonicity makes each section disjoint from every
other section. Rational Bezier tensor-sum surfaces reproduce both the
profile boundary and the translated path exactly, including closed conics,
native spline spans and interior holes. No sampled section loft or
frame approximation is used.
"""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierCurve, Geom_BezierSurface, Geom_TrimmedCurve
from OCP.GeomConvert import GeomConvert, GeomConvert_BSplineCurveToBezierCurve
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfReal, TColStd_Array2OfReal

from UI.model.curve_spans import native_curve, make_curve_edge
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid

EXACT_PARALLEL_SWEEP = 'exact_parallel_sweep'
EXACT_PARALLEL_ARCHIVE = 341
EXACT_PARALLEL_TAPER = 'exact_parallel_taper'
EXACT_PARALLEL_TAPER_ARCHIVE = 342
_MAX_SPANS = 96
_MAX_PATCHES = 640
_MAX_DEGREE = 12
_TOL = 1.e-7


@dataclass(frozen=True)
class BezierSpan:
    poles: tuple
    weights: tuple

    def reversed(self):
        return BezierSpan(self.poles[::-1],self.weights[::-1])

    def shifted(self,delta):
        return BezierSpan(tuple(point+delta for point in self.poles),self.weights)

    def scaled_about(self, center, factor):
        return BezierSpan(tuple(center + (point-center)*factor for point in self.poles), self.weights)

    def edge(self):
        length=len(self.poles)
        poles=TColgp_Array1OfPnt(1,length)
        weights=TColStd_Array1OfReal(1,length)
        for i,(point,weight) in enumerate(zip(self.poles,self.weights,strict=True),1):
            poles.SetValue(i,point.to_pnt())
            weights.SetValue(i,weight)
        return make_curve_edge(Geom_BezierCurve(poles,weights))


def _span_controls(curve):
    n=curve.NbPoles()
    if not 2<=n<=_MAX_DEGREE+1:
        raise ValueError('Exact Parallel Sweep supports native curve degree up to 12.')
    poles=tuple(cad.Vector(curve.Pole(i).Coord()) for i in range(1,n+1))
    weights=tuple(curve.Weight(i) for i in range(1,n+1))
    if (not all(math.isfinite(value) for point in poles for value in point)
            or not all(math.isfinite(weight) and weight>0. for weight in weights)
            or min(weights)/max(weights)<1.e-8):
        raise ValueError('Exact Parallel Sweep needs bounded positive rational curve weights.')
    factor=max(weights)
    return BezierSpan(poles,tuple(weight/factor for weight in weights))


def _convert_edge(edge):
    if edge.geom_type not in (cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,
                              cad.GeomType.BEZIER,cad.GeomType.BSPLINE):
        raise ValueError('Exact Parallel Sweep supports lines, conics and native spline spans.')
    try:
        curve,first,last=native_curve(edge)
        spline=GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(curve,first,last))
        convert=GeomConvert_BSplineCurveToBezierCurve(spline)
        count=convert.NbArcs()
        if not 1<=count<=_MAX_SPANS:
            raise ValueError('Exact Parallel Sweep exceeds the native span budget.')
        spans=tuple(_span_controls(convert.Arc(i)) for i in range(1,count+1))
    except (RuntimeError, ValueError) as exc:
        raise ValueError(f'Could not convert the exact Sweep curve spans. {exc}') from exc
    if not edge.is_forward:
        spans=tuple(span.reversed() for span in reversed(spans))
    if ((spans[0].poles[0]-edge.position_at(0.)).length>_TOL or
            (spans[-1].poles[-1]-edge.position_at(1.)).length>_TOL or
            any((a.poles[-1]-b.poles[0]).length>_TOL for a,b in zip(spans,spans[1:]))):
        raise ValueError('Native Sweep spans did not retain the directed curve endpoints.')
    # Conversion of a native conic may change parameterization but must not
    # change its geometry. Check independent poles' native curve midpoints
    # and adjacency; the kernel conversion is exact for supported types.
    for span in spans:
        converted=span.edge()
        for fraction in (.2,.5,.8):
            vertex=cad.Vertex(*converted.position_at(fraction))
            if edge.distance_to(vertex)>_TOL:
                raise ValueError('Native Sweep span reconstruction changed the source curve.')
    return spans


def _spans(edges):
    result=tuple(span for edge in edges for span in _convert_edge(edge))
    if not result or len(result)>_MAX_SPANS:
        raise ValueError('Exact Parallel Sweep exceeds the native span budget.')
    if any((a.poles[-1]-b.poles[0]).length>_TOL for a,b in zip(result,result[1:])):
        raise ValueError('Exact Parallel Sweep needs one connected directed path.')
    return result


def _derivative_numerator(span, origin, axis):
    # For rational h(t)=H(t)/W(t), h'=(H'W-HW')/W².
    weights=span.weights
    homogeneous=tuple(weight*(point-origin).dot(axis) for point,weight in zip(span.poles,weights,strict=True))
    degree=len(weights)-1
    derivative=tuple(degree*(b-a) for a,b in zip(homogeneous,homogeneous[1:]))
    weight_derivative=tuple(degree*(b-a) for a,b in zip(weights,weights[1:]))
    first=bernstein_product(derivative,weights)
    second=bernstein_product(homogeneous,weight_derivative)
    return tuple(a-b for a,b in zip(first,second,strict=True))


def _split_scalar_controls(values):
    left,right=[values[0]],[values[-1]]
    level=values
    while len(level)>1:
        level=tuple((a+b)*.5 for a,b in zip(level,level[1:]))
        left.append(level[0]);right.append(level[-1])
    return tuple(left),tuple(reversed(right))


def certify_monotone_projection(path, origin, axis):
    """Certify strictly advancing station height for every rational span."""
    for span in path:
        numerator=_derivative_numerator(span,origin,axis)
        scale=max(1.,*(abs(value) for value in numerator))
        # Margin stays in the original span parameterization when the
        # Bernstein polynomial is subdivided, not in rescaled arc length.
        epsilon=max(1.e-10,128*math.ulp(scale))
        stack=[(numerator,0)]
        visited=0
        while stack:
            controls,depth=stack.pop()
            visited+=1
            if min(controls[0],controls[-1])<=epsilon:
                raise ValueError('Exact Parallel Sweep path must advance strictly through the profile planes.')
            if min(controls)>epsilon:
                continue
            if max(controls)<=epsilon or depth>=14 or visited>=8192:
                raise ValueError('Could not certify monotone Exact Parallel Sweep path height.')
            left,right=_split_scalar_controls(controls)
            stack.extend(((right,depth+1),(left,depth+1)))


def _translation_patch(profile,path, *, taper_law=None, polygon_law=None):
    u_count,v_count=len(profile.poles),len(path.poles)
    poles=TColgp_Array2OfPnt(1,u_count,1,v_count)
    weights=TColStd_Array2OfReal(1,u_count,1,v_count)
    for i,(a,wa) in enumerate(zip(profile.poles,profile.weights,strict=True),1):
        for j,(b,wb) in enumerate(zip(path.poles,path.weights,strict=True),1):
            moved=a
            if taper_law is not None:
                center, radius, slope, axis=taper_law
                factor=1.+slope*b.dot(axis)/radius
                moved=center+(a-center)*factor
            if polygon_law is not None:
                velocities,axis=polygon_law
                moved=a+velocities[i-1]*b.dot(axis)
            poles.SetValue(i,j,(moved+b).to_pnt())
            weights.SetValue(i,j,wa*wb)
    maker=BRepBuilderAPI_MakeFace(Geom_BezierSurface(poles,weights),0.,1.,0.,1.,_TOL)
    if not maker.IsDone():
        raise ValueError('Could not construct an exact Parallel Sweep translation patch.')
    face=cad.Face(maker.Face())
    if not face.is_valid:
        raise ValueError('Could not construct an exact Parallel Sweep translation patch.')
    return face.wrapped


def _cap(wires, shift):
    boundaries=[cad.Wire([span.shifted(shift).edge() for span in spans]) for spans in wires]
    if any(not boundary.is_closed or not boundary.is_valid for boundary in boundaries):
        raise ValueError('Exact Parallel Sweep could not close the native cap wires.')
    cap=cad.Face(boundaries[0],boundaries[1:])
    if not cap.is_valid or len(cap.inner_wires())!=len(boundaries)-1:
        raise ValueError('Exact Parallel Sweep could not retain the profile holes.')
    return cap


def _native_area(face):
    props=GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped,props,1.e-9)
    return props.Mass()


def _circular_taper_laws(profile, origin, axis, height, angle):
    """Affine radius change in plane height, with certified gaps.

    Each native circular boundary retains its center relative to the moving
    path. The outer wall contracts for a positive taper and holes expand.
    Every radius and pairwise wall clearance is affine in height, so
    checking both endpoints proves strict containment at every station.
    """
    if not math.isfinite(angle) or not -89.<angle<89.:
        raise ValueError('Sweep taper must be between −89° and 89°.')
    wires=(profile.outer_wire(),*profile.inner_wires())
    if len(wires)>9:
        raise ValueError('Exact Parallel Taper supports up to eight circular holes.')
    boundaries=[]
    slope=math.tan(math.radians(angle))
    for index,wire in enumerate(wires):
        edges=tuple(wire.edges())
        if len(edges)!=1 or edges[0].geom_type!=cad.GeomType.CIRCLE or not edges[0].is_closed:
            raise ValueError('Exact Parallel Taper needs a circular profile and complete circular holes.')
        edge=edges[0]
        center=edge.arc_center-origin
        radius=edge.radius
        rate=-slope if index==0 else slope
        end=radius+rate*height
        if min(radius,end)<=2.e-6:
            raise ValueError('The taper collapses a circular Sweep contour.')
        boundaries.append((center,radius,rate,end))
    exterior=boundaries[0]
    for i,inner in enumerate(boundaries[1:],1):
        separation=(inner[0]-exterior[0]).length
        if min(exterior[1]-inner[1],exterior[3]-inner[3])-separation<=2.e-6:
            raise ValueError('The taper would make a Sweep hole touch or cross the outer wall.')
        for other in boundaries[1:i]:
            separation=(inner[0]-other[0]).length
            if separation-max(inner[1]+other[1],inner[3]+other[3])<=2.e-6:
                raise ValueError('The taper would make circular Sweep holes touch or overlap.')
    area=lambda index: math.pi*(boundaries[0][index]**2-math.fsum(row[index]**2 for row in boundaries[1:]))
    if min(area(1),area(3))<=1.e-9:
        raise ValueError('The taper collapses a circular Sweep contour.')
    components=[(radius*radius+radius*end+end*end)/3. for _,radius,_,end in boundaries]
    expected=math.pi*height*(components[0]-math.fsum(components[1:]))
    laws=[(center,radius,rate,axis) for center,radius,rate,_ in boundaries]
    end_scales=[end/radius for _,radius,_,end in boundaries]
    return laws,end_scales,area(1),area(3),expected


def exact_parallel_sweep(profile,segments,*,taper=None,polygon_taper=False):
    if type(polygon_taper) is not bool:
        raise ValueError('Choose a valid polygon taper setting.')
    if (not isinstance(profile,cad.Face) or profile.geom_type!=cad.GeomType.PLANE or not profile.is_valid
            or not segments or any(not isinstance(edge,cad.Edge) or edge.is_closed for edge in segments)):
        raise ValueError('Exact Parallel Sweep needs a valid planar profile and one open native path.')
    origin=profile.center()
    normal=profile.normal_at().normalized()
    path=_spans(segments)
    start,end=path[0].poles[0],path[-1].poles[-1]
    normal_height=(end-start).dot(normal)
    if abs((start-origin).dot(normal))>_TOL or abs(normal_height)<=_TOL:
        raise ValueError('Exact Parallel Sweep must start on the profile plane and advance away from it.')
    axis=normal if normal_height>0. else -normal
    certify_monotone_projection(path,start,axis)
    relative_path=tuple(span.shifted(-start) for span in path)
    boundaries=[]
    for wire in (profile.outer_wire(),*profile.inner_wires()):
        if polygon_taper and any(edge.geom_type != cad.GeomType.LINE for edge in wire.edges()):
            raise ValueError('Exact Polygon Taper needs three to 32 straight sides per closed polygon.')
        spans=_spans(wire.order_edges())
        if ((spans[0].poles[0]-spans[-1].poles[-1]).length>_TOL or
                any(abs((point-origin).dot(normal))>_TOL for span in spans for point in span.poles)):
            raise ValueError('Exact Parallel Sweep profile boundaries must be closed and planar.')
        boundaries.append(tuple(span.shifted(-origin) for span in spans))
    if sum(map(len,boundaries))*len(relative_path)>_MAX_PATCHES:
        raise ValueError('Exact Parallel Sweep exceeds the translation patch budget.')
    area=_native_area(profile)
    polygon_laws=None
    if polygon_taper:
        if taper is None:
            raise ValueError('Exact Polygon Taper needs a taper angle.')
        from UI.model.parallel_polygon_taper import polygon_parallel_taper_laws

        polygon_laws,end_wires,area_start,area_end,expected=polygon_parallel_taper_laws(
            boundaries,normal,abs(normal_height),taper)
        laws=[None]*len(boundaries)
        if abs(area_start-area)>2.e-6*max(1.,area):
            raise ValueError('The polygon taper law did not match the initial profile area.')
    elif taper is not None:
        laws,scales,area_start,area_end,expected=_circular_taper_laws(
            profile,origin,axis,abs(normal_height),taper)
        if abs(area_start-area)>2.e-6*max(1.,area):
            raise ValueError('The circular taper law did not match the initial profile area.')
        end_wires=[tuple(span.scaled_about(law[0],scale) for span in wire)
                   for wire,law,scale in zip(boundaries,laws,scales,strict=True)]
    else:
        laws=[None]*len(boundaries)
        area_start=area_end=area
        expected=area*abs(normal_height)
        end_wires=boundaries
    cap_start=_cap(boundaries,cad.Vector(0,0,0))
    cap_end=_cap(end_wires,end-start)
    if (area<=1.e-9 or any(abs(_native_area(cap)-target)>2.e-6*max(1.,target)
                          for cap,target in ((cap_start,area_start),(cap_end,area_end)))):
        raise ValueError('Exact Parallel Sweep caps changed the native profile area.')
    sides=[_translation_patch(section,travel,taper_law=law,
                             polygon_law=(polygon_laws[i][j],axis) if polygon_laws is not None else None)
           for i,(wire,law) in enumerate(zip(boundaries,laws,strict=True))
           for j,section in enumerate(wire) for travel in relative_path]
    try:
        solid=sew_periodic_solid([*sides,cap_start.wrapped,cap_end.wrapped],_TOL)
    except (ValueError,RuntimeError) as exc:
        raise ValueError(f'Could not form the Exact Parallel Sweep solid. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in solid.vertices())):
        raise ValueError('The Exact Parallel Sweep seam exceeds the native geometry tolerance.')
    output=solid.translate(origin)
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,props,1.e-11)
    volume=props.Mass()
    if (not output.is_valid or len(output.solids())!=1 or not math.isfinite(volume)
            or volume<=1.e-9 or abs(expected-volume)>2.e-6*max(1.,expected)):
        raise ValueError('Exact Parallel Sweep did not preserve the profile and station volume.')
    return output
