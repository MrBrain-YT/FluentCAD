"""Finite Closest Point of an oblique line on a regular conical face."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.Geom import Geom_BezierCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfReal
from scipy.optimize import brentq

from UI.model.conical_surface_offset import conical_sector
from UI.model.curve_spans import make_curve_edge
from UI.model.sketch_cylinder_closest import _polynomial_to_bernstein
from UI.model.sketch_piecewise_cylinder_closest import _SourceChart, _merged_events, RoundClosestPiece, RoundClosestPath


PIECEWISE_CONE_CLOSEST = 'closest_piecewise_cone'
PIECEWISE_CONE_ARCHIVE = 529
_CONE_ERROR = 'Could not verify the exact finite conical closest path.'
_CONE_POINT = 'The segment projects to a single conical point.'
PIECEWISE_CONE_MAX_PIECES = 9


@dataclass(frozen=True)
class _ConeChart(_SourceChart):
    _axis_error = 'Closest Point is ambiguous where the segment reaches the cone axis.'
    _ambiguous_error = 'Closest Point is ambiguous between the two conical sector boundaries.'

    base_radius: float
    sine: float
    cosine: float

    @classmethod
    def from_edge(cls,edge,face):
        cone,(u0,u1,v0,v1),radii,_,full,_ = conical_sector(face)
        surface = BRepAdaptor_Surface(face.wrapped, True)
        sine,cosine = math.sin(cone.SemiAngle()),math.cos(cone.SemiAngle())
        if not 1.e-8 < abs(sine) < 1. or cosine < 1.e-5 or max(radii)>1.e5:
            raise ValueError('Choose a bounded nondegenerate cone away from its apex.')
        return cls._from_native(edge,surface,cone,max(radii),((u0,u1),(v0,v1)),full,
                                cone.RefRadius(),sine,cosine)

    def generator_station(self,t,angular):
        p = self.coordinates(t)
        if angular == 'inside':
            radius = math.hypot(p.X,p.Y)
        else:
            at = self.u[0] if angular == 'start' else self.u[1]
            radius = math.cos(at)*p.X+math.sin(at)*p.Y
        # The chosen radial half-plane minimizes distance for *every*
        # candidate positive target radius. Its remaining minimizer is one
        # orthogonal projection onto the unit-speed generator, then a clamp.
        return self.cosine*p.Z+self.sine*(radius-self.base_radius)

    def closest_uv(self,t):
        u,angular = self._angle(t)
        v = self.generator_station(t,angular)
        if v <= self.z[0]:
            return u,self.z[0],angular,'bottom'
        if v >= self.z[1]:
            return u,self.z[1],angular,'top'
        return u,v,angular,'middle'

    @property
    def radial_delta(self):
        return cad.Vector(self.delta.X,self.delta.Y,0.)

    def critical_station(self):
        d = self.radial_delta
        speed = d.length
        if speed <= 1.e-12:
            return None
        ray = d/speed
        p = cad.Vector(self.first.X,self.first.Y,0.)
        x = p.dot(ray)
        gap = (p-ray*x).length
        if gap <= 1.e-12:
            return None  # the axis check ensures this line never changes half-ray
        desired = -self.cosine*self.delta.Z/(self.sine*speed)
        if not -1.<desired<1.:
            return None
        # v'(t) = c z' + s |d| x/hypot(x,gap);
        # that ratio is strictly increasing, hence at most one stationary event.
        along = gap*desired/math.sqrt((1.-desired)*(1.+desired))
        return (along-x)/speed

    def intervals(self):
        angular_cuts = _merged_events(self._angular_events())
        result = []
        critical = self.critical_station()
        for start,end in zip(angular_cuts[:-1],angular_cuts[1:],strict=True):
            angular = self._angle((start+end)*.5)[1]
            monotone = [start,end]
            if angular == 'inside' and critical is not None and start < critical < end:
                monotone.insert(1,critical)
            cuts = list(monotone)
            for low,high in zip(monotone[:-1],monotone[1:],strict=True):
                values = self.generator_station(low,angular),self.generator_station(high,angular)
                for rim in self.z:
                    residual = values[0]-rim,values[1]-rim
                    if residual[0]*residual[1]<0.:
                        root = brentq(lambda t:self.generator_station(t,angular)-rim,low,high,xtol=5.e-15)
                        if abs(self.generator_station(root,angular)-rim)>self.tolerance*.05:
                            raise ValueError(_CONE_ERROR)
                        cuts.append(root)
            unique = _merged_events(cuts)
            for a,b in zip(unique[:-1],unique[1:],strict=True):
                _,_,role,axial = self.closest_uv((a+b)*.5)
                label = role,axial
                if result and result[-1][2]==label:
                    result[-1] = result[-1][0],b,label  # a tangent event doesn't split a native piece
                else:
                    result.append((a,b,label))
        return result


def _convolve(p,q):
    order = len(p)+len(q)-2
    return tuple(math.fsum(a*b for j,a in enumerate(p) for k,b in enumerate(q) if j+k==i)
                 for i in range(order+1))


def _conic_side_edge(chart,a,b):
    # Source projected to the cylinder-axis plane is a straight line at
    # distance gap from the axis. In its polar frame, x = gap*tan(theta).
    # Substituting u = tan(theta/2) writes its radius and axial station
    # over D=1-u². After applying the exact cone-generator projection and
    # multiplying by C=1+u², the surface curve has quartic weights D*C.
    direction = chart.radial_delta
    speed = direction.length
    if speed <= 1.e-12:
        raise ValueError(_CONE_ERROR)
    transverse = direction/speed
    first = cad.Vector(chart.first.X,chart.first.Y,0.)
    offset = first.dot(transverse)
    foot = first-transverse*offset
    gap = foot.length
    if gap <= chart.tolerance:
        raise ValueError(_CONE_ERROR)
    z_rate = chart.delta.Z/speed
    v_const = chart.cosine*(chart.first.Z-z_rate*offset)-chart.sine*chart.base_radius
    v_num = (v_const+chart.sine*gap,2.*chart.cosine*z_rate*gap,-v_const+chart.sine*gap)
    r_num = tuple(chart.base_radius*c+chart.sine*v for c,v in zip((1.,0.,-1.),v_num,strict=True))
    radial_base = chart.x_axis*(foot.X/gap)+chart.y_axis*(foot.Y/gap)
    tangent_base = chart.x_axis*transverse.X+chart.y_axis*transverse.Y
    x_num = _convolve(r_num,(1.,0.,-1.))
    y_num = _convolve(r_num,(0.,2.,0.))
    z_num = _convolve(v_num,(1.,0.,1.))
    numerator = tuple(radial_base*x+tangent_base*y+chart.axis*(chart.cosine*z)
                      for x,y,z in zip(x_num,y_num,z_num,strict=True))
    first_u,last_u = (math.tan(.5*math.atan2(offset+speed*t,gap)) for t in (a,b))
    bezier = _polynomial_to_bernstein(numerator,first_u,last_u)
    poles, weights = TColgp_Array1OfPnt(1,5),TColStd_Array1OfReal(1,5)
    for i, weighted in enumerate(bezier):
        w = 1.-first_u**(4-i)*last_u**i
        if not math.isfinite(w) or w<1.e-5:
            raise ValueError(_CONE_ERROR)
        pole = weighted/w
        if not math.isfinite(pole.length) or pole.length>1.e6:
            raise ValueError(_CONE_ERROR)
        poles.SetValue(i+1,(chart.center+pole).to_pnt())
        weights.SetValue(i+1,w)
    return make_curve_edge(Geom_BezierCurve(poles,weights))


def _piece(chart,a,b,label):
    angular, axial = label
    first,middle,last = (chart.foot(t) for t in (a,(a+b)*.5,b))
    initial,d = chart.first,chart.delta
    radial_unchanged = abs(initial.X*d.Y-initial.Y*d.X) <= 1.e-14 or angular!='inside'
    if (first-last).length <= chart.tolerance:
        u = chart.closest_uv((a+b)*.5)[0]
        affine_rate = chart.cosine*d.Z+chart.sine*(math.cos(u)*d.X+math.sin(u)*d.Y)
        constant_generator = axial != 'middle' or abs(affine_rate) <= 1.e-12
        if radial_unchanged and constant_generator and (first-middle).length<=chart.tolerance:
            return None
        raise ValueError(_CONE_ERROR)
    if radial_unchanged:
        result = cad.Edge.make_line(first,last)
    elif axial!='middle':
        result = cad.Edge.make_three_point_arc(first,middle,last)
    else:
        result = _conic_side_edge(chart,a,b)
    if (not result.is_valid or result.is_closed or (result.position_at(0.)-first).length>chart.tolerance
            or (result.position_at(1.)-last).length>chart.tolerance
            or result.distance_to(cad.Vertex(*middle))>chart.tolerance):
        raise ValueError(_CONE_ERROR)
    return RoundClosestPiece(f'{angular}-{axial}',(a,b),result)


def closest_piecewise_cone(edge,face):
    chart = _ConeChart.from_edge(edge,face)
    pieces = tuple(row for a,b,label in chart.intervals() if (row:=_piece(chart,a,b,label)) is not None)
    if not pieces:
        raise ValueError(_CONE_POINT)
    if len(pieces)>PIECEWISE_CONE_MAX_PIECES or any((left.edge.position_at(1.)-right.edge.position_at(0.)).length>chart.tolerance
                              for left,right in zip(pieces,pieces[1:])):
        raise ValueError(_CONE_ERROR)
    if not cad.Wire(tuple(row.edge for row in pieces)).is_valid:
        raise ValueError(_CONE_ERROR)
    return RoundClosestPath(pieces)
