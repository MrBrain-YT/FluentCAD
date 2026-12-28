"""Polynomial trim events for rational intersections of two spline charts."""
from types import SimpleNamespace
import math

import numpy as np
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.GeomAbs import GeomAbs_Circle,GeomAbs_Ellipse,GeomAbs_Line
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt2d

from UI.model.bernstein_section_clipping import _stations, restrict_controls
from UI.model.spline_polynomial_projection import _product
from UI.model.spline_projection_openings import (
    _native_closed_ellipse, _oriented_uv_polygon, native_ellipse_geometry, native_opening_wires,
)
from UI.model.sweep_curved_rail import _casteljau


_AMBIGUOUS = 'The exact spline intersection touches or follows a native opening boundary.'
_TOL = 1.e-8
_MAX_EVENTS = 64


def section_uv_controls(data, trim, alignment):
    """Lift shared normalized coordinates into the original face's UV chart."""
    u,w=data.T
    v=np.asarray(_product(tuple(w),(0.,1.)))
    u=np.asarray(_product(tuple(u),(1.,1.)))
    w=np.asarray(_product(tuple(w),(1.,1.)))
    swap,reverse_u,reverse_v=alignment
    if reverse_u:
        u=w-u
    if reverse_v:
        v=w-v
    if swap:
        u,v=v,u
    u0,u1,v0,v1=trim
    return np.column_stack((u0*w+(u1-u0)*u,v0*w+(v1-v0)*v,w))


def _position(controls,t):
    row=_casteljau(controls,t)
    if abs(row[-1])<=1.e-12:
        raise ValueError('The exact spline intersection lost its finite native UV chart.')
    return row[:2]/row[-1]


def _polynomial_events(coefficients):
    magnitude=float(np.max(np.abs(coefficients)))
    if not math.isfinite(magnitude):
        raise ValueError('The native opening intersection has nonfinite coefficients.')
    if magnitude <= 1.e-13:
        return None
    scale=coefficients/magnitude
    parameters=[*_stations(scale)]
    if abs(scale[0]) <= 1.e-10:
        parameters.insert(0,0.)
    if abs(scale[-1]) <= 1.e-10:
        parameters.append(1.)
    derivative=(len(scale)-1)*np.diff(scale)
    return tuple((t,abs(float(_casteljau(derivative,t)))>1.e-7 if len(derivative) else False)
                 for t in parameters)


def _segment_events(a,b,controls,padding):
    u,v,w=controls.T
    a,b=np.asarray(a),np.asarray(b)
    x,y=b-a
    squared=x*x+y*y
    if squared <= padding*padding:
        raise ValueError(_AMBIGUOUS)
    equation=(u-a[0]*w)*y-(v-a[1]*w)*x
    roots=_polynomial_events(equation)
    if roots is None:
        # An overlapping infinite line is harmless only when the complete
        # homogeneous hull is separated from the finite native segment.
        projection=((u-a[0]*w)*x+(v-a[1]*w)*y)/(squared*w)
        if (np.all(np.isfinite(projection))
                and (max(projection)<-_TOL or min(projection)>1.+_TOL)):
            return ()
        raise ValueError(_AMBIGUOUS)
    near=max(_TOL,padding/math.sqrt(squared))
    result=[]
    for t, transverse in roots:
        p=_position(controls,t)
        coordinate=float((p-a)@(b-a)/squared)
        if coordinate < -near or coordinate > 1.+near:
            continue
        if not transverse or coordinate<=near or coordinate>=1.-near or t<=_TOL or t>=1.-_TOL:
            raise ValueError(_AMBIGUOUS)
        result.append(t)
    return tuple(result)


def _line_events(polygon,controls,padding):
    return [t for a,b in zip(polygon,(*polygon[1:],polygon[0]),strict=True)
            for t in _segment_events(a,b,controls,padding)]


def _conic_roots(ellipse,controls):
    u,v,w=controls.T
    x,y=u-ellipse.center[0]*w,v-ellipse.center[1]*w
    axes=tuple((a*x+b*y)/radius for (a,b),radius in zip(ellipse.axes,ellipse.radii,strict=True))
    squared=lambda row:np.asarray(_product(tuple(row),tuple(row)))
    roots=_polynomial_events(squared(axes[0])+squared(axes[1])-squared(w))
    if roots is None:
        raise ValueError(_AMBIGUOUS)
    return roots


def _ellipse_events(ellipse,controls):
    roots=_conic_roots(ellipse,controls)
    if any(not transverse or not _TOL<t<1.-_TOL for t,transverse in roots):
        raise ValueError(_AMBIGUOUS)
    return [t for t,_ in roots]


def _conic_coordinates(ellipse,uv):
    du,dv=(a-b for a,b in zip(uv,ellipse.center,strict=True))
    return tuple((du*x+dv*y)/radius for (x,y),radius in zip(ellipse.axes,ellipse.radii,strict=True))


