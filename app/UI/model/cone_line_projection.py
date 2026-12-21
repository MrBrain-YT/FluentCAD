"""Exact first forward native conics from straight sources on regular cone sectors.

The authored segment parameter remains finite. Axial, transverse and bounded
oblique directions give a quadratic radical. Critical trim/sign events are
solved along the whole source interval, not inferred from arbitrary ray samples.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.Standard import Standard_Failure

from UI.model.conical_surface_offset import conical_sector
from UI.model.round_surface_support import support_of
from UI.model.sketch_round_vector import _angular_eligibility, _normalized_ray

CONE_VECTOR_SPLIT = 'split_vector_cone_lines'
CONE_VECTOR_SPLIT_VERSION = 306
VECTOR_CONE_AXIAL = 'vector_axial_cone'
VECTOR_CONE_NEAR = 'vector_near_cone'
VECTOR_CONE_FAR = 'vector_far_cone'
VECTOR_CONE_MODES = (VECTOR_CONE_AXIAL,VECTOR_CONE_NEAR,VECTOR_CONE_FAR)
CONE_VECTOR_LINK_VERSION = 307
_TOL = 1.e-7
_MAX = 1.e5


@dataclass(frozen=True)
class Affine:
    start: float
    speed: float

    @classmethod
    def from_ends(cls, first,last):
        return cls(first,last-first)

    def at(self,t):
        return self.start+self.speed*t


@dataclass(frozen=True)
class Quadratic:
    constant: float
    slope: float
    curve: float

    def at(self,t):
        return self.constant+(self.slope+self.curve*t)*t

    def __sub__(self,other):
        return Quadratic(self.constant-other.constant,self.slope-other.slope,self.curve-other.curve)

    @classmethod
    def squares(cls,*axes):
        return cls(sum(axis.start**2 for axis in axes),
                   sum(2.*axis.start*axis.speed for axis in axes),
                   sum(axis.speed**2 for axis in axes))

    def roots(self):
        c,b,a = self.constant,self.slope,self.curve
        scale = max(abs(a),abs(b),abs(c))
        if not scale:
            return ()
        if abs(a)/scale<=1.e-14:
            return (-c/b,) if abs(b)/scale>1.e-14 else ()
        discriminant = b*b-4.*a*c
        if discriminant<0.:
            return ()
        q = -.5*(b+math.copysign(math.sqrt(discriminant),b))
        return (q/a,c/q) if q else (0.,)

    def extrema(self):
        stationary = -self.slope/(2.*self.curve) if self.curve else -1.
        values = [self.at(t) for t in (0.,1.,stationary) if 0.<=t<=1.]
        return min(values),max(values)


@dataclass(frozen=True)
class Radical:
    linear: Affine
    scale: float
    terms: Quadratic

    def __call__(self,t):
        return self.linear.at(t)+self.scale*math.sqrt(max(0.,self.terms.at(t)))

    def plus(self,other):
        if self.terms != other.terms:
            raise ValueError('Cone projection intervals do not share one exact discriminant.')
        return Radical(Affine(self.linear.start+other.linear.start,self.linear.speed+other.linear.speed),
                       self.scale+other.scale,self.terms)

    def times(self,value):
        return Radical(Affine(self.linear.start*value,self.linear.speed*value),self.scale*value,self.terms)

    def above(self,threshold=0.):
        return self.plus(Radical(Affine(-threshold,0.),0.,self.terms))

    def event_roots(self,tolerance):
        # The exact crossing polynomial is quadratic. Keep only crossings
        # on the chosen oriented root; reject ill-conditioned edge cases.
        axis = self.linear
        if not self.scale:
            if not axis.speed:
                return ()
            value=-axis.start/axis.speed
            return (value,) if 0.<value<1. else ()
        s2 = self.scale**2
        q = self.terms
        equation = Quadratic.squares(axis)-Quadratic(s2*q.constant,s2*q.slope,s2*q.curve)
        roots=[]
        for t in equation.roots():
            if 0.<t<1.:
                a = axis.at(t)
                b = self.scale*math.sqrt(q.at(t))
                if (a*b<0. or abs(a)+abs(b)<=tolerance) and abs(a+b)<=max(tolerance,1.e-9*(abs(a)+abs(b))):
                    roots.append(t)
        return tuple(sorted(set(roots)))

    def extrema(self):
        # Roots of g'(t)=0 also satisfy this quadratic. Extraneous roots
        # from squaring are harmless: every value evaluated is still on
        # the authored interval, and all actual extrema remain included.
        q = self.terms
        coefficient = (2.*self.linear.speed)**2
        derivative = Quadratic.squares(Affine(self.scale*q.slope,self.scale*2.*q.curve))
        critical = derivative-Quadratic(coefficient*q.constant,coefficient*q.slope,coefficient*q.curve)
        values = [self(t) for t in (0.,1.,*critical.roots()) if 0.<=t<=1.]
        return min(values),max(values)


def _trim_angles(debut,sweep,first,last,radius,full,tol):
    return _angular_eligibility(debut,debut+sweep,first,last,full,tol/radius)


def _axial(edge,cone,ray,u0,u1,full,tol):
    frame=cone.plane(0.)
    a,b=(frame.to_local_coords(edge.position_at(t)) for t in (0.,1.))
    x,y,z = (Affine.from_ends(tuple(a)[i],tuple(b)[i]) for i in range(3))
    radicand = Quadratic.squares(x,y)
    rmin,rmax=radicand.extrema()
    if rmin<=tol**2:
        raise ValueError('An axial projection reaches the cone axis or touches the apex.')
    low,high=sorted(((math.sqrt(r)-cone.base_radius)/cone.slope for r in (rmin,rmax)))
    if low<cone.start-tol or high>cone.end+tol:
        raise ValueError('The axial projection leaves the selected cone end trims.')
    start=math.atan2(a.Y,a.X)
    sweep=math.atan2(a.X*b.Y-a.Y*b.X,a.X*b.X+a.Y*b.Y)
    if not _trim_angles(start,sweep,u0,u1,math.sqrt(rmin),full,tol)[0]:
        raise ValueError('The axial projection leaves the selected cone sector.')
    signed=ray.dot(cone.axis)
    travel=Radical(Affine((-cone.base_radius/cone.slope-z.start)*signed,-z.speed*signed),
                    signed/cone.slope,radicand)
    lo,hi=travel.extrema()
    if lo< -tol:
        raise ValueError('The authored segment does not project wholly forward to the cone.')
    def hit(t):
        return edge.position_at(t)+ray*max(0.,travel(t))
    return hit,hi,VECTOR_CONE_AXIAL


def _transverse(edge,cone,ray,u0,u1,full,tol):
    side=cone.axis.cross(ray).normalized()
    first,last=(edge.position_at(t)-cone.center for t in (0.,1.))
    x,y,z=(Affine.from_ends(first.dot(direction),last.dot(direction)) for direction in (ray,side,cone.axis))
    span=sorted((z.start,z.at(1.)))
    if span[0]<cone.start-tol or span[1]>cone.end+tol:
        raise ValueError('The transverse projection leaves the selected cone end trims.')
    radius=Affine(cone.radius(z.start),cone.slope*z.speed)
    rmin=min(radius.start,radius.at(1.))
    delta=Quadratic.squares(radius)-Quadratic.squares(y)
    if delta.extrema()[0]<=tol**2 or rmin<=tol:
        raise ValueError('A transverse ray grazes or misses the cone.')
    azimuth=math.atan2(ray.dot(cone.axis.cross(cone.x_axis)),ray.dot(cone.x_axis))
    theta=[math.asin(y.at(t)/radius.at(t)) for t in (0.,1.)]
    for sign in (-1.,1.):
        a,b=[azimuth+(angle if sign>0 else math.pi-angle) for angle in theta]
        inside,overlap=_trim_angles(a,b-a,u0,u1,rmin,full,tol)
        travel=Radical(Affine(-x.start,-x.speed),sign,delta)
        lo,hi=travel.extrema()
        if inside and lo>=-tol:
            def hit(t):
                return edge.position_at(t)+ray*max(0.,travel(t))
            return hit,hi,VECTOR_CONE_NEAR if sign<0. else VECTOR_CONE_FAR
        if overlap and hi>=-tol:
            raise ValueError('The first forward hit changes branch or leaves the selected cone sector.')
    raise ValueError('No forward line projection reaches the selected cone sector.')


def _oblique_branches(edge,cone,ray,tol):
    frame=cone.plane(0.)
    a,b=(tuple(frame.to_local_coords(edge.position_at(t))) for t in (0.,1.))
    x,y,z=(Affine.from_ends(a[i],b[i]) for i in range(3))
    dx,dy,dz=(ray.dot(axis) for axis in (frame.x_dir,frame.y_dir,frame.z_dir))
    radius=Affine(cone.radius(z.start),cone.slope*z.speed)
    m=cone.slope*dz
    aa=dx*dx+dy*dy-m*m
    if abs(aa)<=1.e-8*max(1.,dx*dx+dy*dy,m*m):
        raise ValueError('The oblique ray is too close to a cone generator for an unambiguous exact section.')
    bb=Affine(2.*(x.start*dx+y.start*dy-radius.start*m),2.*(x.speed*dx+y.speed*dy-radius.speed*m))
    cc=Quadratic.squares(x,y)-Quadratic.squares(radius)
    discriminant=Quadratic.squares(bb)-Quadratic(4.*aa*cc.constant,4.*aa*cc.slope,4.*aa*cc.curve)
    least,_=discriminant.extrema()
    if least<=tol**2:
        raise ValueError('An oblique ray grazes or misses the cone within the projected line interval.')
    basis=Affine(-bb.start/(2.*aa),-bb.speed/(2.*aa))
    return (x,y,z),(dx,dy,dz),(
        Radical(basis,-.5/abs(aa),discriminant),
        Radical(basis,.5/abs(aa),discriminant),
    )


def _trim_state(transforms,direction,travel,cone,u0,u1,full,tol):
    axes=[travel.times(component).plus(Radical(affine,0.,travel.terms))
          for affine,component in zip(transforms,direction,strict=True)]
    x,y,z=axes
    # Radial trim comparisons in the cone UV frame. For a wide sector
    # greater than 180 degrees use the union, not the intersection, of
    # the two oriented halfplanes.
    lower_side = y.times(math.cos(u0)).plus(x.times(-math.sin(u0)))
    upper_side = x.times(math.sin(u1)).plus(y.times(-math.cos(u1)))
    axial = (z.above(cone.start-tol),z.times(-1.).above(-cone.end-tol),travel.above(-tol))
    sides = () if full else (lower_side.above(-tol),upper_side.above(-tol))
    conditions=axial+sides
    roots=sorted({0.,1.,*(t for constraint in conditions for t in constraint.event_roots(tol*.02))})
    midpoints=[a+(b-a)*.5 for a,b in zip(roots,roots[1:]) if b>a]
    def contains(t):
        if any(condition(t)<-tol*.02 for condition in axial):
            return False
        if not sides:
            return True
        matches=(constraint(t)>=-tol*.02 for constraint in sides)
        return all(matches) if u1-u0<=math.pi else any(matches)
    coverage=[contains(t) for t in (*roots,*midpoints)]
    return all(coverage),any(coverage)


def _oblique(source,cone,ray,u0,u1,full,tol):
    transforms,direction,branches=_oblique_branches(source,cone,ray,tol)
    for mode,travel in zip((VECTOR_CONE_NEAR,VECTOR_CONE_FAR),branches,strict=True):
        complete,part=_trim_state(transforms,direction,travel,cone,u0,u1,full,tol)
        if complete:
            def hit(t):
                return source.position_at(t)+ray*max(0.,travel(t))
            return hit,travel.extrema()[1],mode
        if part:
            raise ValueError('The first oblique cone hit changes branch or leaves the selected trim.')
    raise ValueError('No forward oblique projection reaches the selected cone sector.')


def _native_conic(face,source,ray,hit,maximum,tolerance):
    origin,end=(source.position_at(t) for t in (0.,1.))
    extent = max(maximum+tolerance*20.,tolerance*50.)
    # Start slightly before the source and end beyond the proved farthest
    # hit. Already-on-support endpoints are allowed without a zero-area curtain.
    back = ray*(tolerance*20.)
    curtain = cad.Face.extrude(cad.Edge.make_line(origin-back,end-back),ray*(extent+back.length))
    detached = BRepBuilderAPI_Copy(face.wrapped,True,False)
    if not detached.IsDone() or detached.Shape().IsNull():
        raise ValueError('Could not isolate the native cone before producing its exact section.')
    section = BRepAlgoAPI_Section(detached.Shape(),curtain.wrapped,False)
    section.SetNonDestructive(True)
    section.ComputePCurveOn1(True)
    section.Approximation(False)
    section.Build()
    if not section.IsDone() or section.Shape().IsNull():
        raise ValueError('Could not create an exact native cone section from the selected line.')
    start,middle,stop=(hit(t) for t in (0.,.5,1.))
    candidates=[]
    kinds=(cad.GeomType.LINE,cad.GeomType.CIRCLE,cad.GeomType.ELLIPSE,cad.GeomType.PARABOLA,cad.GeomType.HYPERBOLA)
    for curve in cad.Compound(section.Shape()).edges():
        if not curve.is_valid or curve.is_closed or curve.geom_type not in kinds or curve.length<=tolerance:
            continue
        a,b=(curve.position_at(t) for t in (0.,1.))
        if (a-start).length>tolerance*5. or (b-stop).length>tolerance*5.:
            if (b-start).length>tolerance*5. or (a-stop).length>tolerance*5.:
                continue
            curve=curve.reversed()
        if curve.distance_to(cad.Vertex(*tuple(middle)))<=tolerance*5.:
            candidates.append(curve)
    if len(candidates)!=1:
        raise ValueError('The cone projection crosses a seam or does not yield one unambiguous exact conic.')
    return candidates[0]


def project_line_along_vector_to_cone(edge,face,direction,*,expected_mode=None,with_mode=False):
    if (not isinstance(edge,cad.Edge) or edge.geom_type!=cad.GeomType.LINE or not edge.is_valid
            or face.geom_type!=cad.GeomType.CONE):
        raise ValueError('Cone Along Vector accepts a straight segment and a regular conical side.')
    cone=support_of(face)
    native,angles,_,_,full,_=conical_sector(face)
    if not native.Position().Direct():
        raise ValueError('Exact line projection needs a directly oriented native cone support.')
    u0,u1,_,_ = angles
    ray=_normalized_ray(direction)
    axis_alignment=ray.dot(cone.axis)
    tol=max(_TOL,cone.tolerance)
    if edge.length>_MAX or cone.base_radius>_MAX or max(
            (edge.position_at(t)-cone.center).length for t in (0.,1.))>_MAX:
        raise ValueError('The cone projection exceeds the bounded native section range.')
    if edge.tangent_at(.5).cross(ray).length<=1.e-8:
        raise ValueError('The source segment is parallel to the projection vector.')
    try:
        if abs(axis_alignment)>=1.-1.e-10 and ray.cross(cone.axis).length<=1.e-8:
            hit,maximum,mode=_axial(edge,cone,ray,u0,u1,full,tol)
        elif abs(axis_alignment)<=1.e-9:
            hit,maximum,mode=_transverse(edge,cone,ray,u0,u1,full,tol)
        else:
            hit,maximum,mode=_oblique(edge,cone,ray,u0,u1,full,tol)
        if not math.isfinite(maximum) or maximum>_MAX:
            raise ValueError('The forward cone section exceeds supported projection limits.')
        if expected_mode is not None and mode!=expected_mode:
            raise ValueError('The original forward conical intersection branch is no longer available.')
        sample = tuple(hit(t) for t in (0.,.5,1.))
        if abs(axis_alignment)<=1.e-9 and abs((edge.position_at(1.)-edge.position_at(0.)).dot(cone.axis))<=1.e-11:
            # At a constant axial station the cone section is a mathematically
            # exact circle. Construct it from its proved points so a native
            # parameter seam passing through the authored interval cannot
            # arbitrarily split one signed arc into two pieces.
            result = cad.Edge.make_three_point_arc(*sample)
            station = cone.station(sample[0])
            if (not result.is_valid or result.geom_type!=cad.GeomType.CIRCLE
                    or abs(result.radius-cone.radius(station))>tol
                    or (result.arc_center-cone.point(station)).length>tol
                    or any(result.distance_to(cad.Vertex(*tuple(point)))>tol for point in sample)):
                raise ValueError('Could not reconstruct the exact transverse cone circle.')
        else:
            result = _native_conic(face,edge,ray,hit,maximum,tol)
        return (result,mode) if with_mode else result
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError('OpenCascade could not preserve the exact cone line projection.') from exc
