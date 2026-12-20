"""Closest-point Split Face with exact ring and generator witnesses."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.project_to_surface import (
    closest_projection_of_circle, closest_projection_on_cone, closest_projection_on_trimmed_cylinder,
)
from UI.model.round_surface_support import support_of


@dataclass(frozen=True)
class RingWitness:
    center: cad.Vector
    normal: cad.Vector
    radius: float


@dataclass(frozen=True)
class GeneratorWitness:
    start: cad.Vector
    end: cad.Vector
    radial: cad.Vector

    @property
    def length(self):
        return (self.end-self.start).length


def _ring(edge):
    native = BRepAdaptor_Curve(edge.wrapped).Circle()
    return RingWitness(cad.Vector(native.Location().Coord()), cad.Vector(native.Axis().Direction().Coord()),
                       float(native.Radius()))


def _equivalent(first, second, tol):
    return ((first.center-second.center).length <= tol and first.normal.cross(second.normal).length <= 1.e-8
            and abs(first.radius-second.radius) <= tol)


def _generator(edge, face, support):
    if face.geom_type == cad.GeomType.CYLINDER:
        projected = closest_projection_on_trimmed_cylinder(edge, face)
    elif face.geom_type == cad.GeomType.CONE:
        projected = closest_projection_on_cone(edge, face)
    else:
        raise ValueError('Spherical closest-point partitions use complete circular sketch curves.')
    if projected.geom_type != cad.GeomType.LINE:
        raise ValueError('The closest-point image must be one straight round-wall generator.')
    endpoints = sorted((projected.start_point(),projected.end_point()),key=support.station)
    stations = tuple(map(support.station,endpoints))
    tol = support.tolerance
    if abs(stations[0]-support.start)>tol or abs(stations[1]-support.end)>tol:
        raise ValueError('A closest-point generator must reach both end rims to split the round wall.')
    radials=tuple(p-support.point(z) for p,z in zip(endpoints,stations,strict=True))
    if (min(v.length for v in radials)<=tol or radials[0].normalized().dot(radials[1].normalized())<1.-1.e-9):
        raise ValueError('The closest-point line does not define one complete round-wall generator.')
    return GeneratorWitness(*endpoints, radials[0].normalized())


def _generator_carrier(witness, support):
    # The reviewed generator is exact, with a plane carrier bounded to a
    # narrow positive-radius band. It cannot reach the opposite side.
    direction=(witness.end-witness.start).normalized()
    width=max(1.e-6,.01*min(support.radius(support.start),support.radius(support.end)))
    pad=max(1.e-6,witness.length*1.e-6)
    a,b=witness.start-pad*direction,witness.end+pad*direction
    radial=witness.radial*width
    wire=cad.Wire.make_polygon([a-radial,b-radial,b+radial,a+radial],close=True)
    return cad.Face(wire)


def closest_round_cutters(face, edges):
    """Project complete rings, or paired rim-to-rim generators on a round wall."""
    if not 1 <= len(edges) <= 16:
        raise ValueError('Round Closest Point Split Face requires 1–16 sketch curves.')
    support = support_of(face)
    if not support.full_wrap(face):
        raise ValueError('Choose a complete cylindrical, conical or spherical face without boundary holes.')
    circles, generators, tools = [], [], []
    tol = support.tolerance
    for edge in edges:
        if edge.geom_type == cad.GeomType.LINE and not edge.is_closed:
            guide=_generator(edge,face,support)
            if any(guide.radial.dot(other.radial)>1.-1.e-10 for other in generators):
                raise ValueError('Two sketch segments reach the same closest-point generator.')
            generators.append(guide)
            tools.append(_generator_carrier(guide,support))
            continue
        if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
            raise ValueError('Use complete sketch circles or straight generators that span both rims.')
        ring=_ring(closest_projection_of_circle(edge,face))
        if circles and ring.normal.cross(circles[0].normal).length > 1.e-8:
            raise ValueError('Use parallel sketch circle planes on each round target face.')
        if any(abs((ring.center-prior.center).dot(ring.normal)) <= tol for prior in circles):
            raise ValueError('Two sketch circles reach the same closest-point dividing ring.')
        if face.geom_type != cad.GeomType.SPHERE:
            station = support.station(ring.center)
            if not support.start + tol < station < support.end - tol:
                raise ValueError('The closest-point ring falls on a rim instead of dividing the face.')
        circles.append(ring)
        # A finite disk intersects this face precisely in its proved ring.
        # The splitter receives only the reviewed target face as its argument.
        radius=ring.radius+max(.001,.01*ring.radius)
        tools.append(cad.Face(cad.Wire([cad.Edge.make_circle(radius,plane=cad.Plane(ring.center,z_dir=ring.normal))])))
    if len(generators)==1:
        raise ValueError('Use at least two distinct rim-to-rim generators to divide a complete round wall.')
    if not all(tool.is_valid and tool.area > 0. for tool in tools):
        raise ValueError('Could not construct a finite native carrier for the closest-point boundaries.')
    return tuple(tools), (*circles,*generators)


def _on_generator(edge, witness, tol):
    if edge.geom_type != cad.GeomType.LINE:
        return False
    direction=(witness.end-witness.start).normalized()
    for point in (edge.position_at(0.),edge.position_at(1.)):
        offset=point-witness.start
        if offset.cross(direction).length>tol or not -tol<=offset.dot(direction)<=witness.length+tol:
            return False
    return True


def verify_round_split(original, patches, witnesses, internal):
    support = support_of(original)
    tol = support.tolerance
    circles=sum(isinstance(key,RingWitness) for key in witnesses)
    generators=len(witnesses)-circles
    expected=(circles+1)*max(1,generators)
    if (len(patches) != expected or any(patch.geom_type != original.geom_type or not patch.is_valid
                                      for patch in patches)
            or not math.isclose(sum(patch.area for patch in patches), original.area, rel_tol=5.e-8, abs_tol=tol**2)):
        raise ValueError('The projected seams did not partition the original round face exactly.')
    for key in witnesses:
        if isinstance(key,RingWitness):
            matching=[edge for edge in internal if edge.geom_type==cad.GeomType.CIRCLE and
                      _equivalent(_ring(edge),key,tol)]
            desired=math.tau*key.radius
        else:
            matching=[edge for edge in internal if _on_generator(edge,key,tol)]
            desired=key.length
        # Periodic seams and crossing cuts can subdivide one witness into
        # several edges. All intervals together must retain its exact length.
        if not matching or not math.isclose(sum(edge.length for edge in matching),desired,rel_tol=1.e-8,abs_tol=tol):
            raise ValueError('The divided face did not retain the complete projected ring or generator.')