def _arc_events(adaptor,bounds,controls,padding):
    first,last=adaptor.FirstParameter(),adaptor.LastParameter()
    ellipse=native_ellipse_geometry(adaptor,bounds,padding)
    if ellipse is None or not all(map(math.isfinite,(first,last))):
        raise ValueError(_AMBIGUOUS)
    span=last-first
    near=max(_TOL,2.*padding/min(ellipse.radii))
    if not near<span<math.tau-near:
        raise ValueError(_AMBIGUOUS)
    # Check that the OCP pcurve and the implicit conic use the same
    # parameter orientation before selecting bounded arc occurrences.
    for angle in (first,(first+last)*.5,last):
        uv=adaptor.Value(angle).Coord()
        if math.dist(_conic_coordinates(ellipse,uv),(math.cos(angle),math.sin(angle)))>near:
            raise ValueError(_AMBIGUOUS)
    result=[]
    for t,transverse in _conic_roots(ellipse,controls):
        position=_position(controls,t)
        x,y=_conic_coordinates(ellipse,position)
        relative=(math.atan2(y,x)-first)%math.tau
        if span+near<relative<math.tau-near:
            continue
        # Arc endpoints are real native junctions: do not infer a
        # transverse crossing there by fusing nearby root events.
        if (not near<relative<span-near or not transverse or not _TOL<t<1.-_TOL
                or math.dist(adaptor.Value(first+relative).Coord(),position)>2.*padding):
            raise ValueError(_AMBIGUOUS)
        result.append(t)
    return tuple(result)


def _opening_events(face, trim, domain, controls, *, allow_bounded_openings):
    padding,wires=native_opening_wires(face,SimpleNamespace(domain=domain,trim=trim))
    events=[]
    for bounds,native in wires:
        weights=controls[:,-1]
        if np.all(weights>0.) or np.all(weights<0.):
            poles=controls[:,:2]/weights[:,None]
            if bounds.separates(poles.tolist()):
                continue
        ellipse=_native_closed_ellipse(native[0],bounds,padding) if len(native)==1 else None
        if ellipse is not None:
            events.extend(_ellipse_events(ellipse,controls))
        elif 3<=len(native)<=16 and all(curve.GetType()==GeomAbs_Line for curve in native):
            polygon=_oriented_uv_polygon(native,padding*.125)
            if polygon is None:
                raise ValueError(_AMBIGUOUS)
            events.extend(_line_events(polygon,controls,padding))
        elif allow_bounded_openings and 2<=len(native)<=16 and all(
                curve.GetType() in (GeomAbs_Line,GeomAbs_Circle,GeomAbs_Ellipse) for curve in native):
            for curve in native:
                if curve.GetType()==GeomAbs_Line:
                    a,b=(curve.Value(value).Coord() for value in (curve.FirstParameter(),curve.LastParameter()))
                    events.extend(_segment_events(a,b,controls,padding))
                else:
                    events.extend(_arc_events(curve,bounds,controls,padding))
        else:
            raise ValueError('The exact spline intersection needs finite polygonal or native conic openings.')
    return padding,events


def clip_section_openings(data,a,b,charts,*,allow_bounded_openings=True):
    # The midpoint classifier is used only after all rational boundary
    # crossings have been algebraically isolated on both native faces.
    if not any(chamfer or face.inner_wires() for face,_,_,_,_,chamfer in charts):
        return ((a,b),)
    from UI.model.parametric_surface_extension import _uv_scale

    outer_error='The exact spline intersection touches or follows the finite native outer chamfer.'
    events=[0.,1.]
    faces=[]
    has_chamfer=False
    for face,mapping,trim,domain,alignment,chamfer in charts:
        openings=bool(face.inner_wires())
        if not (chamfer or openings):
            continue
        uv=restrict_controls(section_uv_controls(data,mapping,alignment),a,b)
        if openings:
            padding,edges=_opening_events(face,trim,domain,uv,allow_bounded_openings=allow_bounded_openings)
            events.extend(edges)
        else:
            padding=8.*_uv_scale(domain)
        if chamfer:
            has_chamfer=True
            try:
                events.extend(_segment_events(*chamfer,uv,padding))
            except ValueError as exc:
                raise ValueError(outer_error) from exc
        faces.append((face,uv,padding))
    events.sort()
    if len(events)>_MAX_EVENTS or any(y-x<=_TOL for x,y in zip(events,events[1:])):
        raise ValueError(outer_error if has_chamfer else _AMBIGUOUS)
    result=[]
    for x,y in zip(events,events[1:]):
        states=[]
        for face,uv,padding in faces:
            sample=_position(uv,.5*(x+y))
            state=BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(*map(float,sample)),padding).State()
            if state not in (TopAbs_IN,TopAbs_OUT):
                raise ValueError(outer_error if has_chamfer else _AMBIGUOUS)
            states.append(state)
        if all(state==TopAbs_IN for state in states):
            result.append((a+x*(b-a),a+y*(b-a)))
    return tuple(result)
