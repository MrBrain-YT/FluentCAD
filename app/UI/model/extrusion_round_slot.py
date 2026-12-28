"""Certified native UV round slots on finite extrusion faces."""
from dataclasses import dataclass
import math

from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line


@dataclass(frozen=True, slots=True)
class RoundSlotOpening:
    centers: tuple
    radius: float
    axis: tuple
    length: float

    def inequalities(self, u, v, weights):
        """The open stadium is the union of a strip and two open disks."""
        a, b = self.centers
        dx, dy = self.axis
        x, y = u-a[0]*weights, v-a[1]*weights
        across = -dy*x+dx*y
        along = dx*x+dy*y
        strip = (along, self.length*weights-along,
                 self.radius*weights-across, self.radius*weights+across)
        disks = tuple(((u-cx*weights)/self.radius, (v-cy*weights)/self.radius)
                      for cx, cy in (a, b))
        return strip, disks


def native_round_slot(adaptors, padding):
    """Prove both outward semicircles and the two finite tangent rails."""
    arcs = tuple(c for c in adaptors if c.GetType() == GeomAbs_Circle)
    sides = tuple(c for c in adaptors if c.GetType() == GeomAbs_Line)
    if len(adaptors) != 4 or len(arcs) != 2 or len(sides) != 2:
        return None

    def endpoints(c):
        return c.Value(c.FirstParameter()).Coord(), c.Value(c.LastParameter()).Coord()

    circles = tuple(c.Circle() for c in arcs)
    a, b = (circle.Location().Coord() for circle in circles)
    radius, r2 = (circle.Radius() for circle in circles)
    length = math.dist(a, b)
    # Do not convert general blends or slightly different radii to slots.
    scale = max(1., *(abs(x) for x in (*a, *b)), radius, length)
    tol = min(padding*.125, 2.e-10*scale)
    if (not all(math.isfinite(x) for x in (*a, *b, radius, r2, length))
            or min(radius, length) <= 32.*padding or abs(radius-r2) > tol):
        return None
    dx, dy = (b[0]-a[0])/length, (b[1]-a[1])/length

    def lateral(center, sign):
        return center[0]-sign*radius*dy, center[1]+sign*radius*dx

    def matches(actual, expected):
        return any(all(math.dist(p, q) <= tol for p, q in zip(actual, pair, strict=True))
                   for pair in (expected, expected[::-1]))

    tip_pairs = tuple(tuple(lateral(center, sign) for sign in (-1, 1)) for center in (a, b))
    for arc, center, sign, tips in zip(arcs, (a, b), (-1, 1), tip_pairs, strict=True):
        first, last = arc.FirstParameter(), arc.LastParameter()
        tip = (center[0]+sign*radius*dx, center[1]+sign*radius*dy)
        if (abs(last-first-math.pi) > 1.e-9 or not matches(endpoints(arc), tips)
                or math.dist(arc.Value((first+last)*.5).Coord(), tip) > tol):
            return None
    rails = tuple(zip(*tip_pairs, strict=True))
    if not any(all(matches(endpoints(side), rail) for side, rail in zip(sides, pair, strict=True))
               for pair in (rails, rails[::-1])):
        return None
    return RoundSlotOpening((a, b), radius, (dx, dy), length)
