"""Native nearest image of a finite straight line on a planar elliptical disk."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from scipy.optimize import brentq

from UI.model.sketch_disk_closest import _events
from UI.model.sketch_trimmed_round_closest import NativeAxes


PLANAR_ELLIPTIC_DISK_CLOSEST = 'closest_planar_elliptic_disk_line'
PLANAR_ELLIPTIC_DISK_ARCHIVE = 579
PLANAR_ELLIPTIC_OPENINGS_CLOSEST = 'closest_planar_elliptic_openings_line'
PLANAR_ELLIPTIC_OPENINGS_ARCHIVE = 580
PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST = 'closest_planar_elliptic_conic_openings_line'
PLANAR_ELLIPTIC_CONIC_OPENINGS_ARCHIVE = 581
ELLIPTIC_CLOSEST_MODES = (PLANAR_ELLIPTIC_DISK_CLOSEST,PLANAR_ELLIPTIC_OPENINGS_CLOSEST,
                         PLANAR_ELLIPTIC_CONIC_OPENINGS_CLOSEST)
MAX_ELLIPTIC_OPENINGS = 4
_TOL = 1.e-7
_INVALID = 'Closest Point needs a planar ellipse bounded by one complete native rim.'
_UNCERTIFIED = 'Could not certify a directed nearest path on the elliptical disk.'


@dataclass(frozen=True)
class EllipticDisk:
    axes: NativeAxes
    major: float
    minor: float
    openings: tuple = ()

    @classmethod
    def from_face(cls,face,*, pierced=False, allow_elliptic=False):
        if not isinstance(face,cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE:
            raise ValueError(_INVALID)
        holes = face.inner_wires()
        if (not pierced and holes) or (pierced and not 1 <= len(holes) <= MAX_ELLIPTIC_OPENINGS):
            raise ValueError('Select an elliptical face with the reviewed number of complete circular openings.')
        edges = face.outer_wire().edges()
        if len(edges) != 1 or edges[0].geom_type != cad.GeomType.ELLIPSE or not edges[0].is_closed:
            raise ValueError(_INVALID)
        raw = BRepAdaptor_Curve(edges[0].wrapped).Ellipse()
        axes = NativeAxes.of(raw)
        a,b = raw.MajorRadius(),raw.MinorRadius()
        if (not all(math.isfinite(value) for value in (a,b)) or not _TOL < b < a <= 1.e6
                or axes.normal.cross(face.normal_at()).length > 1.e-10):
            raise ValueError(_INVALID)
        from UI.model.sketch_intersection_groups import _closed_conic

        outer = _closed_conic(edges[0])
        openings = []
        for wire in holes:
            native = wire.edges()
            kinds = (cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE) if allow_elliptic else (cad.GeomType.CIRCLE,)
            if len(native) != 1 or native[0].geom_type not in kinds or (hole := _closed_conic(native[0])) is None:
                raise ValueError('Each opening in the ellipse must be one complete native conic of the reviewed type.')
            u,v,z = axes.coords(hole.center)
            gap = edges[0].distance_to(native[0])
            if (not math.isfinite(gap) or abs(z) > _TOL or axes.normal.cross(hole.normal).length > 1.e-10
                    or not outer.contains_center(hole) or hole.area_factor >= outer.area_factor or gap <= 10*_TOL):
                raise ValueError('Each opening must fit strictly inside the elliptical boundary.')
            opening = cls(NativeAxes(hole.center,hole.x_axis,hole.y_axis,hole.normal),hole.major,hole.minor)
            openings.append((float(u),float(v),opening,hole))
        openings.sort(key=lambda item:item[:2])
        for index,(u,_,opening,cone) in enumerate(openings):
            for x,_,_,prior in openings[:index]:
                gap = cone.edge.distance_to(prior.edge)
                if (not math.isfinite(gap) or gap <= 10*_TOL or cone.contains_center(prior) or prior.contains_center(cone)):
                    raise ValueError('Openings on an elliptical face must not overlap or touch.')
                if abs(u-x) <= 10*_TOL:
                    raise ValueError('Openings need distinct positions along the ellipse major axis.')
        area = math.pi*(a*b-sum(opening.major*opening.minor for _,_,opening,_ in openings))
        if not math.isclose(face.area,area,rel_tol=1.e-9,abs_tol=_TOL):
            raise ValueError(_INVALID)
        return cls(axes,a,b,tuple(opening for _,_,opening,_ in openings))

    @property
    def scales(self):
        return np.array([self.major,self.minor])

    def point(self, uv):
        return self.axes.center+self.axes.x*float(uv[0])+self.axes.y*float(uv[1])

    def xy(self,world):
        return np.asarray(self.axes.coords(world)[:2],dtype=float)

    def nearest(self, uv):
        """Outside the convex disk the unique KKT multiplier is nonnegative."""
        uv = np.asarray(uv,dtype=float)
        if np.linalg.norm(uv/self.scales) <= 1.:
            for opening in self.openings:
                local = opening.xy(self.point(uv))
                if np.linalg.norm(local/opening.scales) < 1.:
                    return self.xy(opening.point(opening.nearest_inner_rim(local)))
            return uv
        scaled = uv/self.major
        radii = self.scales/self.major
        squares = radii*radii
        limit = float(np.linalg.norm(scaled))
        def constraint(multiplier):
            return float(np.linalg.norm(radii*scaled/(squares+multiplier)))-1.
        try:
            root = brentq(constraint,0.,limit,xtol=1.e-15,rtol=1.e-14)
        except ValueError as exc:
            raise ValueError(_UNCERTIFIED) from exc
        foot = scaled*squares/(squares+root)*self.major
        if abs(float(np.linalg.norm(foot/self.scales))-1.) > 2.e-8:
            raise ValueError(_UNCERTIFIED)
        return foot

    def nearest_inner_rim(self,uv):
        """Unique inner foot except the medial segment of the ellipse."""
        if self.major == self.minor:
            length = float(np.linalg.norm(uv))
            if length <= _TOL:
                raise ValueError('Closest Point is ambiguous at the center of a circular opening.')
            return uv*(self.major/length)
        if np.linalg.norm(uv/self.scales) >= 1.:
            return uv
        a,b = self.major,self.minor
        if abs(uv[1]) <= 1.e-12*max(1.,a):
            if abs(uv[0]) <= a-b*b/a+_TOL:
                raise ValueError('Closest Point is ambiguous along the medial axis of an elliptical opening.')
            return np.array([math.copysign(a,uv[0]),0.])
        scaled = uv/a
        radii = self.scales/a
        squares = radii*radii
        lo = np.nextafter(-squares[1],0.)
        def constraint(multiplier):
            return float(np.linalg.norm(radii*scaled/(squares+multiplier)))-1.
        try:
            root = brentq(constraint,lo,0.,xtol=1.e-15,rtol=1.e-14)
        except ValueError as exc:
            raise ValueError(_UNCERTIFIED) from exc
        foot = scaled*squares/(squares+root)*a
        if abs(float(np.linalg.norm(foot/self.scales))-1.) > 2.e-8:
            raise ValueError(_UNCERTIFIED)
        return foot

    def verify_unique_inner_foot(self,first,delta):
        if self.major == self.minor:
            station = float(np.clip(-(first@delta)/(delta@delta),0.,1.))
            if np.linalg.norm(first+station*delta) <= _TOL:
                raise ValueError('Closest Point is ambiguous at the center of a circular opening.')
            return
        cutoff = self.major-self.minor**2/self.major+_TOL
        if abs(delta[1]) <= _TOL and max(abs(first[1]),abs(first[1]+delta[1])) <= _TOL:
            low,high = sorted((first[0],first[0]+delta[0]))
            ambiguous = low <= cutoff and high >= -cutoff
        elif delta[1] == 0.:
            ambiguous = False
        else:
            station = -first[1]/delta[1]
            ambiguous = 0. <= station <= 1. and abs(first[0]+station*delta[0]) <= cutoff
        if ambiguous:
            raise ValueError('Closest Point is ambiguous along the medial axis of an elliptical opening.')

    def rim_interval(self, start, end, travel):
        a,b = self.scales
        begin,end = (math.atan2(point[1]/b,point[0]/a) for point in (start,end))
        sweep = math.remainder(end-begin,math.tau)
        direction = math.copysign(1.,sweep)
        # Convex metric projection is firmly nonexpansive. Along the source
        # line its dot product with travel cannot decrease. The rim derivative
        # is sinusoidal, so valid endpoints on a sub-half-turn interval
        # certify the one monotone arc, not its complementary route.
        def derivative(angle):
            return direction*(-travel[0]*a*math.sin(angle)+travel[1]*b*math.cos(angle))
        tol = 1.e-10*max(1.,float(np.linalg.norm(travel))*a)
        if abs(sweep) >= math.pi-1.e-10 or min(derivative(begin),derivative(end)) < -tol:
            raise ValueError(_UNCERTIFIED)
        low = begin if sweep > 0. else begin+sweep
        high = low+abs(sweep)
        plane = cad.Plane(self.axes.center,x_dir=self.axes.x,z_dir=self.axes.normal)
        piece = (cad.Edge.make_circle(a,plane,math.degrees(low),math.degrees(high)) if a == b else
                 cad.Edge.make_ellipse(a,b,plane,math.degrees(low),math.degrees(high)))
        return piece if sweep > 0. else piece.reversed()


def nearest_segment_on_elliptic_disk(edge,face,*, pierced=False, allow_elliptic=False):
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
        raise ValueError('Choose a named straight segment for elliptical disk Closest Point.')
    frame = EllipticDisk.from_face(face,pierced=pierced,allow_elliptic=allow_elliptic)
    first,last = (np.asarray(frame.axes.coords(edge.position_at(t))[:2]) for t in (0.,1.))
    delta = last-first
    if not np.isfinite(np.r_[first,last]).all() or np.linalg.norm(delta) <= _TOL:
        raise ValueError('Closest Point on the disk projects the segment to a point, not a curve.')
    # The normalized ellipse equation is a unit circle; its two crossings
    # partition the exact straight interior from the nearest elliptical rim.
    cuts = set(_events(first/frame.scales,delta/frame.scales,1.))
    for opening in frame.openings:
        start,end = (opening.xy(frame.point(point)) for point in (first,last))
        movement = end-start
        opening.verify_unique_inner_foot(start,movement)
        cuts.update(_events(start/opening.scales,movement/opening.scales,1.))
    cuts = sorted(cuts)
    result = []
    for left,right in zip(cuts,cuts[1:]):
        endpoints = [frame.nearest(first+t*delta) for t in (left,right)]
        if np.linalg.norm(endpoints[1]-endpoints[0]) <= _TOL:
            continue
        middle = first+(left+right)*.5*delta
        opening = next((candidate for candidate in frame.openings
                        if np.linalg.norm(candidate.xy(frame.point(middle))/candidate.scales) < 1.),None)
        if opening is not None:
            a,b = (opening.xy(frame.point(point)) for point in endpoints)
            travel = opening.xy(frame.point(last))-opening.xy(frame.point(first))
            piece = opening.rim_interval(a,b,travel)
        elif np.linalg.norm(middle/frame.scales) < 1.:
            piece = cad.Edge.make_line(*(frame.point(point) for point in endpoints))
        else:
            piece = frame.rim_interval(*endpoints,delta)
        if (not piece.is_valid or any((piece.position_at(t)-frame.point(point)).length > 4*_TOL
                                     for t,point in zip((0.,1.),endpoints,strict=True))):
            raise ValueError(_UNCERTIFIED)
        result.append(piece)
    if not result:
        raise ValueError('Closest Point on the disk projects the segment to a point, not a curve.')
    if any((a.position_at(1.)-b.position_at(0.)).length > _TOL for a,b in zip(result,result[1:])):
        raise ValueError(_UNCERTIFIED)
    for t in sorted({*cuts,*((a+b)*.5 for a,b in zip(cuts,cuts[1:]))}):
        source = cad.Vertex(*edge.position_at(t))
        expected = cad.Vertex(*frame.point(frame.nearest(first+t*delta)))
        if (min(piece.distance_to(expected) for piece in result) > _TOL
                or face.distance_to(expected) > _TOL
                or abs(min(piece.distance_to(source) for piece in result)-face.distance_to(source)) > _TOL):
            raise ValueError(_UNCERTIFIED)
    return tuple(result)


def ellipse_boundary_roles(face,edges,*, pierced, allow_elliptic=False):
    frame = EllipticDisk.from_face(face,pierced=pierced,allow_elliptic=allow_elliptic)
    boundaries = (frame,*frame.openings)
    roles = []
    for edge in edges:
        if edge.geom_type == cad.GeomType.LINE:
            roles.append('projected')
            continue
        adaptor = BRepAdaptor_Curve(edge.wrapped)
        if edge.geom_type == cad.GeomType.ELLIPSE:
            conic = adaptor.Ellipse()
            radii = (conic.MajorRadius(),conic.MinorRadius())
        elif edge.geom_type == cad.GeomType.CIRCLE:
            conic = adaptor.Circle()
            radii = (conic.Radius(),conic.Radius())
        else:
            raise ValueError(_UNCERTIFIED)
        center = cad.Vector(conic.Location().Coord())
        matches = [i for i,parent in enumerate(boundaries) if (parent.axes.center-center).length <= _TOL
                   and all(abs(a-b) <= _TOL for a,b in zip(radii,parent.scales,strict=True))]
        if len(matches) != 1:
            raise ValueError('The nearest path no longer identifies one boundary of the elliptical face.')
        index, = matches
        roles.append('ellipse_outer' if index == 0 else f'opening:{index}')
    return roles


def valid_elliptic_roles(types,roles,*, pierced, allow_elliptic=False):
    if not isinstance(roles,list) or len(types) != len(roles) or len(roles) > (11 if pierced else 3):
        return False
    openings = {f'opening:{i}' for i in range(1,MAX_ELLIPTIC_OPENINGS+1)} if pierced else set()
    expected = {'LINE':{'projected'},'ELLIPSE':{'ellipse_outer'} | (openings if allow_elliptic else set()),
                'CIRCLE':openings}
    return all(isinstance(role,str) and role in expected.get(kind,()) for kind,role in zip(types,roles,strict=True))
