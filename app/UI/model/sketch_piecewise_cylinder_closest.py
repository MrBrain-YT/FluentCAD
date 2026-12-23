"""Finite Closest Point on an analytic cylindrical band or sector."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_cylinder_closest import closest_projection_of_oblique_segment


PIECEWISE_CYLINDER_CLOSEST = 'closest_piecewise_cylinder'
PIECEWISE_CYLINDER_ARCHIVE = 528
PIECEWISE_CYLINDER_ROLES = frozenset(f'{u}-{z}' for u in ('start', 'inside', 'end')
                                      for z in ('bottom', 'middle', 'top'))
_MAX_MM = 100_000.
_AMBIGUOUS = 'Closest Point is ambiguous between the two cylindrical sector boundaries.'
_INVALID = 'Could not verify the exact finite cylindrical closest path.'
_AXIS = 'Closest Point is ambiguous where the segment reaches the cylinder axis.'


@dataclass(frozen=True)
class RoundClosestPiece:
    role: str
    domain: tuple
    edge: cad.Edge


@dataclass(frozen=True)
class RoundClosestPath:
    pieces: tuple

    @property
    def roles(self):
        return tuple(piece.role for piece in self.pieces)

    @property
    def edges(self):
        return tuple(piece.edge for piece in self.pieces)


@dataclass(frozen=True)
class _SourceChart:
    _axis_error = _AXIS
    _ambiguous_error = _AMBIGUOUS

    surface: object
    center: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    axis: cad.Vector
    radius: float
    u: tuple
    z: tuple
    full: bool
    first: cad.Vector
    delta: cad.Vector

    @classmethod
    def from_edge(cls, edge, face):
        if not isinstance(edge,cad.Edge) or edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
            raise ValueError('Piecewise Cylindrical Closest Point needs one named straight segment.')
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
        surface = BRepAdaptor_Surface(face.wrapped, True)
        bounds = ((surface.FirstUParameter(), surface.LastUParameter()),
                  (surface.FirstVParameter(), surface.LastVParameter()))
        return cls._from_native(edge,surface,cylinder,cylinder.Radius(),bounds,full)

    @classmethod
    def _from_native(cls,edge,surface,native,radius,bounds,full,*extra):
        if not isinstance(edge,cad.Edge) or edge.geom_type != cad.GeomType.LINE or not edge.is_valid:
            raise ValueError('Finite round Closest Point needs one named straight segment.')
        center = cad.Vector(native.Location().Coord())
        position = native.Position()
        axes = tuple(cad.Vector(direction.Coord()) for direction in (
            position.XDirection(), position.YDirection(), position.Direction()))
        relative = tuple(edge.position_at(t) - center for t in (0., 1.))
        ends = tuple(cad.Vector(*(p.dot(axis) for axis in axes)) for p in relative)
        u,z = bounds
        if (max(abs(z[0]), abs(z[1]), *(p.length for p in relative), radius) > _MAX_MM
                or (ends[1] - ends[0]).length <= 1.e-7):
            raise ValueError('Closest Point exceeds the bounded cylinder or segment range.')
        chart = cls(surface,center,*axes,radius,u,z,full,ends[0],ends[1]-ends[0],*extra)
        radial = cad.Vector(chart.first.X, chart.first.Y, 0.)
        d = cad.Vector(chart.delta.X, chart.delta.Y, 0.)
        square = d.dot(d)
        t = 0. if square == 0. else min(1.,max(0.,-radial.dot(d)/square))
        if (radial+d*t).length <= chart.tolerance:
            raise ValueError(chart._axis_error)
        return chart

    @property
    def tolerance(self):
        return max(1.e-7,1.e-9*self.radius)

    def coordinates(self,t):
        return self.first + self.delta*t

    def world_source(self,t):
        p = self.coordinates(t)
        return self.center+self.x_axis*p.X+self.y_axis*p.Y+self.axis*p.Z

    def _cross_ray(self, angle):
        x,y = math.cos(angle),math.sin(angle)
        initial = x*self.first.Y-y*self.first.X
        change = x*self.delta.Y-y*self.delta.X
        return x,y,initial,change

    def _ray_hits(self, angle):
        x,y,initial,change = self._cross_ray(angle)
        tol = self.tolerance
        # A collinear segment cannot reverse across the axis (certified above).
        if abs(change) <= 1.e-14:
            return (0.,1.) if abs(initial) <= tol and self.first.X*x+self.first.Y*y > 0. else ()
        t = -initial/change
        station = self.coordinates(min(1.,max(0.,t)))
        if not -1.e-12 <= t <= 1.+1.e-12 or x*station.X+y*station.Y <= 0.:
            return ()
        return (min(1.,max(0.,t)),)

    def _angular_events(self):
        cuts = [0.,1.]
        if not self.full:
            missing_mid = self.u[0] - .5*(math.tau-(self.u[1]-self.u[0]))
            if self._ray_hits(missing_mid):
                raise ValueError(self._ambiguous_error)
            # Guard numerically near a boundary-tie ray at an endpoint too.
            x,y,_,_ = self._cross_ray(missing_mid)
            for p in (self.first,self.first+self.delta):
                if x*p.X+y*p.Y > 0. and abs(x*p.Y-y*p.X) <= self.tolerance:
                    raise ValueError(self._ambiguous_error)
            for edge in self.u:
                cuts.extend(self._ray_hits(edge))
        return cuts

    def events(self):
        cuts = self._angular_events()
        if abs(self.delta.Z) > 1.e-14:
            cuts.extend(t for rim in self.z if 0.<(t:=(rim-self.first.Z)/self.delta.Z)<1.)
        return _merged_events(cuts)

    def closest_uv(self,t):
        angle,angular = self._angle(t)
        height = self.coordinates(t).Z
        axial = 'middle'
        if height <= self.z[0]:
            height,axial = self.z[0],'bottom'
        elif height >= self.z[1]:
            height,axial = self.z[1],'top'
        return angle,height,angular,axial

    def _angle(self,t):
        point = self.coordinates(t)
        angle = math.atan2(point.Y,point.X)
        angular = 'inside'
        if not self.full:
            cut = self.u[0]-.5*(math.tau-(self.u[1]-self.u[0]))
            angle = cut+(angle-cut)%math.tau
            if angle <= self.u[0]:
                angle,angular = self.u[0],'start'
            elif angle >= self.u[1]:
                angle,angular = self.u[1],'end'
        return angle,angular

    def foot(self,t):
        u,z,_,_ = self.closest_uv(t)
        return cad.Vector(self.surface.Value(u,z).Coord())


def _merged_events(cuts):
    unique = []
    for t in sorted(cuts):
        if not unique or t-unique[-1] > 4.e-13:
            unique.append(t)
        elif t == 1.:
            unique[-1]=1.
    return unique


def _piece(chart, face, a, b):
    # All support boundary intersections have already been solved on the
    # source interval. A midpoint identifies the exact active clamp set.
    midpoint = (a+b)*.5
    _,_,angular,axial = chart.closest_uv(midpoint)
    start, middle, end = (chart.foot(t) for t in (a,midpoint,b))
    tol = chart.tolerance
    r0,d = chart.first,chart.delta
    constant_angle = abs(r0.X*d.Y-r0.Y*d.X) <= 1.e-14 or angular != 'inside'
    constant_z = abs(d.Z) <= 1.e-14 or axial != 'middle'
    if constant_angle and constant_z:
        if max((middle-start).length,(end-start).length) > tol:
            raise ValueError(_INVALID)
        return None
    if (end-start).length <= tol:
        raise ValueError(_INVALID)
    if constant_angle:
        result = cad.Edge.make_line(start,end)
    elif constant_z:
        result = cad.Edge.make_three_point_arc(start,middle,end)
    else:
        source = cad.Edge.make_line(chart.world_source(a),chart.world_source(b))
        result = closest_projection_of_oblique_segment(source,face)
    if (not result.is_valid or result.is_closed or (result.position_at(0.)-start).length > tol
            or (result.position_at(1.)-end).length > tol
            or result.distance_to(cad.Vertex(*middle)) > tol):
        raise ValueError(_INVALID)
    return RoundClosestPiece(f'{angular}-{axial}',(a,b),result)


def closest_piecewise_cylinder(edge, face):
    """Build the exact continuous ordered image; ambiguous sheets fail closed."""
    chart = _SourceChart.from_edge(edge,face)
    events = chart.events()
    rows = (_piece(chart,face,a,b) for a,b in zip(events[:-1],events[1:],strict=True))
    pieces = tuple(row for row in rows if row is not None)
    if not pieces:
        raise ValueError('The segment projects to a single cylindrical point.')
    roles = tuple(row.role for row in pieces)
    if len(set(roles)) != len(roles) or len(pieces)>5:
        raise ValueError(_INVALID)
    for first,last in zip(pieces,pieces[1:]):
        if (first.edge.position_at(1.)-last.edge.position_at(0.)).length > chart.tolerance:
            raise ValueError(_INVALID)
    if not cad.Wire(tuple(row.edge for row in pieces)).is_valid:
        raise ValueError(_INVALID)
    return RoundClosestPath(pieces)
