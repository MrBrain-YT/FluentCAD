"""Finite line-to-sphere projection as exact great-circle and trim arcs."""
from dataclasses import dataclass
import math

import build123d as cad
from scipy.optimize import brentq

from UI.model.round_surface_thicken import round_wall
from UI.model.sketch_piecewise_cylinder_closest import _SourceChart, _merged_events, RoundClosestPiece, RoundClosestPath
from UI.model.sketch_trimmed_round_closest import _curve_arc


PIECEWISE_SPHERE_CLOSEST = 'closest_piecewise_sphere'
PIECEWISE_SPHERE_ARCHIVE = 531
PIECEWISE_SPHERE_MAX_PIECES = 9
_INVALID = 'Could not verify the exact finite spherical closest path.'
_POLE = 'Closest Point is ambiguous where the segment reaches the spherical pole direction.'
_RIMS = 'Closest Point is ambiguous between the two spherical latitude rims.'
_EMPTY = 'The segment projects to a single spherical point.'


@dataclass(frozen=True)
class _SphereChart(_SourceChart):
    _axis_error = _POLE
    _ambiguous_error = 'Closest Point is ambiguous between the two spherical longitude boundaries.'

    @classmethod
    def from_edge(cls,edge,face):
        wall=round_wall(face)
        if wall.kind!=cad.GeomType.SPHERE:
            raise ValueError('Choose a regular finite spherical face without additional cuts.')
        u0,u1,v0,v1=wall.limits
        full=abs(u1-u0-math.tau)<=1.e-9
        return cls._from_native(edge,wall.adaptor,wall.adaptor.Sphere(),wall.radius,((u0,u1),(v0,v1)),full)

    def effective_radius(self,t,angular):
        p=self.coordinates(t)
        if angular=='inside':
            return math.hypot(p.X,p.Y)
        u=self.u[0] if angular=='start' else self.u[1]
        return math.cos(u)*p.X+math.sin(u)*p.Y

    def _rim_preference(self,t,angular):
        low,high=self.z
        depth=self.effective_radius(t,angular)
        height=self.coordinates(t).Z
        # The pole/longitude trim candidate maximizing a linear form over
        # latitude is an endpoint when the meridian depth is negative.
        # Difference of their support values is affine for a fixed longitude.
        return (math.cos(high)-math.cos(low))*depth+(math.sin(high)-math.sin(low))*height

    def closest_uv(self,t):
        u,angular=self._angle(t)
        depth=self.effective_radius(t,angular)
        height=self.coordinates(t).Z
        if depth<0.:
            rim=self._rim_preference(t,angular)
            if abs(rim)<=self.tolerance*.05:
                raise ValueError(_RIMS)
            return (u,self.z[0],angular,'bottom') if rim<0. else (u,self.z[1],angular,'top')
        if math.hypot(depth,height)<=self.tolerance*.05:
            raise ValueError(_RIMS)
        v=math.atan2(height,depth)
        if v<=self.z[0]:
            return u,self.z[0],angular,'bottom'
        if v>=self.z[1]:
            return u,self.z[1],angular,'top'
        return u,v,angular,'middle'

    def _latitude(self,t,angular):
        return math.atan2(self.coordinates(t).Z,max(0.,self.effective_radius(t,angular)))

    def _latitude_turn(self):
        p,d=self.first,self.delta
        q=p.X*p.X+p.Y*p.Y
        product=p.X*d.X+p.Y*d.Y
        norm=d.X*d.X+d.Y*d.Y
        a=q*d.Z-p.Z*product
        b=product*d.Z-p.Z*norm
        # Multiply the latitude derivative numerator by the positive
        # horizontal radius. Terms in t² cancel: a + b t remains.
        return -a/b if abs(b)>1.e-15 else None

    def _depth_parts(self,first,last,angular):
        if angular=='inside':
            return (first,last)
        a,b=(self.effective_radius(t,angular) for t in (first,last))
        if a*b<0.:
            t=first+(last-first)*(-a)/(b-a)
            if abs(self.coordinates(t).Z)<=self.tolerance:
                raise ValueError(_RIMS)
            return first,t,last
        if any(abs(v)<=self.tolerance and abs(self.coordinates(t).Z)<=self.tolerance
               for t,v in ((first,a),(last,b))):
            raise ValueError(_RIMS)
        return first,last

    def _latitude_cuts(self,first,last,angular,turn):
        if self.effective_radius((first+last)*.5,angular)<0.:
            a,b=(self._rim_preference(t,angular) for t in (first,last))
            if a*b<=0. or min(abs(a),abs(b))<=self.tolerance*.05:
                raise ValueError(_RIMS)
            return first,last
        monotone=[first,last]
        if angular=='inside' and turn is not None and first<turn<last:
            monotone.insert(1,turn)
        cuts=list(monotone)
        for low,high in zip(monotone[:-1],monotone[1:],strict=True):
            for rim in self.z:
                start,finish=self._latitude(low,angular)-rim,self._latitude(high,angular)-rim
                if start*finish<0.:
                    event=brentq(lambda t:self._latitude(t,angular)-rim,low,high,xtol=5.e-15)
                    if abs(self._latitude(event,angular)-rim)>1.e-8:
                        raise ValueError(_INVALID)
                    cuts.append(event)
        return _merged_events(cuts)

    def intervals(self):
        angular_cuts=_merged_events(self._angular_events())
        turn=self._latitude_turn()
        result=[]
        for start,end in zip(angular_cuts[:-1],angular_cuts[1:],strict=True):
            angular=self._angle((start+end)*.5)[1]
            sign_cuts=self._depth_parts(start,end,angular)
            for low,high in zip(sign_cuts[:-1],sign_cuts[1:],strict=True):
                cuts=self._latitude_cuts(low,high,angular,turn)
                for a,b in zip(cuts[:-1],cuts[1:],strict=True):
                    _,_,which,axial=self.closest_uv((a+b)*.5)
                    role=which,axial
                    if result and result[-1][2]==role:
                        result[-1]=result[-1][0],b,role
                    else:
                        result.append((a,b,role))
        return result

    def ray(self,u):
        return self.x_axis*math.cos(u)+self.y_axis*math.sin(u)


