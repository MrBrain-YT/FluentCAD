"""Finite line nearest-point path on a straight-edged trimmed planar region.

For nonconvex faces the nearest point need not be unique. Decompose the
source parameter first at all membership and endpoint-clamp transitions,
then at the real roots of pairwise squared-distance quadratics. On every
open interval the nearest point is affine. At ties we require geometrically
coincident feet, including isolated tangencies, never arbitrary branch
selection. Native straight segments are produced only for a continuous
unique path through the entire source.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Standard import Standard_Failure

from UI.model.sketch_rectangle_closest import _merge_collinear


PLANAR_POLYGON_CLOSEST = 'closest_planar_polygon_line'
PLANAR_POLYGON_CLOSEST_ARCHIVE = 329
_TOL = 1.e-7
_MAX_EDGES = 32
_MAX_LOOPS = 5
_MAX_EVENTS = 4096
_MAX_PIECES = 16
_AMBIGUOUS = 'The planar polygon has more than one nearest point along the selected line.'
_REGION_ERROR = 'Choose a valid finite straight-edged planar region with at most 32 boundary edges.'


def _cross(a, b):
    return a[..., 0]*b[..., 1]-a[..., 1]*b[..., 0]


def _inside(point, loop):
    """Odd-even crossing of a horizontal ray, with half-open vertex rule."""
    next_points = np.roll(loop, -1, axis=0)
    active = (loop[:, 1] > point[1]) != (next_points[:, 1] > point[1])
    a, b = loop[active], next_points[active]
    crossing = a[:, 0]+(point[1]-a[:, 1])*(b[:, 0]-a[:, 0])/(b[:, 1]-a[:, 1])
    return np.count_nonzero(crossing > point[0]) % 2 == 1


def _real_roots(c, b, a):
    """Stable roots of a quadratic in the local interval parameter.

    A nearly linear polynomial is handled without subtracting nearly equal
    large numbers. Keep the repeated root: an isolated equality can still
    make the finite nearest point ambiguous.
    """
    scale = max(abs(a), abs(b), abs(c))
    if scale == 0.:
        return ()
    a, b, c = a/scale, b/scale, c/scale
    eps = 32.*np.finfo(float).eps
    if abs(a) <= eps:
        return (-c/b,) if abs(b) > eps else ()
    discriminant = b*b-4.*a*c
    error = eps*(b*b+4.*abs(a*c))
    if discriminant < -error:
        return ()
    if abs(discriminant) <= error:
        return (-b/(2.*a),)
    root = math.sqrt(discriminant)
    q = -.5*(b+math.copysign(root, b))
    return (q/a, c/q) if q else (0.,)


@dataclass(frozen=True)
class PolygonRegion:
    origin: cad.Vector
    x_axis: cad.Vector
    y_axis: cad.Vector
    loops: tuple
    anchors: np.ndarray
    directions: np.ndarray

    @classmethod
    def from_face(cls, face):
        if (not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.PLANE
                or not math.isfinite(face.area) or face.area <= _TOL**2):
            raise ValueError(_REGION_ERROR)
        wires = (face.outer_wire(), *face.inner_wires())
        if len(wires) > _MAX_LOOPS:
            raise ValueError(_REGION_ERROR)
        edges = tuple(tuple(wire.order_edges()) for wire in wires)
        if (sum(map(len, edges)) > _MAX_EDGES
                or any(not wire.is_closed or len(items) < 3 or
                       any(edge.geom_type != cad.GeomType.LINE or edge.length <= 1.e-6 for edge in items)
                       for wire, items in zip(wires, edges, strict=True))):
            raise ValueError(_REGION_ERROR)
        origin = edges[0][0].position_at(0.)
        x = (edges[0][0].position_at(1.)-origin).normalized()
        z = face.normal_at().normalized()
        y = z.cross(x).normalized()
        loops = []
        for items in edges:
            corners = [edge.position_at(0.) for edge in items]
            if any((edge.position_at(1.)-corners[(i+1)%len(corners)]).length > _TOL
                   for i, edge in enumerate(items)):
                raise ValueError(_REGION_ERROR)
            if any(abs((corner-origin).dot(z)) > _TOL for corner in corners):
                raise ValueError(_REGION_ERROR)
            loop = np.asarray([((p-origin).dot(x), (p-origin).dot(y)) for p in corners])
            if not np.isfinite(loop).all() or np.max(np.abs(loop)) > 1.e6:
                raise ValueError(_REGION_ERROR)
            loops.append(loop)
        areas = [abs(float(np.sum(_cross(loop, np.roll(loop, -1, axis=0)))))*.5 for loop in loops]
        if (min(areas) <= _TOL**2 or not math.isclose(areas[0]-sum(areas[1:]), face.area,
                                                    rel_tol=1.e-9, abs_tol=1.e-8)
                or any(not _inside(hole[0], loops[0]) for hole in loops[1:])):
            raise ValueError(_REGION_ERROR)
        try:
            analyzer = BOPAlgo_ArgumentAnalyzer()
            analyzer.SetShape1(face.wrapped)
            analyzer.SelfInterMode = True
            analyzer.StopOnFirstFaulty = True
            analyzer.SetRunParallel(False)
            analyzer.Perform()
            if analyzer.HasFaulty() or not BRepCheck_Analyzer(face.wrapped, True, False, True).IsValid():
                raise ValueError(_REGION_ERROR)
        except Standard_Failure as error:
            raise ValueError(_REGION_ERROR) from error
        anchors = np.concatenate(loops)
        directions = np.concatenate([np.roll(loop, -1, axis=0)-loop for loop in loops])
        return cls(origin, x, y, tuple(loops), anchors, directions)

    @property
    def squares(self):
        return np.sum(self.directions*self.directions, axis=1)

    def coordinates(self, world):
        p = world-self.origin
        return np.asarray((p.dot(self.x_axis), p.dot(self.y_axis)))

    def point(self, coordinates):
        return self.origin + float(coordinates[0])*self.x_axis + float(coordinates[1])*self.y_axis

    def feet(self, point):
        fractions = np.sum((point-self.anchors)*self.directions, axis=1)/self.squares
        return self.anchors+np.clip(fractions, 0., 1.)[:, None]*self.directions

    def in_material(self, point):
        return _inside(point, self.loops[0]) and not any(_inside(point, loop) for loop in self.loops[1:])

    def nearest(self, point, *, ambiguity_message=_AMBIGUOUS):
        if self.in_material(point):
            return point
        feet = self.feet(point)
        squared = np.sum((feet-point)**2, axis=1)
        index = int(np.argmin(squared))
        nearest = feet[index]
        # The squared-distance error scales with the magnitude of the
        # subtraction. A conservative tie tolerance refuses ill-conditioned
        # cases rather than joining geometrically different closest points.
        scale = max(1., float(np.max(np.abs(point))), float(np.max(np.abs(self.anchors))))
        eps = 64.*np.finfo(float).eps*scale*max(1., math.sqrt(float(squared[index])))
        if any(np.linalg.norm(other-nearest) > _TOL for other in feet[squared-squared[index] <= eps]):
            raise ValueError(ambiguity_message)
        return nearest

    def clamp_events(self, first, last):
        delta = last-first
        events = {0., 1.}
        unit = self.directions/np.sqrt(self.squares)[:, None]
        for a, d, length in zip(self.anchors, unit, np.sqrt(self.squares), strict=True):
            for value, slope in ((_cross(d, first-a), _cross(d, delta)),
                                 (np.dot(d, first-a), np.dot(d, delta)),
                                 (np.dot(d, first-a)-length, np.dot(d, delta))):
                if slope != 0.:
                    fraction = float(-value/slope)
                    if 0. < fraction < 1.:
                        events.add(fraction)
        return sorted(events)

    def distance_events(self, first, last):
        """For fixed clamp regimes, retain every possible pairwise equality."""
        coarse = self.clamp_events(first, last)
        delta = last-first
        events = set(coarse)
        for t0, t1 in zip(coarse, coarse[1:]):
            p, q = first+t0*delta, first+t1*delta
            # The membership claim is constant between supporting-line
            # crossings, including collinear boundary intervals.
            if self.in_material((p+q)*.5):
                continue
            r0, r1 = self.feet(p)-p, self.feet(q)-q
            dr = r1-r0
            c = np.sum(r0*r0, axis=1)
            b = 2.*np.sum(r0*dr, axis=1)
            a = np.sum(dr*dr, axis=1)
            for i in range(len(r0)):
                for j in range(i):
                    for root in _real_roots(c[i]-c[j], b[i]-b[j], a[i]-a[j]):
                        if 0. < root < 1.:
                            events.add(float(t0+root*(t1-t0)))
            if len(events) > _MAX_EVENTS:
                raise ValueError('The polygon closest path exceeds its certified event limit.')
        return sorted(events)

    def verify_interval(self, p, q, first, last):
        """Independently certify the affine candidate against every distance quadratic."""
        midpoint = (p+q)*.5
        if np.linalg.norm(self.nearest(midpoint)-(first+last)*.5) > _TOL:
            raise ValueError(_AMBIGUOUS)
        if self.in_material(midpoint):
            if max(np.linalg.norm(p-first), np.linalg.norm(q-last)) > _TOL:
                raise ValueError(_AMBIGUOUS)
            return
        f0, f1 = self.feet(p), self.feet(q)
        r0, r1 = f0-p, f1-q
        best0, best1 = first-p, last-q
        dr, db = r1-r0, best1-best0
        # A quadratic's minimum lies at an endpoint or its stationary
        # parameter. All competitors must stay above the chosen affine
        # foot for the entire interval, not just at a sample.
        a = np.sum(dr*dr, axis=1)-np.dot(db, db)
        b = 2.*(np.sum(r0*dr, axis=1)-np.dot(best0, db))
        c = np.sum(r0*r0, axis=1)-np.dot(best0, best0)
        scale = max(1., float(np.max(np.abs(r0))), float(np.max(np.abs(r1))))
        eps = 128.*np.finfo(float).eps*scale*scale
        for index, (aa, bb, cc) in enumerate(zip(a, b, c, strict=True)):
            stations = [0., 1.]
            if aa > 0. and 0. < (station := -bb/(2.*aa)) < 1.:
                stations.append(station)
            for station in stations:
                diff = (aa*station+bb)*station+cc
                if diff < -eps:
                    raise ValueError(_AMBIGUOUS)
                if abs(diff) <= eps:
                    alternate = f0[index]+station*(f1[index]-f0[index])
                    chosen = first+station*(last-first)
                    if np.linalg.norm(alternate-chosen) > _TOL:
                        raise ValueError(_AMBIGUOUS)


def nearest_segment_on_polygon_region(edge, face):
    if edge.geom_type != cad.GeomType.LINE or not edge.is_valid or edge.length <= _TOL:
        raise ValueError('Choose a named straight segment for polygon Closest Point.')
    frame = PolygonRegion.from_face(face)
    first, last = (frame.coordinates(edge.position_at(t)) for t in (0., 1.))
    if not np.isfinite(np.r_[first, last]).all() or np.max(np.abs(np.r_[first, last])) > 1.e6:
        raise ValueError(_REGION_ERROR)
    delta = last-first
    times = frame.distance_events(first, last)
    projected = [frame.nearest(first+t*delta) for t in times]
    for t0, t1, a, b in zip(times[:-1], times[1:], projected[:-1], projected[1:], strict=True):
        frame.verify_interval(first+t0*delta, first+t1*delta, a, b)
    points = _merge_collinear(projected)
    if len(points) < 2:
        raise ValueError('Closest Point on the polygon projects the segment to a point, not a curve.')
    if len(points)-1 > _MAX_PIECES:
        raise ValueError('The polygon closest path exceeds its native edge limit.')
    pieces = tuple(cad.Edge.make_line(frame.point(a), frame.point(b)) for a,b in zip(points, points[1:]))
    if any(not item.is_valid or item.geom_type != cad.GeomType.LINE for item in pieces):
        raise ValueError('Could not construct the native polygon closest path.')
    # The complete analytic partition was checked above; the native kernel
    # additionally tests its result on event boundaries and interval midpoints.
    for t in sorted({*times, *((a+b)*.5 for a,b in zip(times,times[1:]))}):
        witness = cad.Vertex(*edge.position_at(t))
        expected = cad.Vertex(*frame.point(frame.nearest(first+t*delta)))
        if (min(piece.distance_to(expected) for piece in pieces) > _TOL
                or face.distance_to(expected) > _TOL
                or abs(min(piece.distance_to(witness) for piece in pieces)-face.distance_to(witness)) > _TOL):
            raise ValueError('The polygon closest path failed its finite face certificate.')
    return pieces
