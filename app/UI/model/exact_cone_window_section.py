"""Directed native ellipse arcs through one removed run of a conical window."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.exact_cone_plane_ellipse import _MAX_SIZE, _TOL, _native_cone_ellipse
from UI.model.exact_cross_cylinder_section import _clip_ellipse, _ellipse_angle
from UI.model.exact_cylinder_opening_plane_section import _prove_convex_plate_covers_retained_arcs
from UI.model.exact_elliptical_face_section import _trim_intervals, validate_ellipse_support_bounds
from UI.model.native_rectangular_boundary_witness import native_rectangular_edge
from UI.model.round_surface_support import support_of
from UI.model.sketch_conical_opening_point import conical_openings_with_wires


_CROSSING_ERROR = 'The conical ellipse must cross the window once through two clear boundary interiors.'


@dataclass(frozen=True)
class ConeWindowSectionArc:
    start: str
    end: str
    edge: cad.Edge
    start_edge: cad.Edge
    end_edge: cad.Edge
    start_window: int | None
    end_window: int | None


@dataclass(frozen=True)
class _SlantLaw:
    offset: float
    axial: float
    radial_x: float
    radial_y: float
    start_radius: float
    slope: float

    @property
    def phase(self):
        return math.atan2(self.radial_y,self.radial_x)

    @property
    def amplitude(self):
        return math.hypot(self.radial_x,self.radial_y)

    def at(self,u):
        q = self.radial_x*math.cos(u) + self.radial_y*math.sin(u)
        return (self.offset-self.start_radius*q)/(self.axial+self.slope*q)

    def radius(self,v):
        return self.start_radius+self.slope*v

    def bounds(self,lo,hi):
        # The derivative of the rational height with respect to the
        # first harmonic has constant sign on this certified nappe.
        critical = (lo + (a-lo)%math.tau for a in (self.phase,self.phase+math.pi))
        samples = (self.at(lo),self.at(hi),*(self.at(a) for a in critical if lo < a < hi))
        return min(samples),max(samples)


def _slant_law(cone, frame):
    position = cone.Position()
    loc,x,y,axis = (cad.Vector(obj.Coord()) for obj in
                    (position.Location(),position.XDirection(),position.YDirection(),position.Direction()))
    semi = cone.SemiAngle()
    normal = frame.z_dir
    slope = math.sin(semi)
    data = _SlantLaw((frame.origin-loc).dot(normal),math.cos(semi)*normal.dot(axis),
                     normal.dot(x),normal.dot(y),cone.RefRadius(),slope)
    if (abs(data.axial) <= abs(slope)*data.amplitude+1.e-8 or data.amplitude <= 1.e-8
            or abs(data.start_radius*data.axial+slope*data.offset) <= _TOL):
        raise ValueError('Choose an inclined conical ellipse with a regular native slant station.')
    return data


def _window_events(window, law, tolerance, minimum_radius):
    angular_tol = 4.*tolerance/minimum_radius
    low = window.u0-angular_tol

    def lift(angle):
        return low+(angle-low)%math.tau

    events = []
    levels = ((window.v0,'window-first-rim'),(window.v1,'window-last-rim'))
    for u,rail in ((window.u0,'window-start-rail'),(window.u1,'window-end-rail')):
        station = law.at(u)
        if any(abs(station-v) <= tolerance for v,_ in levels):
            raise ValueError(_CROSSING_ERROR)
        if window.v0 < station < window.v1:
            events.append((u,rail))
    for v,rim in levels:
        radius = law.radius(v)
        crossing = law.offset-v*law.axial
        amplitude = radius*law.amplitude
        if abs(abs(crossing)-amplitude) <= tolerance:
            critical = lift(law.phase if crossing >= 0. else law.phase+math.pi)
            if critical <= window.u1+angular_tol:
                raise ValueError(_CROSSING_ERROR)
            continue
        if abs(crossing) >= amplitude:
            continue
        phi = math.acos(crossing/amplitude)
        for u in (lift(law.phase-phi),lift(law.phase+phi)):
            if u > window.u1+angular_tol:
                continue
            if (min(u-window.u0,window.u1-u) <= angular_tol
                    or abs(law.at(u)-v) > tolerance):
                raise ValueError(_CROSSING_ERROR)
            events.append((u,rim))
    if len(events) != 2:
        raise ValueError(_CROSSING_ERROR)
    enter,exit = sorted(events)
    mid = (enter[0]+exit[0])*.5
    if exit[0]-enter[0] <= angular_tol or not window.contains(mid,law.at(mid)):
        raise ValueError(_CROSSING_ERROR)
    return enter,exit


def directed_ellipse_range(first, mid, last, frame, major, minor, tolerance):
    a,m,b = (_ellipse_angle(p,frame,major,minor) for p in (first,mid,last))
    span = (b-a)%math.tau
    eps = tolerance/minor
    internal = (m-a)%math.tau
    if min(span,math.tau-span,internal,math.tau-internal,abs(internal-span)) <= eps:
        raise ValueError('The directed conical ellipse ends could not be separated.')
    forward = internal < span
    start = a if forward else b
    extent = span if forward else math.tau-span
    return start,start+extent,forward


def _directed_ellipse(native, law, frame, major, minor, low, high, tolerance):
    def point(u):
        return cad.Vector(native.Value(u,law.at(u)).Coord())

    first,mid,last = (point(u) for u in (low,(low+high)*.5,high))
    start,end,forward = directed_ellipse_range(first,mid,last,frame,major,minor,tolerance)
    edge = cad.Edge.make_ellipse(major,minor,plane=frame,start_angle=math.degrees(start),
                                end_angle=math.degrees(end))
    if not forward:
        edge = edge.reversed()
    if (not edge.is_valid or edge.is_closed or edge.length <= tolerance
            or (edge.position_at(0.)-first).length > tolerance
            or (edge.position_at(1.)-last).length > tolerance
            or edge.distance_to(cad.Vertex(*mid)) > tolerance):
        raise ValueError('Could not retain the oriented native ellipse on the conical side.')
    return edge


def _endpoint_owner(wall, native, opening, role, point, minimum_radius, tolerance):
    if role in ('sector-start','sector-end'):
        axis = 0
        target = native.FirstUParameter() if role == 'sector-start' else native.LastUParameter()
        span = native.FirstVParameter(), native.LastVParameter()
        owner_wire = wall.outer_wire()
    else:
        window,owner_wire = opening
        if role in ('window-start-rail','window-end-rail'):
            axis = 0
            target = window.u0 if role == 'window-start-rail' else window.u1
            span = window.v0, window.v1
        else:
            axis = 1
            target = window.v0 if role == 'window-first-rim' else window.v1
            span = window.u0, window.u1
    return native_rectangular_edge(wall,owner_wire,axis=axis,target=target,span=span,
                                   angular_radius=minimum_radius,point=point,tolerance=tolerance)


def prove_cone_window_trims(arcs, wall, plate, frame, major, minor, tolerance, *, uncut):
    whole = cad.Edge.make_ellipse(major,minor,plane=frame)
    predicted = _trim_intervals([arc.edge for arc in arcs],whole,frame,major,minor,tolerance)
    if uncut:
        _prove_convex_plate_covers_retained_arcs(plate,frame,major,minor,predicted,tolerance)
    pieces = tuple(clipped for piece in _clip_ellipse(whole,wall,tolerance)
                   for clipped in _clip_ellipse(piece,plate,tolerance))
    actual = _trim_intervals(pieces,whole,frame,major,minor,tolerance)
    eps = tolerance/minor

    def same(a,b):
        return (abs(math.remainder(a[0]-b[0],math.tau)) <= eps
                and abs((a[1]-a[0])-(b[1]-b[0])) <= eps)

    if (len(predicted) != len(arcs) or len(actual) != len(arcs)
            or any(sum(same(a,b) for b in actual) != 1 for a in predicted)
            or any(sum(same(a,b) for a in predicted) != 1 for b in actual)):
        raise ValueError('The analytic conical arcs disagree with the actual retained face trims.')


def prepare_cone_window_sections(first, second, *, count):
    if (any(not isinstance(face,cad.Face) or not face.is_valid for face in (first,second))
            or {first.geom_type,second.geom_type} != {cad.GeomType.CONE,cad.GeomType.PLANE}):
        raise ValueError('Choose a windowed conical sector and an inclined bounded planar plate.')
    wall,plate = (first,second) if first.geom_type == cad.GeomType.CONE else (second,first)
    validate_ellipse_support_bounds((wall,plate),_MAX_SIZE)
    outer,native,cone,full,openings = conical_openings_with_wires(wall,count)
    if full:
        raise ValueError('Choose a finite conical sector instead of a complete band.')
    support = support_of(outer)
    tolerance = max(support.tolerance,_TOL)
    frame,major,minor = _native_cone_ellipse(outer,plate,support,tolerance)
    law = _slant_law(cone,frame)
    low,high = native.FirstUParameter(),native.LastUParameter()
    v0,v1 = native.FirstVParameter(),native.LastVParameter()
    bottom,top = law.bounds(low,high)
    minimum_radius = min(law.radius(v0),law.radius(v1))
    if (minimum_radius <= 10.*tolerance or bottom <= v0+tolerance or top >= v1-tolerance):
        raise ValueError('The conical section must stay strictly between the outer rims and away from the apex.')
    if count == 2 and (openings[1][0].u0-openings[0][0].u1)*minimum_radius <= 8.*tolerance:
        raise ValueError('The two conical windows must have a positive angular separator.')
    events = [(low,'sector-start',None)]
    for index,(window,_) in enumerate(openings):
        run = _window_events(window,law,tolerance,minimum_radius)
        events.extend((u,role,index) for u,role in run)
    events.append((high,'sector-end',None))
    if any((b[0]-a[0])*minimum_radius <= tolerance for a,b in zip(events,events[1:])):
        raise ValueError('The conical window crossings and sector sides must remain distinct.')
    arcs = []
    for (a,start,start_window),(b,end,end_window) in zip(events[::2],events[1::2],strict=True):
        arc = _directed_ellipse(native,law,frame,major,minor,a,b,tolerance)
        start_edge,end_edge = (_endpoint_owner(wall,native,openings[index] if index is not None else None,
                                               role,arc.position_at(t),minimum_radius,tolerance)
                               for t,role,index in ((0.,start,start_window),(1.,end,end_window)))
        arcs.append(ConeWindowSectionArc(start,end,arc,start_edge,end_edge,start_window,end_window))
    return wall,plate,frame,major,minor,tolerance,tuple(arcs)


def _exact_cone_window_sections(first, second, *, count):
    wall,plate,frame,major,minor,tolerance,arcs = prepare_cone_window_sections(first,second,count=count)
    prove_cone_window_trims(arcs,wall,plate,frame,major,minor,tolerance,uncut=True)
    return arcs


def exact_cone_window_sections(first, second):
    """Two model-space ellipse arcs, excluding one finite conical window run."""
    return _exact_cone_window_sections(first,second,count=1)


def exact_cone_two_window_sections(first, second):
    """Three exact ellipse arcs between two separately crossed native windows."""
    return _exact_cone_window_sections(first,second,count=2)