def _piece(chart,a,b,role):
    angular,axial=role
    u0,v0,_,_=chart.closest_uv(a)
    u1,v1,_,_=chart.closest_uv(b)
    middle=chart.foot((a+b)*.5)
    first,last=chart.foot(a),chart.foot(b)
    width=math.remainder(u1-u0,math.tau)
    tol=chart.tolerance
    if (first-last).length<=tol:
        radial0=cad.Vector(chart.first.X,chart.first.Y,0.)
        delta=cad.Vector(chart.delta.X,chart.delta.Y,0.)
        fixed_azimuth=angular!='inside' or radial0.cross(delta).length<=1.e-12
        full_direction=chart.first.cross(chart.delta).length<=1.e-12
        true_plateau=(axial!='middle' and (fixed_azimuth or abs(math.cos(v0))*chart.radius<=tol)
                      or angular=='inside' and full_direction
                      or angular!='inside' and abs(v1-v0)<=1.e-13)
        if true_plateau and (first-middle).length<=tol:
            return None
        raise ValueError(_INVALID)
    if axial!='middle':
        center=chart.center+chart.axis*(chart.radius*math.sin(v0))
        result=_curve_arc(center,chart.x_axis,chart.y_axis,chart.radius*math.cos(v0),u0,width,tol)
    elif angular!='inside':
        result=_curve_arc(chart.center,chart.ray(u0),chart.axis,chart.radius,v0,v1-v0,tol)
    else:
        start=(first-chart.center).normalized()
        end=(last-chart.center).normalized()
        cross=start.cross(end)
        if cross.length<=1.e-12:
            raise ValueError(_INVALID)
        tangent=cross.normalized().cross(start)
        span=math.atan2(cross.length,start.dot(end))
        result=_curve_arc(chart.center,start,tangent,chart.radius,0.,span,tol)
    if ((first-result.position_at(0.)).length>tol or (last-result.position_at(1.)).length>tol
            or result.distance_to(cad.Vertex(*middle))>tol):
        raise ValueError(_INVALID)
    return RoundClosestPiece(f'{angular}-{axial}',(a,b),result)


def closest_piecewise_sphere(edge,face):
    chart=_SphereChart.from_edge(edge,face)
    pieces=tuple(result for a,b,role in chart.intervals() if (result:=_piece(chart,a,b,role)) is not None)
    if not pieces:
        raise ValueError(_EMPTY)
    if len(pieces)>PIECEWISE_SPHERE_MAX_PIECES or any(
            (left.edge.position_at(1.)-right.edge.position_at(0.)).length>chart.tolerance
            for left,right in zip(pieces,pieces[1:])):
        raise ValueError(_INVALID)
    if not cad.Wire(tuple(row.edge for row in pieces)).is_valid:
        raise ValueError(_INVALID)
    return RoundClosestPath(pieces)
