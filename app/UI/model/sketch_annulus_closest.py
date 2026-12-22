"""Directed nearest-point path on a finite concentric circular planar annulus."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_disk_closest import _events
from UI.model.sketch_trimmed_round_closest import NativeAxes, _curve_arc


PLANAR_ANNULUS_CLOSEST = 'closest_planar_annulus_line'
PLANAR_ANNULUS_CLOSEST_ARCHIVE = 330
_TOL = 1.e-7
_DOMAIN = 'Closest Point requires one planar ring bounded by two complete concentric circles.'
_AMBIGUOUS = 'A line through the center of the annulus has no unique nearest point.'


@dataclass(frozen=True)
class AnnulusFrame:
    axes: NativeAxes
    inner: float
    outer: float

    @classmethod
    def from_face(cls, face):
        if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
                or len(face.inner_wires()) != 1):
            raise ValueError(_DOMAIN)
        outer, inner = face.outer_wire(), face.inner_wires()[0]
        if any(not wire.is_closed or len(wire.edges()) != 1 or
               wire.edges()[0].geom_type != cad.GeomType.CIRCLE or not wire.edges()[0].is_closed
               for wire in (outer, inner)):
            raise ValueError(_DOMAIN)
        circles = [BRepAdaptor_Curve(wire.edges()[0].wrapped).Circle() for wire in (outer, inner)]
        axes, inside = [NativeAxes.of(circle) for circle in circles]
        r, s = [circle.Radius() for circle in circles]
        if (not all(math.isfinite(radius) for radius in (r, s))
                or not _TOL < s < r-_TOL or (axes.center-inside.center).length > _TOL
                or axes.normal.cross(inside.normal).length > 1.e-10
                or axes.normal.cross(face.normal_at()).length > 1.e-10
                or not math.isclose(face.area, math.pi*(r*r-s*s), rel_tol=1.e-9, abs_tol=_TOL)):
            raise ValueError(_DOMAIN)
        return cls(axes, s, r)

    def coordinates(self, world):
        return np.asarray(self.axes.coords(world)[:2], dtype=float)

    def mapped(self, point):
        return self.axes.center+self.axes.x*float(point[0])+self.axes.y*float(point[1])

    def clamp(self, point):
        length = float(np.linalg.norm(point))
        if length <= _TOL:
            raise ValueError(_AMBIGUOUS)
        return point*(float(np.clip(length, self.inner, self.outer))/length)


def nearest_segment_on_annulus(edge, face):
    """Clamp the planar radial coordinate to the closed material interval.

    For nonzero source radius, minimizing squared distance over polar
    coordinates first fixes the unique source direction, then clamps the
    radius. The path thus consists of native line segments and exact arcs
    on either rim. At the center all points on the inner rim are equally
    near; the entire linked path is refused instead of making a jump.
    """
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Choose a named straight segment for annular Closest Point.')
    frame = AnnulusFrame.from_face(face)
    first, last = (frame.coordinates(edge.position_at(t)) for t in (0., 1.))
    delta = last-first
    if not np.isfinite(np.r_[first, last]).all():
        raise ValueError(_DOMAIN)
    squared = float(delta@delta)
    station = float(np.clip(-np.dot(first, delta)/squared, 0., 1.)) if squared > _TOL**2 else 0.
    if np.linalg.norm(first+station*delta) <= _TOL:
        raise ValueError(_AMBIGUOUS)
    cuts = sorted({*_events(first, delta, frame.inner), *_events(first, delta, frame.outer)})
    pieces = []
    for low, high in zip(cuts, cuts[1:]):
        a, b = (first+t*delta for t in (low, high))
        middle = first+(low+high)*.5*delta
        ma, mb = (frame.clamp(x) for x in (a, b))
        if np.linalg.norm(mb-ma) <= _TOL:
            continue
        r = float(np.linalg.norm(middle))
        endpoints = (float(np.linalg.norm(a)), float(np.linalg.norm(b)))
        radius = (frame.inner if r < frame.inner*(1.-1.e-12) or max(endpoints) < frame.inner
                  else frame.outer if r > frame.outer*(1.+1.e-12) or min(endpoints) > frame.outer
                  else None)
        if radius is None:
            # At exact tangent events there is no nonzero inner-rim interval.
            # Check the clamped midpoint to avoid an ill-conditioned chord.
            if np.linalg.norm(frame.clamp(middle)-(ma+mb)*.5) > _TOL:
                raise ValueError('Could not establish a finite annular closest interval.')
            piece = cad.Edge.make_line(frame.mapped(ma), frame.mapped(mb))
        else:
            start = math.atan2(a[1], a[0])
            sweep = math.atan2(float(a[0]*b[1]-a[1]*b[0]), float(a@b))
            if abs(sweep) >= math.pi-1.e-10:
                raise ValueError(_AMBIGUOUS)
            piece = _curve_arc(frame.axes.center, frame.axes.x, frame.axes.y, radius, start, sweep, _TOL)
        pieces.append(piece)
    if not pieces:
        raise ValueError('Closest Point on the annulus projects the segment to a point, not a curve.')
    if (len(pieces) > 5 or any(not item.is_valid for item in pieces)
            or any((a.position_at(1.)-b.position_at(0.)).length > _TOL for a,b in zip(pieces,pieces[1:]))):
        raise ValueError('Could not construct a connected native annular closest path.')
    for t in sorted({*cuts, *((a+b)*.5 for a,b in zip(cuts,cuts[1:]))}):
        witness = cad.Vertex(*edge.position_at(t))
        expected = cad.Vertex(*frame.mapped(frame.clamp(first+t*delta)))
        if (min(item.distance_to(expected) for item in pieces) > _TOL
                or face.distance_to(expected) > _TOL
                or abs(min(item.distance_to(witness) for item in pieces)-face.distance_to(witness)) > _TOL):
            raise ValueError('The annular closest path failed its finite face certificate.')
    return tuple(pieces)
